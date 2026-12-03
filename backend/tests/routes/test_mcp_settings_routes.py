"""MCP global settings routes (issue #58)."""

from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, User
from octave.mcp.config import McpSettings
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.settings_mcp import router as settings_mcp_router


class RecordingManager:
    def __init__(self) -> None:
        self.calls: list[McpSettings] = []

    def update_settings(self, settings: McpSettings) -> None:
        self.calls.append(settings)


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'mcpsettings.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    app.state.mcp_manager = RecordingManager()
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(settings_mcp_router, prefix="/api")
    yield app, factory
    await engine.dispose()


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _bootstrap_owner(client: AsyncClient) -> None:
    assert (
        await client.post(
            "/api/auth/bootstrap",
            json={"username": "alice", "password": "pw", "display_name": "Alice"},
        )
    ).status_code == 201


async def _make_member(factory) -> None:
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


async def _login(client: AsyncClient, username: str) -> None:
    assert (
        await client.post(
            "/api/auth/login", json={"username": username, "password": "pw"}
        )
    ).status_code == 200


VALID_BODY = {
    "default_transport": "http",
    "request_timeout_seconds": 20.0,
    "initialize_timeout_seconds": 15.0,
    "restart_base_delay_seconds": 2.0,
    "restart_max_delay_seconds": 45.0,
    "restart_max_attempts": 4,
}


async def test_get_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/settings/mcp")).status_code == 401


async def test_get_without_row_reports_env_source(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/mcp")
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "env"
    # McpSettings has no transport field; the route defaults it to stdio.
    assert body["default_transport"] == "stdio"
    assert body["request_timeout_seconds"] == 30.0
    assert "list_tools_max_pages" not in body  # env-only knobs not exposed


async def test_put_persists_and_updates_manager(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put("/api/settings/mcp", json=VALID_BODY)
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "db"
    assert body["default_transport"] == "http"
    assert body["restart_max_attempts"] == 4
    manager = app.state.mcp_manager
    assert len(manager.calls) == 1
    assert manager.calls[0].request_timeout_seconds == 20.0


async def test_put_member_forbidden(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.put("/api/settings/mcp", json=VALID_BODY)
        assert response.status_code == 403


async def test_put_rejects_inverted_delays(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/mcp",
            json={**VALID_BODY, "restart_max_delay_seconds": 0.5},
        )
    assert response.status_code == 422


async def test_put_rejects_non_positive_timeout(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/mcp",
            json={**VALID_BODY, "request_timeout_seconds": 0},
        )
    assert response.status_code == 422


async def test_put_rejects_bad_transport(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/mcp", json={**VALID_BODY, "default_transport": "grpc"}
        )
    assert response.status_code == 422


async def test_put_without_manager_still_persists(app_and_factory) -> None:
    app, _ = app_and_factory
    del app.state.mcp_manager
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put("/api/settings/mcp", json=VALID_BODY)
    assert response.status_code == 200
    assert response.json()["source"] == "db"
