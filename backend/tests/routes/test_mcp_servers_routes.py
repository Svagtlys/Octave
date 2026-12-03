"""POST /api/mcp/servers/sync (issue #172).

Harness from tests/routes/test_inference_settings_routes.py: plain sqlite,
DummyHasher, bootstrap owner. The synchronizer is a recording stub on
app.state — sync semantics are covered by tests/mcp/test_sync.py; this file
pins the HTTP contract (auth, 503, shape, rows passed through).
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, McpServer, User
from octave.mcp.config import HttpConfig, StdioConfig
from octave.mcp.config_store import McpConfigStore
from octave.mcp.errors import McpConfigError
from octave.mcp.manager import ServerStatus
from octave.mcp.registry import ServerToolInventory
from octave.mcp.sync import SyncReport
from octave.mcp.types import ToolInfo
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.mcp_servers import McpServerView, _merge_server_views
from octave.routes.mcp_servers import router as mcp_router


class RecordingSync:
    def __init__(self, report: SyncReport) -> None:
        self.report = report
        self.rows_seen: list[object] | None = None

    async def sync_rows(self, rows) -> SyncReport:  # noqa: ANN001 - duck type
        self.rows_seen = list(rows)
        return self.report


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'sync.db'}")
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


async def test_sync_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.mcp_sync = RecordingSync(SyncReport())
    async with await _client(app) as client:
        response = await client.post("/api/mcp/servers/sync")
    assert response.status_code == 401


async def test_sync_member_forbidden(app_and_factory) -> None:
    app, factory = app_and_factory
    app.state.mcp_sync = RecordingSync(SyncReport())
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.post("/api/mcp/servers/sync")
    assert response.status_code == 403


async def test_sync_without_state_503(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post("/api/mcp/servers/sync")
    assert response.status_code == 503


async def test_sync_owner_passes_all_rows_and_returns_report(app_and_factory) -> None:
    app, factory = app_and_factory
    report = SyncReport(started=("x",), unchanged=("a",))
    stub = RecordingSync(report)
    app.state.mcp_sync = stub
    async with factory() as session:
        store = McpConfigStore(session)
        await store.create(name="Alpha", config=StdioConfig(command="a"))
        await store.create(name="Beta", config=StdioConfig(command="b"), enabled=False)
        await session.commit()
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post("/api/mcp/servers/sync")
    assert response.status_code == 200
    assert response.json() == {
        "started": ["x"],
        "stopped": [],
        "replaced": [],
        "renamed": [],
        "unchanged": ["a"],
        "skipped": [],
        "failed": [],
    }
    assert stub.rows_seen is not None
    assert len(stub.rows_seen) == 2  # ALL rows, disabled included


async def test_sync_persists_nothing(app_and_factory) -> None:
    """Sync is read-only: rows survive untouched."""
    app, factory = app_and_factory
    app.state.mcp_sync = RecordingSync(SyncReport())
    async with factory() as session:
        await McpConfigStore(session).create(
            name="Alpha", config=StdioConfig(command="a")
        )
        await session.commit()
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        assert (await client.post("/api/mcp/servers/sync")).status_code == 200
    async with factory() as session:
        assert len(await McpConfigStore(session).list_rows()) == 1


# --- GET /api/mcp/servers: merge derivation (issue #47) ---


def _row(id_: str, *, enabled: bool = True, transport: str = "stdio") -> McpServer:
    """Detached ORM row — merge only reads attributes, no session needed."""
    return McpServer(
        id=id_,
        name=id_.title(),
        enabled=enabled,
        transport=transport,
        command="cmd" if transport == "stdio" else None,
        url="http://x" if transport == "http" else None,
    )


def _status(
    id_: str, state: str = "connected", last_error: str | None = None
) -> ServerStatus:
    return ServerStatus(
        id=id_,
        name=id_.title(),
        state=state,  # type: ignore[arg-type]
        transport="stdio",
        restart_count=0,
        consecutive_failures=0,
        last_error=last_error,
        last_state_change=datetime.now(UTC),
    )


def test_merge_disabled_row_wins_over_fleet_state() -> None:
    views = _merge_server_views(
        [_row("a", enabled=False)], [_status("a", "connected")]
    )
    assert views == [
        McpServerView(
            id="a", name="A", transport="stdio", enabled=False,
            state="disabled", last_error=None,
        )
    ]


def test_merge_enabled_without_fleet_entry_is_stopped() -> None:
    views = _merge_server_views([_row("a")], [])
    assert views[0].state == "stopped"
    assert views[0].last_error is None


def test_merge_enabled_with_fleet_entry_passes_state_and_error() -> None:
    views = _merge_server_views(
        [_row("a")], [_status("a", "crashed", last_error="boom")]
    )
    assert views[0].state == "crashed"
    assert views[0].last_error == "boom"


def test_merge_disabled_row_keeps_fleet_last_error_when_present() -> None:
    views = _merge_server_views(
        [_row("a", enabled=False)], [_status("a", "crashed", last_error="boom")]
    )
    assert views[0].state == "disabled"
    assert views[0].last_error == "boom"


def test_merge_preserves_row_order_and_skips_fleet_only_ids() -> None:
    """Rows drive the list; fleet-only ids (no DB row) are not listed."""
    views = _merge_server_views(
        [_row("b"), _row("a", transport="http")],
        [_status("ghost"), _status("b", "restarting")],
    )
    assert [v.id for v in views] == ["b", "a"]
    assert views[0].state == "restarting"
    assert views[1].transport == "http"


class StubManager:
    def __init__(self, statuses: list[ServerStatus]) -> None:
        self._statuses = statuses

    def status(self) -> list[ServerStatus]:
        return list(self._statuses)


async def test_list_servers_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.mcp_manager = StubManager([])
    async with await _client(app) as client:
        response = await client.get("/api/mcp/servers")
    assert response.status_code == 401


async def test_list_servers_member_readable(app_and_factory) -> None:
    """Visibility for members (inference-settings GET precedent); only
    sync (mutation) stays owner-gated."""
    app, factory = app_and_factory
    app.state.mcp_manager = StubManager([])
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.get("/api/mcp/servers")
    assert response.status_code == 200


async def test_list_servers_without_manager_503(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/servers")
    assert response.status_code == 503


async def test_list_servers_derivation_over_http(app_and_factory) -> None:
    app, factory = app_and_factory
    async with factory() as session:
        store = McpConfigStore(session)
        alpha = await store.create(name="alpha", config=StdioConfig(command="a"))
        await store.create(name="beta", config=StdioConfig(command="b"))
        await store.create(
            name="gamma", config=StdioConfig(command="g"), enabled=False
        )
        delta = await store.create(
            name="delta", config=StdioConfig(command="d"), enabled=False
        )
        await session.commit()
    # Fleet statuses are keyed by row id (sync registers by row.id, #172).
    app.state.mcp_manager = StubManager(
        [
            _status(alpha.id, "connected"),
            _status(delta.id, "crashed", last_error="connection refused"),
        ]
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/servers")
    assert response.status_code == 200
    by_name = {s["name"]: s for s in response.json()["servers"]}
    assert by_name["alpha"]["state"] == "connected"
    assert by_name["beta"]["state"] == "stopped"
    assert by_name["gamma"]["state"] == "disabled"
    assert by_name["delta"]["state"] == "disabled"
    assert by_name["delta"]["last_error"] == "connection refused"


async def test_list_servers_never_serializes_secrets(app_and_factory) -> None:
    app, factory = app_and_factory
    app.state.mcp_manager = StubManager([])
    async with factory() as session:
        await McpConfigStore(session).create(
            name="httpd",
            config=HttpConfig(
                url="http://internal:9000",
                headers={"Authorization": "Bearer topsecret"},
            ),
        )
        await McpConfigStore(session).create(
            name="stdiod", config=StdioConfig(command="srv", env={"TOKEN": "shhh"})
        )
        await session.commit()
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/servers")
    body = response.text
    assert "topsecret" not in body and "shhh" not in body
    for server in response.json()["servers"]:
        assert set(server) == {
            "id",
            "name",
            "transport",
            "enabled",
            "state",
            "last_error",
        }


# --- CRUD + probe routes (issue #48) ---


class CrudSyncStub:
    """Records apply_row/remove_row calls; full sync stays a no-op."""

    def __init__(self) -> None:
        self.applied: list[str] = []
        self.removed: list[str] = []

    async def sync_rows(self, rows):  # noqa: ANN001, ANN201 - duck type
        return SyncReport()

    async def apply_row(self, row) -> None:  # noqa: ANN001 - duck type
        self.applied.append(row.id)

    async def remove_row(self, id: str) -> None:
        self.removed.append(id)


async def _seed_stdio(factory, *, name="Alpha", env=None, enabled=True) -> str:
    async with factory() as session:
        entry = await McpConfigStore(session).create(
            name=name,
            config=StdioConfig(command="run", args=["--x"], env=env or {}),
            enabled=enabled,
        )
        await session.commit()
        return entry.id


@pytest_asyncio.fixture
async def crud_app(app_and_factory):
    app, factory = app_and_factory
    app.state.mcp_sync = CrudSyncStub()
    return app, factory


async def test_crud_member_forbidden_everywhere(crud_app) -> None:
    app, factory = crud_app
    await _make_member(factory)
    body = {"name": "N", "transport": "stdio", "command": "c"}
    async with await _client(app) as client:
        await _login(client, "bob")
        assert (await client.get("/api/mcp/servers/any")).status_code == 403
        assert (await client.post("/api/mcp/servers", json=body)).status_code == 403
        assert (
            await client.put("/api/mcp/servers/any", json={"name": "X"})
        ).status_code == 403
        assert (
            await client.patch("/api/mcp/servers/any", json={"enabled": False})
        ).status_code == 403
        assert (await client.delete("/api/mcp/servers/any")).status_code == 403
        assert (
            await client.post("/api/mcp/servers/test", json=body)
        ).status_code == 403


async def test_create_returns_detail_and_applies(crud_app) -> None:
    app, factory = crud_app
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/mcp/servers",
            json={
                "name": "Alpha",
                "transport": "stdio",
                "command": "run",
                "args": ["--x"],
                "env": {"TOKEN": "s3cret"},
            },
        )
    assert response.status_code == 201
    detail = response.json()
    assert detail["name"] == "Alpha"
    assert detail["transport"] == "stdio"
    assert detail["command"] == "run"
    assert detail["args"] == ["--x"]
    assert detail["env_keys"] == {"TOKEN": None}  # values never serialize
    assert "s3cret" not in response.text
    assert len(app.state.mcp_sync.applied) == 1
    async with factory() as session:
        assert len(await McpConfigStore(session).list_rows()) == 1


async def test_create_duplicate_name_409(crud_app) -> None:
    app, factory = crud_app
    await _seed_stdio(factory, name="Alpha")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/mcp/servers",
            json={"name": "Alpha", "transport": "stdio", "command": "c"},
        )
    assert response.status_code == 409


async def test_create_incoherent_422(crud_app) -> None:
    app, _ = crud_app
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        assert (
            await client.post(
                "/api/mcp/servers", json={"name": "A", "transport": "stdio"}
            )
        ).status_code == 422  # stdio without command
        assert (
            await client.post(
                "/api/mcp/servers", json={"name": "B", "transport": "http"}
            )
        ).status_code == 422  # http without url


async def test_detail_masks_secret_values(crud_app) -> None:
    app, factory = crud_app
    server_id = await _seed_stdio(factory, env={"TOKEN": "s3cret", "OTHER": "x"})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get(f"/api/mcp/servers/{server_id}")
    assert response.status_code == 200
    assert response.json()["env_keys"] == {"TOKEN": None, "OTHER": None}
    assert "s3cret" not in response.text


async def test_detail_unknown_404(crud_app) -> None:
    app, _ = crud_app
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        assert (await client.get("/api/mcp/servers/nope")).status_code == 404


async def test_update_blank_keeps_stored_secret(crud_app) -> None:
    app, factory = crud_app
    server_id = await _seed_stdio(factory, env={"A": "1", "B": "2"})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            f"/api/mcp/servers/{server_id}",
            json={"env": {"A": None, "C": "3"}},  # A keep, B delete, C add
        )
    assert response.status_code == 200
    async with factory() as session:
        entry = await McpConfigStore(session).get(server_id)
    assert entry.config.env == {"A": "1", "C": "3"}


async def test_update_blank_unknown_key_422(crud_app) -> None:
    app, factory = crud_app
    server_id = await _seed_stdio(factory, env={"A": "1"})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            f"/api/mcp/servers/{server_id}", json={"env": {"GHOST": None}}
        )
    assert response.status_code == 422


async def test_update_transport_change_requires_fields(crud_app) -> None:
    app, factory = crud_app
    server_id = await _seed_stdio(factory)
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        assert (
            await client.put(
                f"/api/mcp/servers/{server_id}", json={"transport": "http"}
            )
        ).status_code == 422  # switching transports needs the new url
        ok = await client.put(
            f"/api/mcp/servers/{server_id}",
            json={"transport": "http", "url": "http://remote/mcp"},
        )
    assert ok.status_code == 200
    async with factory() as session:
        entry = await McpConfigStore(session).get(server_id)
    assert entry.config.url == "http://remote/mcp"


async def test_toggle_enabled_round_trip(crud_app) -> None:
    app, factory = crud_app
    server_id = await _seed_stdio(factory)
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch(
            f"/api/mcp/servers/{server_id}", json={"enabled": False}
        )
    assert response.status_code == 200
    assert response.json()["enabled"] is False
    async with factory() as session:
        entry = await McpConfigStore(session).get(server_id)
    assert entry.enabled is False
    assert app.state.mcp_sync.removed == []  # apply_row, not remove_row
    assert len(app.state.mcp_sync.applied) == 1


async def test_delete_removes_row_and_fleet_entry(crud_app) -> None:
    app, factory = crud_app
    server_id = await _seed_stdio(factory)
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.delete(f"/api/mcp/servers/{server_id}")
    assert response.status_code == 204
    assert app.state.mcp_sync.removed == [server_id]
    async with factory() as session:
        assert await McpConfigStore(session).get(server_id) is None
    async with await _client(app) as client:
        await _login(client, "alice")  # owner already bootstrapped above
        assert (
            await client.delete(f"/api/mcp/servers/{server_id}")
        ).status_code == 404


async def test_test_endpoint_probes_and_persists_nothing(
    crud_app, monkeypatch
) -> None:
    from octave.mcp.probe import ProbeResult
    from octave.routes import mcp_servers as routes_module

    seen: list = []

    async def fake_probe(config, *, settings=None):  # noqa: ANN001
        seen.append(config)
        return ProbeResult(ok=True, tool_count=7, error=None)

    monkeypatch.setattr(routes_module, "probe_server", fake_probe)
    app, factory = crud_app
    server_id = await _seed_stdio(factory, env={"TOKEN": "s3cret"})
    async with factory() as session:
        rows_before = len(await McpConfigStore(session).list_rows())
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/mcp/servers/test",
            json={
                "server_id": server_id,
                "transport": "stdio",
                "command": "edited-cmd",
                "env": {"TOKEN": None},  # blank = keep the stored secret
            },
        )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "tool_count": 7, "error": None}
    assert seen[0].command == "edited-cmd"  # unsaved form value used
    assert seen[0].env == {"TOKEN": "s3cret"}  # merged with stored secret
    async with factory() as session:
        assert len(await McpConfigStore(session).list_rows()) == rows_before


async def test_crud_without_fleet_state_503(app_and_factory) -> None:
    app, factory = app_and_factory  # no mcp_sync on state
    server_id = await _seed_stdio(factory)
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch(
            f"/api/mcp/servers/{server_id}", json={"enabled": False}
        )
    assert response.status_code == 503


# --- GET /api/mcp/servers/{id}/tools (issue #49) ---


class StubRegistry:
    """ToolRegistry stand-in keyed by id; unknown ids raise McpConfigError
    exactly like the real registry's manager.status_of."""

    def __init__(self, inventories: dict[str, ServerToolInventory]) -> None:
        self._inventories = inventories
        self.refresh_calls: list[str] = []

    async def inventory_for(self, id: str) -> ServerToolInventory:
        if id not in self._inventories:
            raise McpConfigError(f"unknown server id: {id}")
        return self._inventories[id]

    async def refresh(self, id: str) -> None:
        self.refresh_calls.append(id)
        if id not in self._inventories:
            raise McpConfigError(f"unknown server id: {id}")


