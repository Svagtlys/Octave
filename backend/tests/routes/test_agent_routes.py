"""Agent definitions routes (issue #187).

Harness pattern from tests/routes/test_inference_settings_routes.py:
create_sqlite_engine + create_all, DummyHasher auth, bootstrap owner.
Tag defs seed via ModelTagStore so create/patch binding validation has a
registry to check against.
"""

from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Agent, Base, User
from octave.inference.tagging import ModelTagStore
from octave.mcp.config import StdioConfig
from octave.mcp.config_store import McpConfigStore
from octave.mcp.registry import ServerToolInventory
from octave.mcp.tagging import ToolTagStore
from octave.mcp.types import ToolInfo
from octave.middleware import add_error_handlers
from octave.routes.agents import router as agents_router
from octave.routes.auth import router as auth_router


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'agents.db'}")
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
    yield app, factory
    await engine.dispose()


async def _seed_agent(
    factory, assignments: dict, agent_id: str = "a_1", status: str = "active"
) -> None:
    async with factory() as session:
        session.add(
            Agent(
                id=agent_id,
                name="Octave",
                assignments=assignments,
                status=status,
                model_binding={"kind": "tag", "tag": "quick"},
            )
        )
        await session.commit()


async def _seed_tag(factory, name: str = "quick") -> None:
    async with factory() as session:
        await ModelTagStore(session).create_tag_def(name=name)
        await session.commit()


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


# -- GET /agents (list) ---------------------------------------------------------


async def test_list_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/agents")).status_code == 401


async def test_list_returns_all_definitions(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {"tags": ["coding"]}, agent_id="a_1")
    await _seed_agent(factory, {}, agent_id="a_2")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents")
    assert response.status_code == 200
    body = response.json()
    assert {item["id"] for item in body["items"]} == {"a_1", "a_2"}
    (first,) = [i for i in body["items"] if i["id"] == "a_1"]
    assert first["model_binding"] == {"kind": "tag", "tag": "quick"}
    assert first["assignments"]["tags"] == ["coding"]


async def test_member_may_list(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await _make_member(factory)
        await _login(client, "bob")
        assert (await client.get("/api/agents")).status_code == 200


# -- GET /agents/{id} ----------------------------------------------------------


async def test_get_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/agents/a_1")).status_code == 401


async def test_get_returns_validated_assignments(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {"tags": ["coding"]})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "a_1" and body["name"] == "Octave"
    assert body["assignments"]["tags"] == ["coding"]
    # Defaults filled for absent keys (spec §2)
    assert body["assignments"]["tools_default_searchable"] is False
    assert body["assignments"]["token_budget"] is None


async def test_get_corrupt_row_returns_defaults(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {"tags": "corrupt"})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1")
    assert response.status_code == 200
    assert response.json()["assignments"]["tags"] == []


async def test_get_unknown_agent_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        assert (await client.get("/api/agents/nope")).status_code == 404


# -- POST /agents ---------------------------------------------------------------


async def test_create_requires_owner(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory)
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await _make_member(factory)
        await _login(client, "bob")
        response = await client.post(
            "/api/agents", json={"name": "X", "model_tags": ["quick"]}
        )
    assert response.status_code == 403


async def test_create_stores_tag_binding(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory)
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/agents",
            json={"name": "Coder", "model_tags": ["quick"]},
        )
    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Coder"
    assert body["model_binding"] == {"kind": "tag", "tags": ["quick"]}
    assert body["assignments"]["tags"] == []


async def test_create_unknown_tag_422(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/agents", json={"name": "X", "model_tags": ["nope"]}
        )
    assert response.status_code == 422


async def test_create_bad_tag_shape_422(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/agents", json={"name": "X", "model_tags": ["Bad Tag"]}
        )
    assert response.status_code == 422


async def test_create_name_bounds_422(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory)
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        empty = await client.post(
            "/api/agents", json={"name": "", "model_tags": ["quick"]}
        )
        long = await client.post(
            "/api/agents", json={"name": "x" * 65, "model_tags": ["quick"]}
        )
    assert empty.status_code == 422
    assert long.status_code == 422


# -- PATCH /agents/{id} ----------------------------------------------------------


