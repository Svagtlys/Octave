"""Margin-notes API (D5): CRUD + access + cascade."""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, MarginNote, Participant, Session
from octave.db.models.sessions import SessionParticipant
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.sessions import router as sessions_router


async def _make_env(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'margins.db'}")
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
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await client.post(
        "/api/auth/bootstrap",
        json={"username": "alice", "password": "pw", "display_name": "Alice"},
    )
    assert r.status_code == 201
    me = (await client.get("/api/auth/me")).json()
    user_id = me["id"]
    async with factory() as db:
        part = (
            await db.execute(
                select(Participant.id).where(Participant.user_id == user_id)
            )
        ).scalar_one()
        db.add(
            Session(
                id="s1", created_by_user_id=user_id, status="active", title="Trip"
            )
        )
        db.add(SessionParticipant(session_id="s1", participant_id=part))
        await db.commit()
    return factory, client


@pytest_asyncio.fixture
async def env(tmp_path: Path):
    factory, client = await _make_env(tmp_path)
    try:
        yield factory, client
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_margin_roundtrip_note_and_pin(env) -> None:
    _factory, client = env
    r = await client.post(
        "/api/sessions/s1/margins",
        json={"kind": "note", "body": "ask about the dimmer switch"},
    )
    assert r.status_code == 201
    r2 = await client.post(
        "/api/sessions/s1/margins",
        json={"kind": "pin", "body": "stove quote 18% over target", "source_seq": 42},
    )
    assert r2.status_code == 201
    listed = (await client.get("/api/sessions/s1/margins")).json()
    assert len(listed) == 2
    by_kind = {m["kind"]: m for m in listed}
    assert by_kind["pin"]["source_seq"] == 42
    assert by_kind["note"]["source_seq"] is None
    assert "dimmer" in by_kind["note"]["body"]

    gone = await client.delete(f"/api/sessions/s1/margins/{by_kind['pin']['id']}")
    assert gone.status_code == 204
    assert len((await client.get("/api/sessions/s1/margins")).json()) == 1


@pytest.mark.asyncio
async def test_blank_body_rejected(env) -> None:
    _factory, client = env
    r = await client.post(
        "/api/sessions/s1/margins", json={"kind": "note", "body": "   "}
    )
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_outsider_gets_404(env) -> None:
    _factory, client = env
    r = await client.post("/api/sessions/other/margins", json={"body": "x"})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_delete_under_wrong_session_not_found(env) -> None:
    _factory, client = env
    r = await client.post("/api/sessions/s1/margins", json={"body": "mine"})
    note_id = r.json()["id"]
    gone = await client.delete(f"/api/sessions/nope/margins/{note_id}")
    assert gone.status_code == 404
    still = (await client.get("/api/sessions/s1/margins")).json()
    assert len(still) == 1


@pytest.mark.asyncio
async def test_session_delete_cascades(env) -> None:
    factory, client = env
    await client.post("/api/sessions/s1/margins", json={"kind": "note", "body": "d"})
    async with factory() as db:
        await db.execute(Session.__table__.delete().where(Session.id == "s1"))
        await db.commit()
        rows = (await db.execute(select(MarginNote))).scalars().all()
        assert rows == []
