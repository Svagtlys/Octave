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

    # Default engine-raw seam: no metadata, no network. Enrichment tests
    # overwrite it; the real httpx path gets its own tests below.
    async def _no_raw() -> list[dict]:
        return []

    app.state.engine_raw_catalog = _no_raw
    yield app, factory
    await engine.dispose()


@pytest.fixture(autouse=True)
def _stub_probe(monkeypatch) -> None:
    """Keep existing tests pi-free: the probe would otherwise spawn a
    throwaway pi for the catalog. Probe-specific tests set
    ``app.state.pi_model_catalog`` (the seam) and re-patch the real probe."""

    async def _noop(models, store):
        from octave.db.model_tags import ProbeReport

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
    assert response.status_code == 200, response.text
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
    from octave.db.inference_store import InferenceConfigStore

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
    from octave.db.inference_store import InferenceConfigStore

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
    assert "supported" in response.json()["detail"]
    from octave.db.inference_store import InferenceConfigStore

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
# -- GET /models ------------------------------------------------------------------

from octave.db.model_tags import ModelTagStore  # noqa: E402 (unused re-export guard)
from octave.pi_bridge.model_catalog import ModelCatalogError  # noqa: E402


def _catalog_stub(models: list[dict] | Exception):
    """app.state.pi_model_catalog seam: fixed pi catalog, or raise."""

    async def _cat() -> list[dict]:
        if isinstance(models, Exception):
            raise models
        return models

    return _cat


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
    app.state.pi_model_catalog = _catalog_stub(
        [{"id": "llama3.1", "provider": "ollama"}, {"id": "qwen"}]
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 200
    assert response.json() == {
        "models": [
            {"id": "llama3.1", "owned_by": "ollama", "input": ["text"], "labels": []},
            {"id": "qwen", "owned_by": None, "input": ["text"], "labels": []},
        ],
        "tags_probed": True,
        "tags_derived_for": 0,
    }


async def test_models_engine_unreachable_is_502(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.pi_model_catalog = _catalog_stub(
        ModelCatalogError("connection refused")
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 502
    assert "connection refused" in response.json()["detail"]


async def test_models_without_pi_runtime_is_503(app_and_factory) -> None:
    app, _ = app_and_factory  # no pi_model_catalog seam, no pi_runtime
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 503


# -- model tags (issue #188) --------------------------------------------------

from octave.db.inference_store import InferenceConfigStore  # noqa: E402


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

from octave.db.model_tags import probe_model_tags as real_probe  # noqa: E402


async def test_put_probes_and_reports_derivation(app_and_factory, monkeypatch) -> None:
    app, _ = app_and_factory
    monkeypatch.setattr(
        "octave.routes.settings_inference.probe_model_tags", real_probe
    )
    app.state.pi_model_catalog = _catalog_stub(
        [{"id": "v-model", "architecture": {"modality": "image"}}]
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
    app.state.pi_model_catalog = _catalog_stub(ModelCatalogError("refused"))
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
    app.state.pi_model_catalog = _catalog_stub(
        [{"id": "llama3.1", "architecture": {"modality": "image"}}]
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
    app.state.pi_model_catalog = _catalog_stub([{"id": "llama3.1"}])
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 200
    assert response.json()["models"] == [
        {"id": "llama3.1", "owned_by": None, "input": ["text"], "labels": []}
    ]
    assert response.json()["tags_probed"] is False


# -- engine metadata enrichment (Lemonade labels) ------------------------------


def _raw_stub(items: list[dict]):
    """``app.state.engine_raw_catalog`` seam: the engine's raw /models."""

    async def _raw() -> list[dict]:
        return items

    return _raw


async def test_models_surface_engine_labels(app_and_factory, monkeypatch) -> None:
    """Lemonade's ``labels`` reach the response AND the real derivation
    (pi's ModelInfo drops them; the engine's raw /models is the carrier)."""
    from octave.db.model_tags import probe_model_tags as _real_probe

    app, factory = app_and_factory
    monkeypatch.setattr(
        "octave.routes.settings_inference.probe_model_tags", _real_probe
    )
    async with factory() as seed:
        from octave.db.inference_store import InferenceConfigStore

        await InferenceConfigStore(seed).upsert(
            adapter="openai",
            base_url="https://lemonade.internal/api/v1",
            default_model=None,
            api_key=None,
        )
        await seed.commit()
    app.state.pi_model_catalog = _catalog_stub(
        [{"id": "qwen-coder", "provider": "local-model", "contextWindow": 32768}]
    )
    app.state.engine_raw_catalog = _raw_stub(
        [
            {
                "id": "qwen-coder",
                "labels": ["vision", "tool-calling", "coder"],
                "size": 84.2,
                "context_length": 262144,  # must NOT override pi's value
            }
        ]
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 200
    body = response.json()
    assert body["models"] == [
        {
            "id": "qwen-coder",
            "owned_by": "local-model",
            "input": ["text"],
            "labels": ["coder", "tool-calling", "vision"],
        }
    ]
    assert body["tags_probed"] is True
    assert body["tags_derived_for"] == 1  # labels -> tools + vision, for real


async def test_models_pi_fields_win_the_merge(app_and_factory) -> None:
    """Pure merge semantics: engine keys land under pi's; unknown ids are
    ignored; pi entries without engine metadata stay untouched."""
    from octave.routes.settings_inference import _merge_engine_meta

    models = [{"id": "a", "contextWindow": 100}, {"id": "b"}]
    raw = {
        "a": {"id": "a", "contextWindow": 999, "labels": ["vision"]},
        "ghost": {"id": "ghost", "labels": ["nope"]},
    }
    merged = _merge_engine_meta(models, raw)
    assert merged == [
        {"id": "a", "contextWindow": 100, "labels": ["vision"]},
        {"id": "b"},
    ]
    assert _merge_engine_meta(models, {}) is models


async def test_engine_raw_fetch_uses_key_and_skips_tls(app_and_factory, monkeypatch):
    """Real httpx path: Bearer key sent when stored, verification off by
    default (self-signed LAN engine — recall-client stance)."""
    from types import SimpleNamespace

    import httpx

    from octave.db.inference_store import InferenceConfigStore
    from octave.routes import settings_inference as si

    captured: dict = {}

    class _FakeClient:
        def __init__(self, *, verify, timeout):
            captured["verify"] = verify

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None):
            captured["url"] = url
            captured["headers"] = headers or {}
            return httpx.Response(
                200,
                json={"data": [{"id": "m1", "labels": ["chat"]}]},
                request=httpx.Request("GET", url),
            )

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    app, factory = app_and_factory
    del app.state.engine_raw_catalog  # force the real fetch path
    async with factory() as session:
        await InferenceConfigStore(session).upsert(
            adapter="openai",
            base_url="https://lemonade.internal/api/v1/",
            default_model=None,
            api_key="sekret",
        )
        await session.commit()
        out = await si._engine_raw_models(SimpleNamespace(app=app), session)
    assert captured["url"] == "https://lemonade.internal/api/v1/models"
    assert captured["headers"]["Authorization"] == "Bearer sekret"
    assert captured["verify"] is False
    assert out == {"m1": {"id": "m1", "labels": ["chat"]}}


async def test_engine_raw_fetch_failure_is_silent(app_and_factory, monkeypatch) -> None:
    """Unreachable engine must never sink /models — unenriched beats dead."""
    import httpx

    from octave.routes import settings_inference as si

    class _Boom:
        def __init__(self, *, verify, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None):
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "AsyncClient", _Boom)
    app, factory = app_and_factory
    async with factory() as session:
        from octave.db.inference_store import InferenceConfigStore

        await InferenceConfigStore(session).upsert(
            adapter="openai",
            base_url="https://down.internal/api/v1",
            default_model=None,
            api_key=None,
        )
        await session.commit()
        from types import SimpleNamespace

        out = await si._engine_raw_models(SimpleNamespace(app=app), session)
    assert out == {}