def _inventory(
    id_: str,
    *,
    name: str = "Alpha",
    state: str = "connected",
    tools: list[ToolInfo] | None = None,
    fetched_at: object = None,
    last_error: str | None = None,
) -> ServerToolInventory:
    return ServerToolInventory(
        server_id=id_,
        server_name=name,
        state=state,  # type: ignore[arg-type]
        tools=tools or [],
        fetched_at=fetched_at,  # type: ignore[arg-type]
        last_error=last_error,
    )


def _tool(name: str) -> ToolInfo:
    return ToolInfo(
        name=name, description=f"{name} does things", input_schema={"type": "object"}
    )


async def test_tools_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.mcp_registry = StubRegistry({})
    async with await _client(app) as client:
        response = await client.get("/api/mcp/servers/x/tools")
    assert response.status_code == 401


async def test_tools_member_readable(app_and_factory) -> None:
    """Reading is visibility (issue #47 posture)."""
    app, factory = app_and_factory
    async with factory() as session:
        alpha = await McpConfigStore(session).create(
            name="alpha", config=StdioConfig(command="a")
        )
        await session.commit()
    app.state.mcp_registry = StubRegistry({alpha.id: _inventory(alpha.id)})
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.get(f"/api/mcp/servers/{alpha.id}/tools")
    assert response.status_code == 200


