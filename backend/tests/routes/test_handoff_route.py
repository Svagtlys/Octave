"""POST /api/sessions/{id}/handoff — auth rules + error mapping (ADR 0006 M1)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import (
    Base,
    Participant,
    Session,
    SessionParticipant,
    User,
)
from octave.db.models.base import utcnow
from octave.middleware import add_error_handlers
from octave.pi_bridge.handoff import HandoffError
from octave.routes.auth import router as auth_router
from octave.routes.sessions import router as sessions_router


async def _app(tmp_path: Path) -> tuple[FastAPI, async_sessionmaker[AsyncSession]]:
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'handoff.db'}")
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
    return app, factory


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _login_alice(client: AsyncClient) -> str:
    r = await client.post(
        "/api/auth/bootstrap",
        json={"username": "alice", "password": "pw", "display_name": "Alice"},
    )
    assert r.status_code == 201
    me = await client.get("/api/auth/me")
    return me.json()["id"]


async def _participant_id(factory, user_id: str) -> str:
    from sqlalchemy import select

    async with factory() as db:
        return (
            await db.execute(
                select(Participant.id).where(Participant.user_id == user_id)
            )
        ).scalar_one()


async def _mk_session(
    factory, user_id: str, participant_id: str, sid: str = "s1"
) -> None:
    async with factory() as db:
        db.add(
            Session(
                id=sid,
                created_by_user_id=user_id,
                status="active",
                title="Trip",
                runtime_host="laptop",
                created_at=utcnow(),
            )
        )
        db.add(SessionParticipant(session_id=sid, participant_id=participant_id))
        await db.commit()


@pytest.mark.asyncio
async def test_handoff_requires_login(tmp_path) -> None:
    app, _factory = await _app(tmp_path)
    async with _client(app) as c:
        r = await c.post("/api/sessions/s1/handoff", json={"to_runtime_host": "deck"})
    assert r.status_code in (401, 403)


@pytest.mark.asyncio
async def test_handoff_503_without_runtime(tmp_path) -> None:
    app, factory = await _app(tmp_path)
    async with _client(app) as c:
        alice = await _login_alice(c)
        r = await c.post("/api/sessions/missing/handoff", json={"to_runtime_host": "x"})
        assert r.status_code == 404
        await _mk_session(factory, alice, await _participant_id(factory, alice))
        r = await c.post("/api/sessions/s1/handoff", json={"to_runtime_host": "x"})
        assert r.status_code == 503


@pytest.mark.asyncio
async def test_handoff_shared_user_forbidden(tmp_path) -> None:
    app, factory = await _app(tmp_path)
    async with _client(app) as c:
        alice = await _login_alice(c)
        await _mk_session(factory, alice, await _participant_id(factory, alice))
        # bob: user + participant grafted onto the session (share)
        async with factory() as db:
            db.add(
                User(
                    id="u_bob", username="bob", display_name="Bob",
                    role="member", password_hash=DummyHasher().hash("pw"),
                )
            )
            db.add(Participant(id="p_bob", user_id="u_bob", label="Bob"))
            await db.commit()
        async with factory() as db:
            db.add(SessionParticipant(session_id="s1", participant_id="p_bob"))
            await db.commit()
        r = await c.post("/api/auth/logout")
        r = await c.post(
            "/api/auth/login", json={"username": "bob", "password": "pw"}
        )
        assert r.status_code == 200
        r = await c.post("/api/sessions/s1/handoff", json={"to_runtime_host": "deck"})
        assert r.status_code == 403
        assert "owner" in r.json()["detail"]


@pytest.mark.asyncio
async def test_handoff_success_and_error_mapping(tmp_path) -> None:
    app, factory = await _app(tmp_path)
    seen: list[tuple] = []

    class _Runtime:
        def __init__(self, fail: bool = False) -> None:
            self.fail = fail

        async def handoff(self, session_id: str, to_host: str) -> dict:
            seen.append((session_id, to_host))
            if self.fail:
                raise HandoffError("import_failed", "target refused", 502)
            return {
                "session_id": session_id,
                "moved_to": to_host,
                "forked_session_id": None,
                "note": "moved",
            }

    async with _client(app) as c:
        alice = await _login_alice(c)
        await _mk_session(factory, alice, await _participant_id(factory, alice))
        app.state.pi_runtime = _Runtime()
        r = await c.post("/api/sessions/s1/handoff", json={"to_runtime_host": "deck"})
        assert r.status_code == 200
        assert r.json()["moved_to"] == "deck"
        assert seen == [("s1", "deck")]

        app.state.pi_runtime = _Runtime(fail=True)
        r = await c.post("/api/sessions/s1/handoff", json={"to_runtime_host": "deck"})
        assert r.status_code == 502
