"""Notebook shelving + stickies + session shelf/pin over the real HTTP surface.

App assembled like tests/routes/test_sessions.py (temp SQLite, DummyHasher,
routers under /api). Covers the Notebook UI backend (plan 2026-12-29):
- session create lands on the default "Loose pages" shelf (auto-created)
- explicit notebook_id works for yours, 404s for others'
- pin toggle round-trips through the session list
- notebooks: create / list (recent-3 + counts) / rename / delete-empty-only
- stickies: create / list / move / dismiss, all user-scoped (404, never 403)
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.deps import SESSION_COOKIE
from octave.auth.passwords import DummyHasher
from octave.auth.service import AuthService
from octave.auth.store import AuthStore
from octave.db._bootstrap import create_sqlite_engine
from octave.db.event_store import EventStore
from octave.db.models import Base
from octave.db.types import EventKind
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.notebooks import router as notebooks_router
from octave.routes.sessions import router as sessions_router
from octave.routes.stickies import router as stickies_router


async def _app(tmp_path: Path) -> tuple[FastAPI, async_sessionmaker[AsyncSession]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'nb.db'}")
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
    app.include_router(notebooks_router, prefix="/api")
    app.include_router(stickies_router, prefix="/api")
    return app, factory


@pytest.fixture
async def app_and_factory(tmp_path: Path):
    return await _app(tmp_path)


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _bootstrap(client: AsyncClient, username: str = "alice") -> None:
    response = await client.post(
        "/api/auth/bootstrap",
        json={"username": username, "password": "pw", "display_name": username.title()},
    )
    assert response.status_code == 201


async def _login(client: AsyncClient, username: str = "alice") -> None:
    response = await client.post(
        "/api/auth/login", json={"username": username, "password": "pw"}
    )
    assert response.status_code == 200


# ---------------------------------------------------------------- sessions


async def test_session_create_gets_default_shelf(app_and_factory) -> None:
    app, _factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        listing = await client.get("/api/notebooks")
        assert listing.json() == []

        created = await client.post("/api/sessions", json={"title": "First page"})
        assert created.status_code == 201
        body = created.json()
        assert body["notebook_id"]
        assert body["pinned"] is False

        shelves = (await client.get("/api/notebooks")).json()
        assert [n["name"] for n in shelves] == ["Loose pages"]
        assert shelves[0]["page_count"] == 1
        assert shelves[0]["recent_pages"][0]["id"] == body["id"]

        # Second session reuses the same default shelf (no duplicate notebooks).
        again = await client.post("/api/sessions", json={})
        assert again.json()["notebook_id"] == body["notebook_id"]
        shelves = (await client.get("/api/notebooks")).json()
        assert len(shelves) == 1


async def test_session_create_explicit_and_foreign_notebook(app_and_factory) -> None:
    app, _factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        nb = await client.post("/api/notebooks", json={"name": "Kitchen renovation"})
        assert nb.status_code == 201
        nb_id = nb.json()["id"]

        created = await client.post(
            "/api/sessions", json={"title": "Lights", "notebook_id": nb_id}
        )
        assert created.status_code == 201
        assert created.json()["notebook_id"] == nb_id

        # A second user must not be able to shelve into alice's notebook.
        # (bootstrap is closed; register via direct store insert.)
        _app2, factory = app_and_factory
        async with factory() as session:
            svc = AuthService(
                store=AuthStore(session),
                hasher=DummyHasher(),
                settings=AuthSettings(cookie_secure=False),
            )
            user = await svc.provision_user(
                username="bob", display_name="Bob", password_hash="x"
            )
            await session.commit()
            bob_id = user.id
        async with await _client(app) as client2:
            async with factory() as session:
                svc = AuthService(
                    store=AuthStore(session),
                    hasher=DummyHasher(),
                    settings=AuthSettings(cookie_secure=False),
                )
                token = await svc.issue_session(bob_id, now=datetime.now(UTC))
                await session.commit()
            client2.cookies.set(SESSION_COOKIE, token)
            rejected = await client2.post(
                "/api/sessions", json={"title": "nope", "notebook_id": nb_id}
            )
            assert rejected.status_code == 404


async def test_session_pin_roundtrip(app_and_factory) -> None:
    app, _factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = (
            await client.post("/api/sessions", json={"title": "pinned page"})
        ).json()["id"]

        pinned = await client.patch(f"/api/sessions/{sid}/pin", json={"pinned": True})
        assert pinned.status_code == 200
        listed = (await client.get("/api/sessions")).json()["items"]
        assert next(s for s in listed if s["id"] == sid)["pinned"] is True

        await client.patch(f"/api/sessions/{sid}/pin", json={"pinned": False})
        listed = (await client.get("/api/sessions")).json()["items"]
        assert next(s for s in listed if s["id"] == sid)["pinned"] is False


async def test_session_recent_pages_ordering(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        ids = [
            (await client.post("/api/sessions", json={"title": f"p{i}"})).json()["id"]
            for i in range(5)
        ]
        # Touch session 0 with an event far in the future so it sorts first.
        async with factory() as session:
            await EventStore(session).append(
                session_id=ids[0],
                kind=EventKind.USER_MESSAGE,
                payload={"content": "later"},
                author_participant_id=None,
            )
            await session.commit()
        shelves = (await client.get("/api/notebooks")).json()
        recent = [p["id"] for p in shelves[0]["recent_pages"]]
        assert recent[0] == ids[0]
        assert len(recent) == 3  # capped at 3


# ---------------------------------------------------------------- notebooks


async def test_notebook_crud(app_and_factory) -> None:
    app, _factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        nb = await client.post("/api/notebooks", json={"name": "Taxes ’26"})
        assert nb.status_code == 201
        nb_id = nb.json()["id"]

        blank = await client.post("/api/notebooks", json={"name": "   "})
        assert blank.status_code == 422

        renamed = await client.patch(
            f"/api/notebooks/{nb_id}", json={"name": "Taxes ’27"}
        )
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Taxes ’27"

        detail = await client.get(f"/api/notebooks/{nb_id}")
        assert detail.status_code == 200
        assert detail.json()["pages"] == []

        assert (await client.delete(f"/api/notebooks/{nb_id}")).status_code == 204
        assert (await client.get(f"/api/notebooks/{nb_id}")).status_code == 404


async def test_notebook_delete_refuses_nonempty(app_and_factory) -> None:
    app, _factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        nb_id = (
            await client.post("/api/notebooks", json={"name": "House"})
        ).json()["id"]
        await client.post(
            "/api/sessions", json={"title": "page", "notebook_id": nb_id}
        )
        assert (await client.delete(f"/api/notebooks/{nb_id}")).status_code == 409


# ---------------------------------------------------------------- stickies


async def test_sticky_lifecycle(app_and_factory) -> None:
    app, _factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        created = await client.post(
            "/api/stickies", json={"body": "ask electrician", "source": "You"}
        )
        assert created.status_code == 201
        sticky = created.json()
        assert sticky["body"] == "ask electrician"
        assert sticky["pos_x"] is None

        moved = await client.patch(
            f"/api/stickies/{sticky['id']}", json={"pos_x": 40, "pos_y": -12}
        )
        assert moved.status_code == 200
        assert moved.json()["pos_x"] == 40

        blank = await client.post("/api/stickies", json={"body": "   "})
        assert blank.status_code == 422

        gone = await client.delete(f"/api/stickies/{sticky['id']}")
        assert gone.status_code == 204
        assert (await client.get("/api/stickies")).json() == []
        move_gone = await client.patch(
            f"/api/stickies/{sticky['id']}", json={"pos_x": 1, "pos_y": 1}
        )
        assert move_gone.status_code == 404


async def test_dismiss_survives_busy_retry(app_and_factory, monkeypatch) -> None:
    """Regression (live 500): a SQLITE_BUSY rollback inside commit_writes
    expires every ORM object in the session; the retry must not touch the
    expired ``user`` (lazy load -> MissingGreenlet). Plain values only."""
    from sqlalchemy.exc import OperationalError

    from octave.db.sticky_store import StickyStore

    real_dismiss = StickyStore.dismiss
    attempts = {"n": 0}

    async def flaky(self, sticky_id, user_id):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise OperationalError(
                "DELETE FROM stickies",
                {},
                RuntimeError("database is locked"),
            )
        return await real_dismiss(self, sticky_id, user_id)

    monkeypatch.setattr(StickyStore, "dismiss", flaky)

    app, _factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = (
            await client.post("/api/stickies", json={"body": "busy probe"})
        ).json()["id"]
        gone = await client.delete(f"/api/stickies/{sid}")
        assert gone.status_code == 204  # pre-fix: 500 MissingGreenlet
        assert attempts["n"] == 2
        assert (await client.get("/api/stickies")).json() == []


async def test_stickies_are_user_scoped(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = (
            await client.post("/api/stickies", json={"body": "alice's"})
        ).json()["id"]

    async with factory() as session:
        svc = AuthService(
            store=AuthStore(session),
            hasher=DummyHasher(),
            settings=AuthSettings(cookie_secure=False),
        )
        user = await svc.provision_user(
            username="bob", display_name="Bob", password_hash="x"
        )
        await session.commit()
        token = await svc.issue_session(user.id, now=datetime.now(UTC))
        await session.commit()

    async with await _client(app) as client2:
        client2.cookies.set(SESSION_COOKIE, token)
        assert (await client2.get("/api/stickies")).json() == []
        gone = await client2.delete(f"/api/stickies/{sid}")
        assert gone.status_code == 404
        move = await client2.patch(
            f"/api/stickies/{sid}", json={"pos_x": 0, "pos_y": 0}
        )
        assert move.status_code == 404


# ------------------------------------------------- page rename / re-shelve


async def test_page_rename_persists_and_lists(app_and_factory) -> None:
    app, _factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = (await client.post("/api/sessions", json={"title": "draft"})).json()["id"]

        renamed = await client.patch(
            f"/api/sessions/{sid}", json={"title": "Final title"}
        )
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "Final title"

        listed = (await client.get("/api/sessions")).json()["items"]
        assert next(s2 for s2 in listed if s2["id"] == sid)["title"] == "Final title"


async def test_page_move_between_notebooks(app_and_factory) -> None:
    app, _factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = (await client.post("/api/sessions", json={"title": "page"})).json()["id"]
        home = (await client.get("/api/notebooks")).json()[0]  # default "Loose pages"
        nb = await client.post("/api/notebooks", json={"name": "Gardening"})
        target = nb.json()["id"]

        moved = await client.patch(f"/api/sessions/{sid}", json={"notebook_id": target})
        assert moved.status_code == 200
        assert moved.json()["notebook_id"] == target

        after = (await client.get("/api/notebooks")).json()
        moved_home = next(n for n in after if n["id"] == home["id"])
        assert all(p["id"] != sid for p in moved_home["recent_pages"])
        detail = (await client.get(f"/api/notebooks/{target}")).json()
        assert [p["id"] for p in detail["pages"]] == [sid]


async def test_page_move_foreign_notebook_is_404(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = (await client.post("/api/sessions", json={}))
        sid = sid.json()["id"]
        # create bob, try to move alice's page into bob's notebook
        async with factory() as session:
            svc = AuthService(
                store=AuthStore(session),
                hasher=DummyHasher(),
                settings=AuthSettings(cookie_secure=False),
            )
            bob = await svc.provision_user(
                username="bob", display_name="Bob", password_hash="x"
            )
            await session.commit()
            bob_id = bob.id
        async with await _client(app) as c2:
            async with factory() as session:
                svc = AuthService(
                    store=AuthStore(session),
                    hasher=DummyHasher(),
                    settings=AuthSettings(cookie_secure=False),
                )
                token = await svc.issue_session(bob_id, now=datetime.now(UTC))
                await session.commit()
            c2.cookies.set(SESSION_COOKIE, token)
            nb2 = await c2.post("/api/notebooks", json={"name": "Bob private"})
            bob_nb = nb2.json()["id"]
            # alice (own page) cannot move into bob's notebook → 404
            rejected = await client.patch(
                f"/api/sessions/{sid}", json={"notebook_id": bob_nb}
            )
            assert rejected.status_code == 404
            # bob cannot touch alice's page at all → 403
            not_mine = await c2.patch(f"/api/sessions/{sid}", json={"title": "mine"})
            assert not_mine.status_code == 403


async def test_page_update_empty_body_is_422(app_and_factory) -> None:
    app, _factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap(client)
        sid = (await client.post("/api/sessions", json={}))  .json()["id"]
        assert (await client.patch(f"/api/sessions/{sid}", json={})).status_code == 422
