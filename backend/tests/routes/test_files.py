"""Session-file ledger: upload/list/raw/delete, authz, chat capture."""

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
from octave.db.models import Base, Participant, Session
from octave.db.models.sessions import SessionParticipant
from octave.db.session_store import SessionStore
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.files import router as files_router
from octave.routes.sessions import router as sessions_router
from octave.websocket.connection import _mirror_chat_images

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6300010000050001" "0d0a2db40000000049454e44ae426082"
)


async def _make_env(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'files.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    app.state.files_root = tmp_path / "blobs"
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(sessions_router, prefix="/api")
    app.include_router(files_router, prefix="/api")
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await client.post(
        "/api/auth/bootstrap",
        json={"username": "alice", "password": "pw", "display_name": "Alice"},
    )
    assert r.status_code == 201
    me = (await client.get("/api/auth/me")).json()
    async with factory() as db:
        part = (
            await db.execute(
                select(Participant.id).where(Participant.user_id == me["id"])
            )
        ).scalar_one()
        db.add(
            Session(id="s1", created_by_user_id=me["id"], status="active", title="P")
        )
        db.add(SessionParticipant(session_id="s1", participant_id=part))
        await db.commit()
    return app, factory, client


@pytest_asyncio.fixture
async def env(tmp_path: Path):
    app, factory, client = await _make_env(tmp_path)
    try:
        yield app, factory, client
    finally:
        await client.aclose()


async def test_upload_list_raw_delete(env, tmp_path: Path) -> None:
    _app, _factory, client = env
    r = await client.post(
        "/api/sessions/s1/files",
        files={"file": ("diagram.png", PNG, "image/png")},
    )
    assert r.status_code == 201, r.text
    meta = r.json()
    assert meta["filename"] == "diagram.png"
    assert meta["source"] == "upload"
    assert meta["size_bytes"] == len(PNG)

    listed = (await client.get("/api/sessions/s1/files")).json()
    assert [f["id"] for f in listed] == [meta["id"]]

    raw = await client.get(f"/api/files/{meta['id']}")
    assert raw.status_code == 200
    assert raw.content == PNG
    assert raw.headers["content-type"] == "image/png"
    assert "inline" in raw.headers["content-disposition"]

    assert (await client.delete(f"/api/files/{meta['id']}")).status_code == 204
    assert (await client.get(f"/api/files/{meta['id']}")).status_code == 404
    # blob gone from disk
    blobs = list((tmp_path / "blobs").rglob("*"))
    assert not [b for b in blobs if b.is_file()]


async def test_rejects_junk(env) -> None:
    _app, _factory, client = env
    r = await client.post(
        "/api/sessions/s1/files",
        files={"file": ("evil.exe", b"MZ", "application/octet-stream")},
    )
    assert r.status_code == 415
    r = await client.post(
        "/api/sessions/s1/files",
        files={"file": ("empty.png", b"", "image/png")},
    )
    assert r.status_code == 422
    r = await client.post(
        "/api/sessions/s1/files",
        files={"file": ("big.png", b"\x00" * (12 * 1024 * 1024 + 1), "image/png")},
    )
    assert r.status_code == 413


async def test_foreign_session_404(env, tmp_path: Path) -> None:
    app, factory, client = env
    # second user, not joined to s1
    r = await client.post(
        "/api/auth/users",
        json={"username": "bob", "password": "pw", "display_name": "Bob"},
    )
    assert r.status_code == 201
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bob:
        await bob.post("/api/auth/login", json={"username": "bob", "password": "pw"})
        assert (
            await bob.post(
                "/api/sessions/s1/files",
                files={"file": ("x.png", PNG, "image/png")},
            )
        ).status_code == 403
        assert (await bob.get("/api/sessions/s1/files")).status_code == 403
        up = await client.post(
            "/api/sessions/s1/files",
            files={"file": ("x.png", PNG, "image/png")},
        )
        fid = up.json()["id"]
        assert (await bob.get(f"/api/files/{fid}")).status_code == 403


async def test_chat_capture_mirrors_images(env, tmp_path: Path) -> None:
    app, factory, client = env
    import base64

    await _mirror_chat_images(
        app.state,
        "s1",
        (await client.get("/api/auth/me")).json()["id"],
        [
            {
                "type": "image",
                "data": base64.b64encode(PNG).decode(),
                "mimeType": "image/png",
            },
        ],
    )
    listed = (await client.get("/api/sessions/s1/files")).json()
    assert len(listed) == 1
    assert listed[0]["source"] == "chat"
    raw = await client.get(f"/api/files/{listed[0]['id']}")
    assert raw.content == PNG


async def test_chat_capture_never_raises(env) -> None:
    app, _factory, client = env
    uid = (await client.get("/api/auth/me")).json()["id"]
    # garbage base64 + unknown session: swallowed, prompt path unaffected
    await _mirror_chat_images(
        app.state, "nope", uid, [{"mimeType": "image/png", "data": "!!!"}]
    )


@pytest.mark.asyncio
async def test_participant_may_read(env) -> None:
    app, factory, client = env
    up = await client.post(
        "/api/sessions/s1/files",
        files={"file": ("x.png", PNG, "image/png")},
    )
    fid = up.json()["id"]
    r = await client.post(
        "/api/auth/users",
        json={"username": "carol", "password": "pw", "display_name": "Carol"},
    )
    carol_id = r.json()["id"]
    async with factory() as db:
        store = SessionStore(db)
        part = (
            await db.execute(
                select(Participant.id).where(Participant.user_id == carol_id)
            )
        ).scalar_one()
        db.add(SessionParticipant(session_id="s1", participant_id=part))
        await db.commit()
    from httpx import ASGITransport as _T

    async with AsyncClient(transport=_T(app=app), base_url="http://test") as carol:
        await carol.post("/api/auth/login", json={"username": "carol", "password": "pw"})
        raw = await carol.get(f"/api/files/{fid}")
        assert raw.status_code == 200  # joined participant may view
