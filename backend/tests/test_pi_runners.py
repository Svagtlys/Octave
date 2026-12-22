"""Runner registry: HTTP contract + runtime routing (Phase 2, ADR 0005)."""

from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, User
from octave.middleware import add_error_handlers
from octave.pi_bridge.client import PiRpcError
from octave.pi_bridge.config import PiRuntimeSettings
from octave.pi_bridge.runtime import PiRuntime
from octave.pi_bridge.ws_transport import WsTransport
from octave.routes.auth import router as auth_router
from octave.routes.runners import router as runners_router


def _ret(value):
    async def _f():
        return value

    return _f()


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'runners.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(runners_router, prefix="/api")
    yield app, factory
    await engine.dispose()


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _bootstrap_owner(client: AsyncClient) -> None:
    r = await client.post(
        "/api/auth/bootstrap",
        json={"username": "alice", "password": "pw", "display_name": "Alice"},
    )
    assert r.status_code == 201


class TestRunnerRoutes:
    async def test_crud_and_token_redaction(self, app_and_factory) -> None:
        app, _ = app_and_factory
        async with await _client(app) as client:
            await _bootstrap_owner(client)
            created = await client.post(
                "/api/runners",
                json={
                    "name": "study-pc",
                    "endpoint": "wss://study.internal:8901",
                    "bearer_token": "s3cr3t-token",
                },
            )
            assert created.status_code == 201
            body = created.json()
            assert body["has_token"] is True
            assert "s3cr3t-token" not in created.text  # never serialized
            rid = body["id"]

            listed = await client.get("/api/runners")
            assert [r["name"] for r in listed.json()["items"]] == ["study-pc"]

            upd = await client.put(
                f"/api/runners/{rid}", json={"enabled": False, "bearer_token": None}
            )
            assert upd.json()["enabled"] is False

            dup = await client.post(
                "/api/runners",
                json={"name": "study-pc", "endpoint": "ws://x", "bearer_token": "t"},
            )
            assert dup.status_code == 409

            bad = await client.post(
                "/api/runners",
                json={"name": "b", "endpoint": "http://nope", "bearer_token": "t"},
            )
            assert bad.status_code == 422

            assert (await client.delete(f"/api/runners/{rid}")).status_code == 204
            assert (await client.delete(f"/api/runners/{rid}")).status_code == 404

    async def test_owner_only(self, app_and_factory) -> None:
        app, factory = app_and_factory
        async with await _client(app) as client:
            await _bootstrap_owner(client)
            async with factory() as session:
                session.add(
                    User(
                        id="u_bob",
                        username="bob",
                        display_name="Bob",
                        role="member",
                        password_hash=DummyHasher().hash("pw"),
                    )
                )
                await session.commit()
            await client.post(
                "/api/auth/login", json={"username": "bob", "password": "pw"}
            )
            assert (await client.get("/api/runners")).status_code == 403
            assert (
                await client.post(
                    "/api/runners",
                    json={"name": "n", "endpoint": "ws://x", "bearer_token": "t"},
                )
            ).status_code == 403


class TestRuntimeRouting:
    """sessions.runtime_host -> runner lookup -> WsTransport."""

    async def _make(self, monkeypatch, *, host, runner):
        import octave.pi_bridge.runtime as rt_mod
        from tests.test_pi_runtime import FakeSupervisor

        fake_store = SimpleNamespace(
            get_pi_runtime=lambda sid: _ret((host, None)),
            get_session_owner=lambda sid: _ret("alice"),
            get_collab_profile=lambda sid: _ret(None),
            get_spawn_agent_prompt=lambda sid: _ret(None),
        )
        monkeypatch.setattr(rt_mod, "SessionStore", lambda db: fake_store)
        monkeypatch.setattr(
            rt_mod,
            "RunnerStore",
            lambda db: SimpleNamespace(get_by_name=lambda name: _ret(runner)),
        )

        class RowDb:
            async def execute(self, _stmt):
                class R:
                    def scalars(self):
                        return self

                    def all(self):
                        return []

                return R()

        class Ctx:
            async def __aenter__(self):
                return RowDb()

            async def __aexit__(self, *a):
                return False

        renderer = SimpleNamespace(
            render=lambda uid: SimpleNamespace(
                sessions=Path("/tmp"), root=Path("/tmp")
            ),
            render_json=lambda *a: None,
        )
        rt = PiRuntime(
            settings=PiRuntimeSettings(runtime_enabled=True, bin="pi"),
            session_factory=lambda: Ctx(),
            renderer=renderer,
            supervisor=FakeSupervisor(),
        )
        return rt

    async def test_runner_host_builds_ws_transport(self, monkeypatch) -> None:
        runner = SimpleNamespace(
            kind="dial",
            enabled=True, endpoint="wss://study:8901", bearer_token="tok"
        )
        rt = await self._make(monkeypatch, host="study-pc", runner=runner)
        transport = await rt._transport_for("sess-1")
        assert isinstance(transport, WsTransport)

    async def test_unknown_runner_fails_loud(self, monkeypatch) -> None:
        rt = await self._make(monkeypatch, host="ghost-pc", runner=None)
        with pytest.raises(PiRpcError, match="no enabled runner"):
            await rt._transport_for("sess-1")

    async def test_disabled_runner_fails_loud(self, monkeypatch) -> None:
        runner = SimpleNamespace(
            kind="dial",enabled=False, endpoint="wss://x", bearer_token="t")
        rt = await self._make(monkeypatch, host="pc", runner=runner)
        with pytest.raises(PiRpcError, match="no enabled runner"):
            await rt._transport_for("sess-1")