async def test_patch_requires_owner(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await _make_member(factory)
        await _login(client, "bob")
        response = await client.patch("/api/agents/a_1", json={"tags": ["x"]})
    assert response.status_code == 403


async def test_patch_merges_assignments(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {"tags": ["coding"]})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch(
            "/api/agents/a_1", json={"token_budget": 500}
        )
    assert response.status_code == 200
    body = response.json()
    assert body["assignments"]["token_budget"] == 500
    assert body["assignments"]["tags"] == ["coding"]  # sibling preserved


async def test_patch_name(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch("/api/agents/a_1", json={"name": "New"})
    assert response.status_code == 200
    assert response.json()["name"] == "New"


async def test_patch_model_tag_revalidates(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    await _seed_tag(factory, "deep")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        ok = await client.patch("/api/agents/a_1", json={"model_tags": ["deep"]})
        bad = await client.patch("/api/agents/a_1", json={"model_tags": ["ghost"]})
    assert ok.status_code == 200
    assert ok.json()["model_binding"] == {"kind": "tag", "tags": ["deep"]}
    assert bad.status_code == 422


async def test_patch_null_model_tag_422(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch("/api/agents/a_1", json={"model_tags": None})
        empty = await client.patch("/api/agents/a_1", json={"model_tags": []})
    assert response.status_code == 422
    assert empty.status_code == 422


async def test_patch_bad_tag_in_assignments_422(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch(
            "/api/agents/a_1", json={"tags": ["Has Space"]}
        )
    assert response.status_code == 422


async def test_patch_unknown_agent_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch("/api/agents/nope", json={"name": "X"})
        assert response.status_code == 404


# -- DELETE /agents/{id} ----------------------------------------------------------


async def test_delete_requires_owner(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await _make_member(factory)
        await _login(client, "bob")
        assert (await client.delete("/api/agents/a_1")).status_code == 403


async def test_delete_octave_default_409(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {}, agent_id="octave-default")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        assert (await client.delete("/api/agents/octave-default")).status_code == 409


async def test_delete_serving_agent_409(app_and_factory) -> None:
    app, factory = app_and_factory
    from octave.agent.instances import AgentInstanceManager
    from octave.db.models import Session

    async with await _client(app) as client:
        await _bootstrap_owner(client)
        # The bootstrapped owner owns the session the agent serves.
        alice = (await client.get("/api/auth/me")).json()["id"]
        async with factory() as session:
            session.add(
                Agent(
                    id="a_serving",
                    name="Serving",
                    assignments={},
                    model_binding={"kind": "tag", "tag": "quick"},
                )
            )
            await session.flush()
            session.add(
                Session(id="s_1", created_by_user_id=alice, status="active")
            )
            await session.flush()
            await AgentInstanceManager(session).spawn(
                agent_id="a_serving", session_id="s_1"
            )
            await session.commit()
        assert (await client.delete("/api/agents/a_serving")).status_code == 409


async def test_delete_removes_definition(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        assert (await client.delete("/api/agents/a_1")).status_code == 204
        assert (await client.get("/api/agents/a_1")).status_code == 404


async def test_delete_unknown_agent_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        assert (await client.delete("/api/agents/nope")).status_code == 404


# -- GET /agents/{id}/tool-availability (issue #185) ---------------------------


class FleetStubRegistry:
    """ToolRegistry stand-in exposing the fleet-wide inventory() the
    availability route's ToolTagFilter join needs."""

    def __init__(self, inventories: dict[str, ServerToolInventory]) -> None:
        self._inventories = inventories

    async def inventory(self) -> list[ServerToolInventory]:
        return list(self._inventories.values())


def _inv(server_id: str, *, name: str = "Alpha", tools: list[ToolInfo] | None = None):
    return ServerToolInventory(
        server_id=server_id,
        server_name=name,
        state="connected",
        tools=tools or [],
    )


def _tool(name: str) -> ToolInfo:
    return ToolInfo(
        name=name, description=f"{name} does things", input_schema={"type": "object"}
    )


async def _seed_fleet(factory) -> str:
    """One McpServer row (tag assignments need it); returns its id."""
    async with factory() as session:
        server = await McpConfigStore(session).create(
            name="Alpha", config=StdioConfig(command="a")
        )
        await session.commit()
    return server.id


async def _tag_tool(factory, server_id: str, tool_name: str, tags: list[str]) -> None:
    async with factory() as session:
        store = ToolTagStore(session)
        for tag in tags:
            if await store.get_tag_def(tag) is None:
                await store.create_tag_def(name=tag)
        await store.assign_tags(server_id=server_id, tool_name=tool_name, tags=tags)
        await session.commit()


async def test_availability_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.mcp_registry = FleetStubRegistry({})
    async with await _client(app) as client:
        response = await client.get("/api/agents/a_1/tool-availability")
    assert response.status_code == 401


async def test_availability_unknown_agent_404(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.mcp_registry = FleetStubRegistry({})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/nope/tool-availability")
    assert response.status_code == 404


async def test_availability_without_registry_503(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1/tool-availability")
    assert response.status_code == 503


async def test_availability_member_readable(app_and_factory) -> None:
    app, factory = app_and_factory
    app.state.mcp_registry = FleetStubRegistry({})
    await _seed_agent(factory, {})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await _make_member(factory)
        await _login(client, "bob")
        response = await client.get("/api/agents/a_1/tool-availability")
    assert response.status_code == 200


async def test_availability_tagged_targeting(app_and_factory) -> None:
    """Matching tag → injected; non-matching tag → searchable; untagged →
    injected (flag off). Mirrors the #182 policy scenario table."""
    app, factory = app_and_factory
    server_id = await _seed_fleet(factory)
    await _tag_tool(factory, server_id, "deploy", ["ops"])
    await _seed_agent(factory, {"tags": ["coding"]})
    app.state.mcp_registry = FleetStubRegistry(
        {server_id: _inv(server_id, tools=[_tool("deploy"), _tool("read")])}
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1/tool-availability")
    assert response.status_code == 200
    body = response.json()
    tiers = {t["name"]: t["tier"] for s in body["servers"] for t in s["tools"]}
    assert tiers == {"deploy": "searchable", "read": "injected"}
    assert body["counts"] == {"injected": 1, "searchable": 1}


async def test_availability_tag_match_injects(app_and_factory) -> None:
    app, factory = app_and_factory
    server_id = await _seed_fleet(factory)
    await _tag_tool(factory, server_id, "deploy", ["coding"])
    await _seed_agent(factory, {"tags": ["coding"]})
    app.state.mcp_registry = FleetStubRegistry(
        {server_id: _inv(server_id, tools=[_tool("deploy")])}
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1/tool-availability")
    tool = response.json()["servers"][0]["tools"][0]
    assert tool["tier"] == "injected"
    assert tool["tags"] == ["coding"]


async def test_availability_flag_flips_untagged_default(app_and_factory) -> None:
    app, factory = app_and_factory
    server_id = await _seed_fleet(factory)
    await _seed_agent(factory, {"tools_default_searchable": True})
    app.state.mcp_registry = FleetStubRegistry(
        {server_id: _inv(server_id, tools=[_tool("read")])}
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1/tool-availability")
    body = response.json()
    assert body["servers"][0]["tools"][0]["tier"] == "searchable"
    assert body["tools_default_searchable"] is True


async def test_availability_corrupt_assignments_read_lenient(app_and_factory) -> None:
    """Corrupt JSON → defaults (spec D4): flag off, no tags → all injected."""
    app, factory = app_and_factory
    server_id = await _seed_fleet(factory)
    await _seed_agent(factory, {"tags": "not-a-list"})
    app.state.mcp_registry = FleetStubRegistry(
        {server_id: _inv(server_id, tools=[_tool("read")])}
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1/tool-availability")
    body = response.json()
    assert body["agent_tags"] == []
    assert body["servers"][0]["tools"][0]["tier"] == "injected"


async def test_availability_echoes_agent_and_carries_no_config(app_and_factory) -> None:
    app, factory = app_and_factory
    server_id = await _seed_fleet(factory)
    await _seed_agent(factory, {"tags": ["Coding"]}, agent_id="a_1")
    app.state.mcp_registry = FleetStubRegistry(
        {server_id: _inv(server_id, name="Alpha", tools=[])}
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1/tool-availability")
    body = response.json()
    assert body["agent_id"] == "a_1"
    assert body["agent_name"] == "Octave"
    assert body["agent_tags"] == ["coding"]  # effective_tags case-folds (#34)
    assert body["servers"][0]["state"] == "connected"
    # Redaction: no config material anywhere in the payload.
    assert "command" not in response.text


async def test_availability_footnotes_enabled_unregistered(app_and_factory) -> None:
    """Enabled row absent from the fleet → disconnected_servers (D6)."""
    app, factory = app_and_factory
    await _seed_fleet(factory)  # enabled row, not in the stub registry
    await _seed_agent(factory, {})
    app.state.mcp_registry = FleetStubRegistry(
        {"live": _inv("live", name="Beta", tools=[_tool("read")])}
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1/tool-availability")
    body = response.json()
    assert body["disconnected_servers"] == ["Alpha"]
    assert [s["server_name"] for s in body["servers"]] == ["Beta"]


async def test_availability_excludes_disabled_from_footnote(app_and_factory) -> None:
    app, factory = app_and_factory
    async with factory() as session:
        off = await McpConfigStore(session).create(
            name="Old", config=StdioConfig(command="o"), enabled=False
        )
        await session.commit()
        off_id = off.id
    await _seed_agent(factory, {})
    app.state.mcp_registry = FleetStubRegistry({})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1/tool-availability")
    assert response.json()["disconnected_servers"] == []
    assert off_id  # row exists; it's simply disabled
