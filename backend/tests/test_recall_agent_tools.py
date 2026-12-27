"""LLM-facing agent tools on the octave-recall channel (owner-gated).

create_agent / list_agents / list_model_tags extend the built-in recall
server (and, via POST /api/devices/recall, the device bridge) with agent
definition creation. These pin the tool contract: registration shape,
owner gate, tag validation, persistence."""

from pathlib import Path

import pytest_asyncio
from sqlalchemy import select

from octave.db.models import Agent, ModelTagDef, User
from octave.recall import server


@pytest_asyncio.fixture
async def recall_env(tmp_path: Path, monkeypatch):
    """A temp sqlite the recall server resolves via OCTAVE_DB_URL, seeded
    with an owner, a member, and one model tag."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from octave.db._bootstrap import create_sqlite_engine
    from octave.db.models import Base

    db = tmp_path / "recall-agents.db"
    engine = create_sqlite_engine(f"sqlite:///{db}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            User(id="owner-1", username="owner", display_name="Owner", role="owner")
        )
        session.add(
            User(id="member-1", username="member", display_name="Member", role="member")
        )
        session.add(ModelTagDef(name="thinking", description="deep reasoning"))
        await session.commit()

    monkeypatch.setenv("OCTAVE_DB_URL", f"sqlite+aiosqlite:///{db}")
    monkeypatch.delenv("OCTAVE_RECALL_USER_ID", raising=False)
    server._CTX.clear()
    try:
        yield factory
    finally:
        server._CTX.clear()
        await engine.dispose()


async def _call(tool: str, args: dict, owner: str = "owner-1") -> str:
    with server.request_owner(owner):
        content, _structured = await server.mcp.call_tool(tool, args)
    return content[0].text


async def test_agent_tools_registered() -> None:
    tools = await server.mcp.list_tools()
    by_name = {t.name: t for t in tools}
    create = by_name["create_agent"].inputSchema
    assert set(create["properties"]) == {"name", "model_tags", "prompt"}
    assert create["required"] == ["name", "model_tags"]
    assert "list_agents" in by_name and "list_model_tags" in by_name


async def test_create_agent_requires_owner(recall_env) -> None:
    out = await _call(
        "create_agent", {"name": "Butler", "model_tags": ["thinking"]}, owner="member-1"
    )
    assert "owner-only" in out
    async with recall_env() as session:
        got = await session.execute(select(Agent).where(Agent.name == "Butler"))
        assert got.scalar_one_or_none() is None


async def test_create_agent_validates_tags(recall_env) -> None:
    out = await _call("create_agent", {"name": "Butler", "model_tags": ["bogus"]})
    assert "unknown model tag" in out and "bogus" in out
    async with recall_env() as session:
        got = await session.execute(select(Agent).where(Agent.name == "Butler"))
        assert got.scalar_one_or_none() is None


async def test_create_agent_happy_path(recall_env) -> None:
    out = await _call(
        "create_agent",
        {"name": "Butler", "model_tags": ["thinking"], "prompt": "Dry British wit."},
    )
    assert "created agent 'Butler'" in out
    async with recall_env() as session:
        row = (
            await session.execute(select(Agent).where(Agent.name == "Butler"))
        ).scalar_one()
        assert row.model_binding == {"kind": "tag", "tags": ["thinking"]}
        assert row.assignments["prompt"] == "Dry British wit."


async def test_list_agents_shows_default_and_new(recall_env) -> None:
    out = await _call("list_agents", {})
    assert "octave-default" in out
    await _call(
        "create_agent", {"name": "Butler", "model_tags": ["thinking"]}
    )
    out = await _call("list_agents", {})
    assert "Butler" in out


async def test_list_model_tags(recall_env) -> None:
    out = await _call("list_model_tags", {})
    assert "thinking" in out and "deep reasoning" in out


# -- device path: POST /api/devices/recall dispatch ---------------------------


@pytest_asyncio.fixture
async def device_app(tmp_path: Path, monkeypatch):
    """App wiring mirroring test_devices, sharing the recall temp DB."""
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from octave.auth.config import AuthSettings
    from octave.auth.passwords import DummyHasher
    from octave.db._bootstrap import create_sqlite_engine
    from octave.db.device_store import DeviceStore  # noqa: F401
    from octave.db.models import Base
    from octave.middleware import add_error_handlers
    from octave.routes.auth import router as auth_router
    from octave.routes.devices import router as devices_router

    db = tmp_path / "device-recall.db"
    engine = create_sqlite_engine(f"sqlite:///{db}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        from octave.db.models import ModelTagDef

        session.add(ModelTagDef(name="thinking", description="deep reasoning"))
        await session.commit()
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(devices_router, prefix="/api")
    monkeypatch.setenv("OCTAVE_DB_URL", f"sqlite+aiosqlite:///{db}")
    monkeypatch.delenv("OCTAVE_RECALL_USER_ID", raising=False)
    server._CTX.clear()
    try:
        yield app, factory
    finally:
        server._CTX.clear()
        await engine.dispose()


async def test_device_recall_create_agent(device_app) -> None:
    from httpx import ASGITransport, AsyncClient

    from octave.db.device_store import DeviceStore

    app, factory = device_app
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://t")
    r = await client.post(
        "/api/auth/bootstrap",
        json={"username": "owner", "password": "pw12345678", "display_name": "Owner"},
    )
    assert r.status_code == 201, r.text
    owner_id = r.json()["id"]

    async with factory() as session:
        store = DeviceStore(session)
        pair = await store.create_pair_code(created_by=owner_id)
        runner, token = await store.redeem_pair_code(pair.code, device_name="Desk")
        assert await store.assign_user(runner.id, owner_id)
        await session.commit()

    r = await client.post(
        "/api/devices/recall",
        json={
            "tool": "create_agent",
            "args": {"name": "Desk Butler", "model_tags": ["thinking"]},
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200, r.text
    assert "created agent 'Desk Butler'" in r.json()["result"]

    r = await client.post(
        "/api/devices/recall",
        json={"tool": "list_agents", "args": {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert "Desk Butler" in r.json()["result"]
