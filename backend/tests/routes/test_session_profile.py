"""Collaboration profile routes: GET/PUT /sessions/{id}/profile.

Harness pattern from tests/routes/test_sessions.py: real app surface,
temp-file SQLite, DummyHasher.
"""

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.deps import SESSION_COOKIE
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.sessions import router as sessions_router


async def _app(tmp_path: Path) -> tuple[FastAPI, async_sessionmaker[AsyncSession]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'profile.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(sessions_router, prefix="/api")
    return app, factory


@pytest.fixture
async def app_and_factory(tmp_path: Path):
    return await _app(tmp_path)


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _bootstrap(client: AsyncClient) -> str:
    await client.post(
        "/api/auth/bootstrap",
        json={"username": "mom", "password": "pw-1234", "display_name": "Mom"},
    )
    return "mom"


async def _session_id(client: AsyncClient) -> str:
    response = await client.post("/api/sessions", json={"title": "Project"})
    assert response.status_code == 201
    return str(response.json()["id"])


# -- read --------------------------------------------------------------------


async def test_get_profile_unset_is_null(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = await _session_id(client)
        response = await client.get(f"/api/sessions/{sid}/profile")
        assert response.status_code == 200
        assert response.json() == {"profile": None}


# -- write -------------------------------------------------------------------


async def test_put_roundtrips_and_filters_garbage(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = await _session_id(client)
        response = await client.put(
            f"/api/sessions/{sid}/profile",
            json={
                "areas": {
                    "code": "just-do-it",
                    "security": "expert",
                    "made-up-area": "expert",
                    "art": "not-a-level",
                },
                "notes": "  commit everything to a branch  ",
            },
        )
        assert response.status_code == 200
        profile = response.json()["profile"]
        assert profile["areas"] == {"code": "just-do-it", "security": "expert"}
        assert profile["notes"] == "commit everything to a branch"

        again = await client.get(f"/api/sessions/{sid}/profile")
        assert again.json()["profile"] == profile


async def test_put_empty_clears_areas(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = await _session_id(client)
        await client.put(
            f"/api/sessions/{sid}/profile",
            json={"areas": {"code": "teach-me"}, "notes": "go deep"},
        )
        response = await client.put(
            f"/api/sessions/{sid}/profile", json={"areas": {}}
        )
        assert response.json()["profile"] == {"areas": {}, "notes": None}


async def test_notes_length_capped(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = await _session_id(client)
        response = await client.put(
            f"/api/sessions/{sid}/profile",
            json={"areas": {"code": "working"}, "notes": "x" * 2001},
        )
        assert response.status_code == 422


# -- access control ----------------------------------------------------------


async def test_profile_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/sessions/whatever/profile")).status_code == 401
        assert (
            await client.put("/api/sessions/whatever/profile", json={"areas": {}})
        ).status_code == 401


async def test_profile_other_users_session_is_403(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as owner_client:
        await _bootstrap(owner_client)
        sid = await _session_id(owner_client)

        bob = await owner_client.post(
            "/api/auth/users",
            json={"username": "bob", "password": "pw", "display_name": "Bob"},
        )
        assert bob.status_code == 201
        from httpx import ASGITransport as _ASGITransport

        async with AsyncClient(
            transport=_ASGITransport(app=app), base_url="http://test"
        ) as bob_client:
            login = await bob_client.post(
                "/api/auth/login", json={"username": "bob", "password": "pw"}
            )
            assert login.status_code == 200
            assert SESSION_COOKIE in login.cookies
            denied = await bob_client.get(f"/api/sessions/{sid}/profile")
            assert denied.status_code == 403
            denied_put = await bob_client.put(
                f"/api/sessions/{sid}/profile", json={"areas": {"code": "expert"}}
            )
            assert denied_put.status_code == 403


async def test_profile_missing_session_404_no_leak(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        response = await client.get("/api/sessions/nonexistent/profile")
        assert response.status_code == 404


# -- agent picker (PUT /sessions/{id}/agent) ---------------------------------


async def test_agent_roundtrip_and_validation(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = await _session_id(client)
        # null accepted (back to default)
        assert (
            await client.put(f"/api/sessions/{sid}/agent", json={"agent_id": None})
        ).status_code == 200
        # unknown agent rejected
        bad = await client.put(
            f"/api/sessions/{sid}/agent", json={"agent_id": "ghost"}
        )
        assert bad.status_code == 400

        from octave.db.models import Agent

        async with factory() as db:
            db.add(Agent(id="agent-dj", name="DJ"))
            await db.commit()
        ok = await client.put(
            f"/api/sessions/{sid}/agent", json={"agent_id": "agent-dj"}
        )
        assert ok.status_code == 200
        assert ok.json() == {"agent_id": "agent-dj"}


async def test_agent_requires_access(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = await _session_id(client)
        assert (
            await client.put("/api/sessions/nope/agent", json={"agent_id": None})
        ).status_code == 404
        assert (
            await client.put(f"/api/sessions/{sid}/agent", json={"agent_id": None})
        ).status_code == 200  # owner is fine
        # auth required
        anon = await _client(app)
        assert (
            await anon.put(f"/api/sessions/{sid}/agent", json={"agent_id": None})
        ).status_code == 401
