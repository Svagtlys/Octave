"""Inference settings routes (issue #57).

Harness pattern from tests/routes/test_summaries.py, minus the vec mirror
(this plane never touches vault_items): plain create_sqlite_engine +
Base.metadata.create_all, DummyHasher auth, bootstrap owner.
"""

from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, User
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.settings_inference import router as settings_inference_router


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'settings.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(settings_inference_router, prefix="/api")
    yield app, factory
    await engine.dispose()


@pytest.fixture(autouse=True)
def _stub_probe(monkeypatch) -> None:
    """Keep existing tests network-free: the probe would call list_models()
    on the hot-swapped real adapter. Probe-specific tests re-patch to the
    real function per test."""

    async def _noop(models, store):
        from octave.inference.probe import ProbeReport

        return ProbeReport(ok=True, models_derived=0, defs_created=(), error=None)

    monkeypatch.setattr("octave.routes.settings_inference.probe_model_tags", _noop)


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _bootstrap_owner(client: AsyncClient) -> None:
    response = await client.post(
        "/api/auth/bootstrap",
        json={"username": "alice", "password": "pw", "display_name": "Alice"},
    )
    assert response.status_code == 201


async def _make_member(factory, username: str = "bob") -> None:
    """Seed a member directly (login works via DummyHasher on app.state)."""
    async with factory() as session:
        session.add(
            User(
                id=f"u_{username}",
                username=username,
                display_name="Bob",
                role="member",
                password_hash=DummyHasher().hash("pw"),
            )
        )
        await session.commit()


async def _login(client: AsyncClient, username: str) -> None:
    response = await client.post(
        "/api/auth/login", json={"username": username, "password": "pw"}
    )
    assert response.status_code == 200


# -- GET "" -------------------------------------------------------------------


async def test_get_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/settings/inference")).status_code == 401


