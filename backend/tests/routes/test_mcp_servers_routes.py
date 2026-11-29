"""POST /api/mcp/servers/sync (issue #172).

Harness from tests/routes/test_inference_settings_routes.py: plain sqlite,
DummyHasher, bootstrap owner. The synchronizer is a recording stub on
app.state — sync semantics are covered by tests/mcp/test_sync.py; this file
pins the HTTP contract (auth, 503, shape, rows passed through).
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
from octave.mcp.config import StdioConfig
from octave.mcp.config_store import McpConfigStore
from octave.mcp.sync import SyncReport
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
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
