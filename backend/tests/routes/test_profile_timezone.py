"""F route surfaces: PATCH /auth/me (timezone, self-service) and the
agent assignments round-trip for ``inject_datetime``."""

from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.model_tags import ModelTagStore
from octave.db.models import Base
from octave.middleware import add_error_handlers
from octave.routes.agents import router as agents_router
from octave.routes.auth import router as auth_router


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'f.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(agents_router, prefix="/api")
    async with factory() as session:
        await ModelTagStore(session).create_tag_def(name="quick")
        await session.commit()
    yield app, factory
    await engine.dispose()


async def _client(app: FastAPI) -> AsyncClient:
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    response = await client.post(
        "/api/auth/bootstrap",
        json={"username": "alice", "password": "pw", "display_name": "Alice"},
    )
    assert response.status_code == 201
    return client


async def test_me_identity_carries_timezone(app_and_factory) -> None:
    app, _ = app_and_factory
    client = await _client(app)
    me = await client.get("/api/auth/me")
    assert me.json()["timezone"] == ""


async def test_patch_me_sets_and_clears_timezone(app_and_factory) -> None:
    app, _ = app_and_factory
    client = await _client(app)
    res = await client.patch("/api/auth/me", json={"timezone": "Europe/Berlin"})
    assert res.status_code == 200
    assert res.json()["timezone"] == "Europe/Berlin"
    res = await client.patch("/api/auth/me", json={"timezone": None})
    assert res.json()["timezone"] == ""


async def test_patch_me_rejects_unknown_timezone(app_and_factory) -> None:
    app, _ = app_and_factory
    client = await _client(app)
    res = await client.patch("/api/auth/me", json={"timezone": "Mars/Olympus"})
    assert res.status_code == 422


async def test_agent_inject_datetime_round_trip(app_and_factory) -> None:
    app, _ = app_and_factory
    client = await _client(app)
    created = await client.post(
        "/api/agents", json={"name": "Clocky", "model_tags": ["quick"]}
    )
    assert created.status_code == 201
    agent_id = created.json()["id"]
    assert created.json()["assignments"]["inject_datetime"] is False
    patched = await client.patch(
        f"/api/agents/{agent_id}", json={"inject_datetime": True}
    )
    assert patched.status_code == 200
    assert patched.json()["assignments"]["inject_datetime"] is True
    fetched = await client.get(f"/api/agents/{agent_id}")
    assert fetched.json()["assignments"]["inject_datetime"] is True
