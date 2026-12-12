"""MCP tool-tag HTTP surface (PR #194): def CRUD over octave.mcp.tagging.

Harness from tests/routes/test_mcp_servers_routes.py: plain sqlite,
DummyHasher, bootstrap owner. No fleet stubs — these routes are pure DB
wrappers over ToolTagStore (spec D: no registry dependency).
"""

from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, McpServer, User
from octave.mcp.tagging import ToolTagStore
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.mcp_tags import router as mcp_tags_router


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'tags.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(mcp_tags_router, prefix="/api")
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


async def _seed_server(
    factory, server_id: str, *, tool_tags: dict[str, list[str]] | None = None
) -> None:
    async with factory() as session:
        session.add(
            McpServer(
                id=server_id,
                name=f"srv-{server_id}",
                transport="stdio",
                command="cmd",
                tool_tags=tool_tags,
            )
        )
        await session.commit()


# -- auth gates ------------------------------------------------------------------


async def test_registry_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        response = await client.get("/api/mcp/tags")
    assert response.status_code == 401


async def test_member_reads_ok_writes_forbidden(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        assert (await client.get("/api/mcp/tags")).status_code == 200
        assert (
            await client.post("/api/mcp/tags", json={"name": "ops"})
        ).status_code == 403


# -- def CRUD --------------------------------------------------------------------


async def test_create_and_list_defs(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        created = await client.post(
            "/api/mcp/tags", json={"name": "file_ops", "description": "File work"}
        )
        assert created.status_code == 201
        assert created.json() == {"name": "file_ops", "description": "File work"}
        listed = await client.get("/api/mcp/tags")
    assert listed.json() == {"tags": [{"name": "file_ops", "description": "File work"}]}


async def test_create_duplicate_409(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.post("/api/mcp/tags", json={"name": "ops"})
        second = await client.post("/api/mcp/tags", json={"name": "ops"})
    assert second.status_code == 409


async def test_create_invalid_name_422(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post("/api/mcp/tags", json={"name": "Bad Name"})
    assert response.status_code == 422


async def test_update_description(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.post("/api/mcp/tags", json={"name": "ops"})
        patched = await client.patch(
            "/api/mcp/tags/ops", json={"description": "Ops work"}
        )
        assert patched.status_code == 200
        assert patched.json() == {"name": "ops", "description": "Ops work"}
        missing = await client.patch("/api/mcp/tags/nope", json={"description": "x"})
    assert missing.status_code == 404


async def test_delete_unreferenced_204_then_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.post("/api/mcp/tags", json={"name": "ops"})
        assert (await client.delete("/api/mcp/tags/ops")).status_code == 204
        assert (await client.delete("/api/mcp/tags/ops")).status_code == 404


async def test_delete_referenced_409_carries_server_ids(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_server(factory, "s1", tool_tags={"deploy": ["ops"]})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.post("/api/mcp/tags", json={"name": "ops"})
        blocked = await client.delete("/api/mcp/tags/ops")
        assert blocked.status_code == 409
        detail = blocked.json()["detail"]
        assert detail["error"] == "McpTagInUse"
        assert detail["server_ids"] == ["s1"]
        forced = await client.delete("/api/mcp/tags/ops?force=true")
        assert forced.status_code == 204
    async with factory() as session:
        store = ToolTagStore(session)
        assert await store.get_tag_def("ops") is None
        assert await store.tag_map_for("s1") == {}  # assignments stripped


# -- assignments: GET map + PUT per-tool (issue #194) ------------------------------


async def test_get_tags_unknown_server_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/servers/nope/tags")
    assert response.status_code == 404


async def test_get_tags_stopped_server_serves_stored(app_and_factory) -> None:
    """Row-only (never in the fleet) still serves its stored map — the API is
    inventory-agnostic (spec §2); the UI owns the running-server rule."""
    app, factory = app_and_factory
    await _seed_server(factory, "s1", tool_tags={"deploy": ["ops"]})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/servers/s1/tags")
    assert response.status_code == 200
    assert response.json() == {"server_id": "s1", "tags": {"deploy": ["ops"]}}


async def test_get_tags_corrupt_map_degrades(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_server(factory, "s1", tool_tags={"deploy": "not-a-list"})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/servers/s1/tags")
    assert response.json() == {"server_id": "s1", "tags": {}}


async def test_put_assign_and_clear(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_server(factory, "s1")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.post("/api/mcp/tags", json={"name": "ops"})
        assigned = await client.put(
            "/api/mcp/servers/s1/tags/deploy", json={"tags": ["ops"]}
        )
        assert assigned.status_code == 200
        assert assigned.json() == {
            "server_id": "s1",
            "tool_name": "deploy",
            "tags": ["ops"],
        }
        cleared = await client.put("/api/mcp/servers/s1/tags/deploy", json={"tags": []})
        assert cleared.json()["tags"] == []
    async with factory() as session:
        assert await ToolTagStore(session).tag_map_for("s1") == {}


async def test_put_full_replacement_sorted(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_server(factory, "s1", tool_tags={"deploy": ["old"]})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        for name in ("zeta", "alpha"):
            await client.post("/api/mcp/tags", json={"name": name})
        response = await client.put(
            "/api/mcp/servers/s1/tags/deploy", json={"tags": ["zeta", "alpha"]}
        )
    assert response.json()["tags"] == ["alpha", "zeta"]  # "old" replaced


async def test_put_undefined_tag_422(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_server(factory, "s1")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/mcp/servers/s1/tags/deploy", json={"tags": ["ghost"]}
        )
    assert response.status_code == 422


async def test_put_unknown_server_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/mcp/servers/nope/tags/deploy", json={"tags": []}
        )
    assert response.status_code == 404


async def test_put_member_forbidden(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_server(factory, "s1")
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.put(
            "/api/mcp/servers/s1/tags/deploy", json={"tags": []}
        )
    assert response.status_code == 403