async def test_get_without_row_reports_env_source(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference")
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "env"
    assert body["adapter"] == "openai"
    assert body["base_url"] == "http://localhost:11434/v1"  # InferenceSettings default
    assert body["api_key_set"] is False
    assert "api_key_hint" not in body  # no key material, not even a last-4


# -- GET /adapters --------------------------------------------------------------


async def test_adapters_lists_registry_names(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/adapters")
    assert response.status_code == 200
    assert response.json() == {"adapters": ["openai"]}


async def test_adapters_member_can_read(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        assert (await client.get("/api/settings/inference/adapters")).status_code == 200


# -- PUT "" ---------------------------------------------------------------------

from octave.inference import OpenAIAdapter  # noqa: E402  (appends, section order)


async def test_put_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        response = await client.put(
            "/api/settings/inference",
            json={"adapter": "openai", "base_url": "http://x/v1"},
        )
        assert response.status_code == 401


async def test_put_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.put(
            "/api/settings/inference",
            json={"adapter": "openai", "base_url": "http://x/v1"},
        )
        assert response.status_code == 403


async def test_put_saves_and_reports_db_source(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference",
            json={
                "adapter": "openai",
                "base_url": "http://ollama:11434/v1",
                "default_model": "llama3.1",
                "api_key": "sk-secret1234",
            },
        )
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "db"
    assert body["api_key_set"] is True
    assert "sk-secret1234" not in response.text  # never serialized
    assert "api_key_hint" not in body  # no key material, not even a last-4


async def test_put_blank_key_keeps_stored_key(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.put(
            "/api/settings/inference",
            json={
                "adapter": "openai",
                "base_url": "http://a/v1",
                "api_key": "sk-secret1234",
            },
        )
        second = await client.put(
            "/api/settings/inference",
            json={"adapter": "openai", "base_url": "http://b/v1"},
        )
    assert second.json()["api_key_set"] is True
    from octave.inference.config_store import InferenceConfigStore

    async with factory() as session:
        entry = await InferenceConfigStore(session).get()
    assert entry is not None and entry.api_key == "sk-secret1234"  # kept server-side


async def test_put_clear_flag_removes_key(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.put(
            "/api/settings/inference",
            json={
                "adapter": "openai",
                "base_url": "http://a/v1",
                "api_key": "sk-secret1234",
            },
        )
        cleared = await client.put(
            "/api/settings/inference",
            json={
                "adapter": "openai",
                "base_url": "http://a/v1",
                "clear_api_key": True,
            },
        )
    assert cleared.json()["api_key_set"] is False
    from octave.inference.config_store import InferenceConfigStore

    async with factory() as session:
        entry = await InferenceConfigStore(session).get()
    assert entry is not None and entry.api_key == ""  # removed server-side


async def test_put_unknown_adapter_is_400(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference",
            json={"adapter": "bogus", "base_url": "http://a/v1"},
        )
    assert response.status_code == 400
    assert "Known adapters" in response.json()["detail"]
    from octave.inference.config_store import InferenceConfigStore

    async with factory() as session:
        assert await InferenceConfigStore(session).get() is None  # nothing written


async def test_put_malformed_url_is_422(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference",
            json={"adapter": "openai", "base_url": "not-a-url"},
        )
    assert response.status_code == 422


async def test_put_hot_swaps_and_retires_adapter(app_and_factory) -> None:
    app, _ = app_and_factory
    from tests.fakes_inference import ScriptedAdapter

    old = ScriptedAdapter([])
    app.state.inference_adapter = old
    app.state.inference_adapter_name = "fake"
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference",
            json={
                "adapter": "openai",
                "base_url": "http://ollama:11434/v1",
                "default_model": "llama3.1",
            },
        )
    assert response.status_code == 200
    assert isinstance(app.state.inference_adapter, OpenAIAdapter)
    assert app.state.inference_adapter_name == "openai"
    assert app.state.inference_adapter_retired == [old]
    # the retired adapter is NOT closed — in-flight turns must survive


# -- GET /models ------------------------------------------------------------------

from octave.inference.adapter import InferenceAdapter  # noqa: E402
from octave.inference.config import AdapterConfig  # noqa: E402
from octave.inference.errors import AdapterConnectionError  # noqa: E402
from octave.inference.types import ModelInfo  # noqa: E402


class _ModelsAdapter(InferenceAdapter):
    """Serves a fixed model list, or raises the given exception."""

    def __init__(self, models: list[ModelInfo] | Exception) -> None:
        super().__init__(AdapterConfig(adapter="fake", base_url="http://fake.test/v1"))
        self._models = models

    async def complete(self, request):  # pragma: no cover - unused
        raise NotImplementedError

    def stream(self, request):  # pragma: no cover - unused
        raise NotImplementedError

    async def embed(self, request):  # pragma: no cover - unused
        raise NotImplementedError

    async def list_models(self) -> list[ModelInfo]:
        if isinstance(self._models, Exception):
            raise self._models
        return self._models


async def test_models_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/settings/inference/models")).status_code == 401


async def test_models_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        assert (await client.get("/api/settings/inference/models")).status_code == 403


async def test_models_lists_served_models(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.inference_adapter = _ModelsAdapter(
        [ModelInfo(id="llama3.1", owned_by="ollama"), ModelInfo(id="qwen")]
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 200
    assert response.json() == {
        "models": [
            {"id": "llama3.1", "owned_by": "ollama"},
            {"id": "qwen", "owned_by": None},
        ],
        "tags_probed": True,
        "tags_derived_for": 0,
    }


async def test_models_engine_unreachable_is_502(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.inference_adapter = _ModelsAdapter(
        AdapterConnectionError("connection refused")
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 502
    assert "connection refused" in response.json()["detail"]


async def test_models_without_adapter_is_503(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 503


# -- model tags (issue #188) --------------------------------------------------

from octave.inference.config_store import InferenceConfigStore  # noqa: E402
from octave.inference.tagging import ModelTagStore  # noqa: E402


async def _seed_config(factory) -> None:
    async with factory() as session:
        await InferenceConfigStore(session).upsert(
            adapter="openai",
            base_url="http://ollama:11434/v1",
            default_model="llama3.1",
            api_key=None,
            clear_api_key=False,
        )
        await session.commit()


async def _seed_tag(factory, name: str, description: str | None = None) -> None:
    async with factory() as session:
        await ModelTagStore(session).create_tag_def(name=name, description=description)
        await session.commit()


async def _seed_assignment(factory, model_id: str, tags: list[str]) -> None:
    async with factory() as session:
        await ModelTagStore(session).assign_tags(model_id=model_id, tags=tags)
        await session.commit()


async def test_tags_get_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/settings/inference/tags")).status_code == 401


async def test_tags_get_empty_registry(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/tags")
    assert response.status_code == 200
    assert response.json() == {"tags": [], "assignments": {}, "config_saved": False}


async def test_tags_get_populated(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding", "Code generation")
    await _seed_tag(factory, "thinking")
    await _seed_assignment(factory, "llama3.1", ["coding", "thinking"])
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/tags")
    assert response.status_code == 200
    body = response.json()
    assert body["config_saved"] is True
    assert body["tags"] == [
        {"name": "coding", "description": "Code generation"},
        {"name": "thinking", "description": None},
    ]
    assert body["assignments"] == {"llama3.1": ["coding", "thinking"]}


async def test_tags_get_member_can_read(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        assert (await client.get("/api/settings/inference/tags")).status_code == 200


async def test_tags_create_owner(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/settings/inference/tags",
            json={"name": "coding", "description": "Code generation"},
        )
    assert response.status_code == 201
    assert response.json() == {"name": "coding", "description": "Code generation"}


async def test_tags_create_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.post(
            "/api/settings/inference/tags", json={"name": "coding"}
        )
    assert response.status_code == 403


async def test_tags_create_duplicate_is_409(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/settings/inference/tags", json={"name": "coding"}
        )
    assert response.status_code == 409


async def test_tags_create_bad_name_is_422(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/settings/inference/tags", json={"name": "Bad Name!"}
        )
    assert response.status_code == 422


async def test_tags_update_description(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding", "old")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch(
            "/api/settings/inference/tags/coding",
            json={"description": "new guidance"},
        )
    assert response.status_code == 200
    assert response.json() == {"name": "coding", "description": "new guidance"}


async def test_tags_update_unknown_is_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch(
            "/api/settings/inference/tags/nope", json={"description": "x"}
        )
    assert response.status_code == 404


async def test_tags_update_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding")
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.patch(
            "/api/settings/inference/tags/coding", json={"description": "x"}
        )
    assert response.status_code == 403


async def test_tags_delete_owner(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.delete("/api/settings/inference/tags/coding")
    assert response.status_code == 204


async def test_tags_delete_unknown_is_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.delete("/api/settings/inference/tags/nope")
    assert response.status_code == 404


async def test_tags_delete_in_use_is_409_with_model_ids(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding")
    await _seed_assignment(factory, "llama3.1", ["coding"])
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.delete("/api/settings/inference/tags/coding")
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["error"] == "ModelTagInUse"
    assert detail["model_ids"] == ["llama3.1"]


async def test_tags_delete_force_strips_assignments(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding")
    await _seed_assignment(factory, "llama3.1", ["coding"])
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.delete(
            "/api/settings/inference/tags/coding", params={"force": True}
        )
        assert response.status_code == 204
        after = await client.get("/api/settings/inference/tags")
    assert after.json()["tags"] == []
    assert after.json()["assignments"] == {}


async def test_tags_delete_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding")
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.delete("/api/settings/inference/tags/coding")
    assert response.status_code == 403


async def test_tags_assign_owner(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding")
    await _seed_tag(factory, "thinking")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["coding", "thinking"]},
        )
    assert response.status_code == 200
    assert response.json() == {"model_id": "llama3.1", "tags": ["coding", "thinking"]}


async def test_tags_assign_full_replacement_then_clear(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding")
    await _seed_tag(factory, "thinking")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["coding", "thinking"]},
        )
        replaced = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["thinking"]},
        )
        assert replaced.json() == {"model_id": "llama3.1", "tags": ["thinking"]}
        cleared = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1", json={"tags": []}
        )
        assert cleared.json() == {"model_id": "llama3.1", "tags": []}
        after = await client.get("/api/settings/inference/tags")
    assert after.json()["assignments"] == {}


async def test_tags_assign_undefined_tag_is_422(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["ghost"]},
        )
    assert response.status_code == 422


async def test_tags_assign_without_config_is_409(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["coding"]},
        )
    assert response.status_code == 409


async def test_tags_assign_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding")
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["coding"]},
        )
    assert response.status_code == 403


# --- capability probe (issue #189) -------------------------------------------

from octave.inference.probe import probe_model_tags as real_probe  # noqa: E402


async def test_put_probes_and_reports_derivation(app_and_factory, monkeypatch) -> None:
    app, _ = app_and_factory
    from octave.inference import default_registry

    monkeypatch.setattr(
        "octave.routes.settings_inference.probe_model_tags", real_probe
    )
    monkeypatch.setattr(
        default_registry,
        "create",
        lambda cfg: _ModelsAdapter(
            [ModelInfo(id="v-model", extra={"architecture": {"modality": "image"}})]
        ),
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference",
            json={"adapter": "openai", "base_url": "http://e.test/v1"},
        )
        tags = await client.get("/api/settings/inference/tags")
    assert response.status_code == 200
    assert response.json()["tags_probed"] is True
    assert response.json()["tags_derived_for"] == 1
    assert tags.json()["assignments"] == {"v-model": ["vision"]}
    assert {t["name"] for t in tags.json()["tags"]} == {"vision"}


async def test_put_probe_failure_still_saves(app_and_factory, monkeypatch) -> None:
    app, factory = app_and_factory
    from octave.inference import default_registry

    monkeypatch.setattr(
        default_registry,
        "create",
        lambda cfg: _ModelsAdapter(AdapterConnectionError("refused")),
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference",
            json={"adapter": "openai", "base_url": "http://e.test/v1"},
        )
    assert response.status_code == 200  # D4: the probe never blocks the save
    assert response.json()["tags_probed"] is False
    assert response.json()["tags_derived_for"] == 0
    async with factory() as session:
        entry = await InferenceConfigStore(session).get()
    assert entry is not None and entry.base_url == "http://e.test/v1"


async def test_models_probe_assignments_visible(app_and_factory, monkeypatch) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    monkeypatch.setattr(
        "octave.routes.settings_inference.probe_model_tags", real_probe
    )
    app.state.inference_adapter = _ModelsAdapter(
        [ModelInfo(id="llama3.1", extra={"architecture": {"modality": "image"}})]
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
        tags = await client.get("/api/settings/inference/tags")
    assert response.status_code == 200
    assert response.json()["tags_probed"] is True
    assert response.json()["tags_derived_for"] == 1
    assert tags.json()["assignments"] == {"llama3.1": ["vision"]}


async def test_models_probe_write_failure_still_lists(
    app_and_factory, monkeypatch
) -> None:
    from sqlalchemy.exc import SQLAlchemyError

    app, _ = app_and_factory

    async def _boom(models, store):
        raise SQLAlchemyError("write failed")

    monkeypatch.setattr("octave.routes.settings_inference.probe_model_tags", _boom)
    app.state.inference_adapter = _ModelsAdapter([ModelInfo(id="llama3.1")])
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 200
    assert response.json()["models"] == [{"id": "llama3.1", "owned_by": None}]
    assert response.json()["tags_probed"] is False
