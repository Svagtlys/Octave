"""MCP servers CRUD HTTP contract (deletion PR 2, ADR 0004).

Rows only — the fleet sync / test-probe / tool-explorer endpoints were
deleted with the in-house MCP client. Harness per the settings-routes
precedent: plain sqlite, DummyHasher, bootstrap owner.
"""

from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, User
from octave.db.models.mcp import McpServer
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.mcp_servers import router as mcp_router


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'servers.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(mcp_router, prefix="/api")
    yield app, factory
    await engine.dispose()


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _bootstrap_owner(client: AsyncClient) -> None:
    response = await client.post(
        "/api/auth/bootstrap",
        json={"username": "alice", "password": "pw", "display_name": "Alice"},
    )
    assert response.status_code == 201


async def _make_member(factory, username: str = "bob") -> None:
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


async def test_crud_roundtrip_owner(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)

        created = await client.post(
            "/api/mcp/servers",
            json={
                "name": "Alpha",
                "transport": "stdio",
                "command": "run-alpha",
                "args": ["--x"],
                "env": {"TOKEN": "s3cret"},
            },
        )
        assert created.status_code == 201
        detail = created.json()
        server_id = detail["id"]
        assert detail["env_keys"] == {"TOKEN": None}  # keys visible, values not

        listed = await client.get("/api/mcp/servers")
        assert listed.status_code == 200
        (row,) = listed.json()["servers"]
        assert row == {
            "id": server_id,
            "name": "Alpha",
            "transport": "stdio",
            "enabled": True,
            "state": "configured",
        }

        got = await client.get(f"/api/mcp/servers/{server_id}")
        assert got.status_code == 200
        assert got.json()["args"] == ["--x"]

        toggled = await client.patch(
            f"/api/mcp/servers/{server_id}", json={"enabled": False}
        )
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False
        listed = await client.get("/api/mcp/servers")
        assert listed.json()["servers"][0]["state"] == "disabled"

        assert (await client.delete(f"/api/mcp/servers/{server_id}")).status_code == 204
        assert (await client.get(f"/api/mcp/servers/{server_id}")).status_code == 404


async def test_update_merges_secrets_and_rejects_name_takeover(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        first = await client.post(
            "/api/mcp/servers",
            json={"name": "A", "transport": "stdio", "command": "a", "env": {"K": "1"}},
        )
        await client.post(
            "/api/mcp/servers",
            json={"name": "B", "transport": "http", "url": "http://b"},
        )
        sid = first.json()["id"]

        # null value = keep stored secret; new value replaces it
        updated = await client.put(
            f"/api/mcp/servers/{sid}",
            json={
                "transport": "stdio",
                "command": "a2",
                "env": {"K": None, "NEW": "2"},
            },
        )
        assert updated.status_code == 200
        async with factory() as session:
            row = await session.get(McpServer, sid)
        assert row.command == "a2"
        assert set(row.env) == {"K", "NEW"}

        taken = await client.put(
            f"/api/mcp/servers/{sid}", json={"name": "B", "transport": "stdio"}
        )
        assert taken.status_code == 409


async def test_validation_and_auth(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await _make_member(factory)

        bad = await client.post(
            "/api/mcp/servers", json={"name": "X", "transport": "stdio"}
        )
        assert bad.status_code == 422  # stdio without command

        await _login(client, "bob")
        member_list = await client.get("/api/mcp/servers")
        assert member_list.status_code == 200  # reading is visibility
        member_write = await client.post(
            "/api/mcp/servers",
            json={"name": "Nope", "transport": "stdio", "command": "n"},
        )
        assert member_write.status_code == 403
        member_detail = await client.get("/api/mcp/servers/whatever")
        assert member_detail.status_code == 403


async def test_removed_endpoints_are_gone(app_and_factory) -> None:
    """sync/test/tools were deleted with the in-house client."""
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        for method, path in [
            ("post", "/api/mcp/servers/sync"),
            ("post", "/api/mcp/servers/test"),
            ("get", "/api/mcp/tools"),
            ("get", "/api/mcp/servers/x/tools"),
            ("post", "/api/mcp/servers/x/tools/refresh"),
        ]:
            response = await getattr(client, method)(path)
            # 405 is also "gone": the path may collide with /servers/{id}
            # under a different verb, but no POST handler exists anymore.
            assert response.status_code in (404, 405), (
                method,
                path,
                response.status_code,
            )
