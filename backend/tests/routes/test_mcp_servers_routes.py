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
from octave.mcp.manager import ServerStatus
from octave.mcp.sync import SyncReport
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