async def test_tools_without_registry_503(app_and_factory) -> None:
    app, factory = app_and_factory
    async with factory() as session:
        alpha = await McpConfigStore(session).create(
            name="alpha", config=StdioConfig(command="a")
        )
        await session.commit()
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get(f"/api/mcp/servers/{alpha.id}/tools")
    assert response.status_code == 503


async def test_tools_unknown_row_404(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.mcp_registry = StubRegistry({})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/servers/nope/tools")
    assert response.status_code == 404


async def test_tools_not_registered_returns_empty_registered_false(
    app_and_factory,
) -> None:
    """Row exists but the fleet has no entry (stopped/disabled)."""
    app, factory = app_and_factory
    async with factory() as session:
        alpha = await McpConfigStore(session).create(
            name="alpha", config=StdioConfig(command="a")
        )
        await session.commit()
    app.state.mcp_registry = StubRegistry({})  # id not in the live fleet
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get(f"/api/mcp/servers/{alpha.id}/tools")
    assert response.status_code == 200
    body = response.json()
    assert body["registered"] is False
    assert body["state"] == "stopped"
    assert body["tools"] == []
    assert body["fetched_at"] is None
    assert body["last_error"] is None


async def test_tools_registered_returns_inventory(app_and_factory) -> None:
    app, factory = app_and_factory
    async with factory() as session:
        alpha = await McpConfigStore(session).create(
            name="alpha", config=StdioConfig(command="a")
        )
        await session.commit()
    app.state.mcp_registry = StubRegistry(
        {
            alpha.id: _inventory(
                alpha.id, tools=[_tool("echo")], fetched_at=datetime.now(UTC)
            )
        }
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get(f"/api/mcp/servers/{alpha.id}/tools")
    assert response.status_code == 200
    body = response.json()
    assert body["registered"] is True
    assert body["state"] == "connected"
    assert body["server_name"] == "alpha"
    assert body["transport"] == "stdio"
    assert body["enabled"] is True
    assert body["fetched_at"] is not None
    assert body["tools"] == [
        {
            "name": "echo",
            "description": "echo does things",
            "input_schema": {"type": "object"},
        }
    ]


async def test_tools_registered_crashed_surfaces_last_error(app_and_factory) -> None:
    app, factory = app_and_factory
    async with factory() as session:
        alpha = await McpConfigStore(session).create(
            name="alpha", config=StdioConfig(command="a")
        )
        await session.commit()
    app.state.mcp_registry = StubRegistry(
        {
            alpha.id: _inventory(
                alpha.id, state="crashed", tools=[_tool("stale")], last_error="boom"
            )
        }
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get(f"/api/mcp/servers/{alpha.id}/tools")
    body = response.json()
    assert body["state"] == "crashed"
    assert body["last_error"] == "boom"
    assert [t["name"] for t in body["tools"]] == ["stale"]  # last-known-good kept


async def test_tools_disabled_row_reports_disabled_state(app_and_factory) -> None:
    app, factory = app_and_factory
    async with factory() as session:
        alpha = await McpConfigStore(session).create(
            name="alpha", config=StdioConfig(command="a"), enabled=False
        )
        await session.commit()
    app.state.mcp_registry = StubRegistry({})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get(f"/api/mcp/servers/{alpha.id}/tools")
    body = response.json()
    assert body["registered"] is False
    assert body["state"] == "disabled"


async def test_tools_never_serializes_secrets(app_and_factory) -> None:
    app, factory = app_and_factory
    async with factory() as session:
        alpha = await McpConfigStore(session).create(
            name="alpha",
            config=StdioConfig(command="secret-binary", env={"TOKEN": "shhh"}),
        )
        await session.commit()
    app.state.mcp_registry = StubRegistry(
        {alpha.id: _inventory(alpha.id, tools=[_tool("echo")])}
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get(f"/api/mcp/servers/{alpha.id}/tools")
    body_text = response.text
    assert "shhh" not in body_text and "secret-binary" not in body_text
    assert set(response.json()) == {
        "server_id",
        "server_name",
        "transport",
        "enabled",
        "state",
        "registered",
        "fetched_at",
        "last_error",
        "tools",
    }


# --- POST /api/mcp/servers/{id}/tools/refresh (issue #49) ---


async def test_refresh_tools_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.mcp_registry = StubRegistry({})
    async with await _client(app) as client:
        response = await client.post("/api/mcp/servers/x/tools/refresh")
    assert response.status_code == 401


async def test_refresh_tools_member_forbidden(app_and_factory) -> None:
    app, factory = app_and_factory
    async with factory() as session:
        alpha = await McpConfigStore(session).create(
            name="alpha", config=StdioConfig(command="a")
        )
        await session.commit()
    app.state.mcp_registry = StubRegistry({alpha.id: _inventory(alpha.id)})
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.post(f"/api/mcp/servers/{alpha.id}/tools/refresh")
    assert response.status_code == 403


async def test_refresh_tools_unknown_row_404(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.mcp_registry = StubRegistry({})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post("/api/mcp/servers/nope/tools/refresh")
    assert response.status_code == 404


async def test_refresh_tools_not_running_409(app_and_factory) -> None:
    """Row exists but the fleet has no entry: refresh raises McpConfigError."""
    app, factory = app_and_factory
    async with factory() as session:
        alpha = await McpConfigStore(session).create(
            name="alpha", config=StdioConfig(command="a")
        )
        await session.commit()
    app.state.mcp_registry = StubRegistry({})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(f"/api/mcp/servers/{alpha.id}/tools/refresh")
    assert response.status_code == 409


async def test_refresh_tools_owner_calls_registry_and_returns_inventory(
    app_and_factory,
) -> None:
    app, factory = app_and_factory
    async with factory() as session:
        alpha = await McpConfigStore(session).create(
            name="alpha", config=StdioConfig(command="a")
        )
        await session.commit()
    registry = StubRegistry(
        {
            alpha.id: _inventory(
                alpha.id, tools=[_tool("echo")], fetched_at=datetime.now(UTC)
            )
        }
    )
    app.state.mcp_registry = registry
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(f"/api/mcp/servers/{alpha.id}/tools/refresh")
    assert response.status_code == 200
    assert registry.refresh_calls == [alpha.id]
    body = response.json()
    assert body["registered"] is True
    assert [t["name"] for t in body["tools"]] == ["echo"]


# --- GET /api/mcp/tools (issue #113) ---


class FleetStubRegistry(StubRegistry):
    """StubRegistry plus the fleet-wide ``inventory()`` the snapshot needs."""

    async def inventory(self) -> list[ServerToolInventory]:
        return list(self._inventories.values())


async def test_fleet_tools_lists_all_servers(app_and_factory) -> None:
    """GET /api/mcp/tools returns one flat row per tool across servers."""
    app, _ = app_and_factory
    app.state.mcp_registry = FleetStubRegistry(
        {
            "s1": _inventory(
                "s1", name="Alpha", state="connected", tools=[_tool("read")]
            ),
            "s2": _inventory(
                "s2", name="Beta", state="crashed", tools=[_tool("write")]
            ),
        }
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/tools")
    assert response.status_code == 200
    tools = response.json()["tools"]
    assert {t["server_id"] for t in tools} == {"s1", "s2"}
    assert tools[0]["state"] in {
        "disabled", "stopped", "starting", "connected", "restarting", "crashed"
    }
    assert {"name", "description", "input_schema"} <= set(tools[0])


async def test_fleet_tools_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.mcp_registry = FleetStubRegistry({})
    async with await _client(app) as client:
        assert (await client.get("/api/mcp/tools")).status_code == 401


async def test_server_probe_uses_manager_settings(app_and_factory, monkeypatch) -> None:
    """Test Connection probes with the live manager's saved timeouts (#58)."""
    import octave.routes.mcp_servers as mod
    from octave.mcp.config import McpSettings
    from octave.mcp.probe import ProbeResult

    seen: dict[str, object] = {}

    async def fake_probe(config, *, settings=None):  # noqa: ANN001, ANN001 - stub
        seen["settings"] = settings
        return ProbeResult(ok=True, tool_count=0, error=None)

    monkeypatch.setattr(mod, "probe_server", fake_probe)
    app, _ = app_and_factory
    app.state.mcp_manager = type(
        "M", (), {"settings": McpSettings(request_timeout_seconds=20.0)}
    )()
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        resp = await client.post(
            "/api/mcp/servers/test",
            json={"transport": "stdio", "command": "fake"},
        )
    assert resp.status_code == 200
    assert seen["settings"].request_timeout_seconds == 20.0
