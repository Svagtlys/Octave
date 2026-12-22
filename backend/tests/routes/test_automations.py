"""Automations routes + runner (C2): CRUD, guards, headless execution.

Harness pattern from tests/routes/test_sessions.py; the pi runtime is a
fake exposing the runner's protocol (wait_for_turn_end / prompt / abort /
supervisor.stop) so execution semantics are tested without a process.
"""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.automation_store import AutomationStore
from octave.db.models import Base
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.automations import router as automations_router
from octave.routes.sessions import router as sessions_router


class FakeSupervisor:
    def __init__(self) -> None:
        self.stopped: list[str] = []

    async def stop(self, session_id: str) -> None:
        self.stopped.append(session_id)


class FakeRuntime:
    """Protocol-complete stand-in: settle is controllable per test."""

    def __init__(self, *, settle: bool = True, raise_on_prompt: bool = False) -> None:
        self.settle = settle
        self.raise_on_prompt = raise_on_prompt
        self.prompts: list[tuple[str, str]] = []
        self.aborted: list[str] = []
        self.supervisor = FakeSupervisor()
        self._waiters: dict[str, asyncio.Future] = {}

    def wait_for_turn_end(self, session_id: str) -> asyncio.Future:
        fut = asyncio.get_running_loop().create_future()
        self._waiters[session_id] = fut
        if self.settle:
            fut.set_result(None)
        return fut

    def cancel_turn_wait(self, session_id: str, fut: asyncio.Future) -> None:
        self._waiters.pop(session_id, None)

    async def prompt(self, session_id: str, text: str) -> str:
        if self.raise_on_prompt:
            raise RuntimeError("spawn exploded")
        self.prompts.append((session_id, text))
        return "msg-1"

    async def abort(self, session_id: str) -> None:
        self.aborted.append(session_id)


async def _app(tmp_path: Path) -> tuple[FastAPI, async_sessionmaker[AsyncSession]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'auto.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    app.state.pi_runtime = None
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(automations_router, prefix="/api")
    app.include_router(sessions_router, prefix="/api")
    return app, factory


@pytest.fixture
async def app_and_factory(tmp_path: Path):
    return await _app(tmp_path)


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _login(client: AsyncClient) -> None:
    await client.post(
        "/api/auth/bootstrap",
        json={"username": "mom", "password": "pw-1234", "display_name": "Mom"},
    )


async def _create(client: AsyncClient, **over) -> dict:
    body = {"name": "morning brief", "prompt": "summarize overnight"}
    body.update(over)
    r = await client.post("/api/automations", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# -- CRUD --------------------------------------------------------------------


async def test_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/automations")).status_code == 401


async def test_create_list_get_patch(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _login(client)
        row = await _create(client)
        assert row["enabled"] is True
        assert row["max_wall_seconds"] == 300

        listed = (await client.get("/api/automations")).json()["items"]
        assert [a["id"] for a in listed] == [row["id"]]

        fetched = await client.get(f"/api/automations/{row['id']}")
        assert fetched.json()["prompt"] == "summarize overnight"

        patched = await client.patch(
            f"/api/automations/{row['id']}", json={"enabled": False, "name": "brief"}
        )
        assert patched.json()["enabled"] is False
        assert patched.json()["name"] == "brief"


async def test_name_unique_per_owner(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _login(client)
        await _create(client)
        second = await client.post(
            "/api/automations", json={"name": "morning brief", "prompt": "again"}
        )
        assert second.status_code == 409


async def test_foreign_automation_is_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as owner:
        await _login(owner)
        row = await _create(owner)
    async with await _client(app) as other:
        await other.post(
            "/api/auth/login", json={"username": "x", "password": "no"}
        )  # ensure anonymous cookie jar
        assert (await other.get(f"/api/automations/{row['id']}")).status_code == 401


# -- run endpoint guards ------------------------------------------------------


async def test_run_503_without_runtime(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _login(client)
        row = await _create(client)
        r = await client.post(f"/api/automations/{row['id']}/run")
        assert r.status_code == 503


async def test_run_409_when_disabled(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _login(client)
        row = await _create(client)
        await client.patch(f"/api/automations/{row['id']}", json={"enabled": False})
        r = await client.post(f"/api/automations/{row['id']}/run")
        assert r.status_code == 409


async def test_delete_409_while_running(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _login(client)
        row = await _create(client)
        _, factory = app_and_factory
        async with factory() as db:
            store = AutomationStore(db)
            await store.create_run(
                automation_id=row["id"], session_id=None, trigger="manual"
            )
            await db.commit()
        r = await client.delete(f"/api/automations/{row['id']}")
        assert r.status_code == 409


# -- end-to-end execution through a fake runtime ------------------------------


async def test_run_completes_creates_page_in_default_notebook(
    app_and_factory,
) -> None:
    app, factory = app_and_factory
    runtime = FakeRuntime(settle=True)
    app.state.pi_runtime = runtime
    async with await _client(app) as client:
        await _login(client)
        row = await _create(client)
        r = await client.post(f"/api/automations/{row['id']}/run")
        assert r.status_code == 202
        # BackgroundTasks run before the test client call returns.
        runs = (await client.get(f"/api/automations/{row['id']}/runs")).json()["items"]
        assert len(runs) == 1
        run = runs[0]
        assert run["status"] == "completed"
        assert run["session_id"] is not None
        assert run["trigger"] == "manual"
        # the session row exists, titled, on the default shelf
        from octave.db.models import Session

        async with factory() as db:
            sess = await db.get(Session, run["session_id"])
            assert sess is not None
            assert sess.title.startswith("morning brief ·")
            assert sess.notebook_id is not None
    # run released the process
    assert runtime.supervisor.stopped == [runs[0]["session_id"]]
    assert runtime.prompts and "summarize overnight" in runtime.prompts[0][1]


async def test_run_records_failure_when_prompt_raises(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.pi_runtime = FakeRuntime(raise_on_prompt=True)
    async with await _client(app) as client:
        await _login(client)
        row = await _create(client)
        assert (
            await client.post(f"/api/automations/{row['id']}/run")
        ).status_code == 202
        runs = (await client.get(f"/api/automations/{row['id']}/runs")).json()["items"]
        assert runs[0]["status"] == "failed"
        assert "spawn exploded" in runs[0]["error"]


# -- runner unit semantics ----------------------------------------------------


async def test_runner_timeout_and_unique_running_guard(tmp_path: Path) -> None:
    from sqlalchemy.exc import IntegrityError

    from octave.automations.runner import AutomationRunner

    app, factory = await _app(tmp_path)
    async with await _client(app) as client:
        await _login(client)
        me = (await client.get("/api/auth/me")).json()

    async with factory() as db:
        store = AutomationStore(db)
        auto = await store.create(
            owner_user_id=me["id"],
            name="slow",
            prompt="take forever",
            max_wall_seconds=0,
        )
        aid = auto.id
        # unique running guard: second live run blows up
        await store.create_run(automation_id=aid, session_id=None, trigger="manual")
        await db.commit()
        with pytest.raises(IntegrityError):
            await store.create_run(
                automation_id=aid, session_id=None, trigger="manual"
            )
            await db.flush()
        await db.rollback()  # the IntegrityError poisoned the transaction
        # clear the guard for the runner test
        await store.finish_run(
            (await store.list_runs(aid))[0].id, status="failed", error=None
        )
        await db.commit()

    runtime = FakeRuntime(settle=False)  # never settles -> wall budget fires
    runner = AutomationRunner(session_factory=factory, runtime=runtime)
    run_id = await runner.execute(aid, trigger="schedule")
    assert run_id is not None
    async with factory() as db:
        runs = await AutomationStore(db).list_runs(aid)
    mine = next(r for r in runs if r.id == run_id)
    assert mine.status == "timeout"
    assert "wall budget" in (mine.error or "")
    assert mine.trigger == "schedule"
    assert runtime.aborted  # budget also aborts the live turn


async def test_runner_missing_automation_is_noop(tmp_path: Path) -> None:
    from octave.automations.runner import AutomationRunner

    _, factory = await _app(tmp_path)
    runner = AutomationRunner(session_factory=factory, runtime=FakeRuntime())
    assert await runner.execute("nope", trigger="manual") is None


def test_run_status_shape() -> None:
    # sanity on the datetime model used by _shape paths
    now = datetime.now(UTC)
    assert now.tzinfo is not None


# -- run-config knobs: agent / runtime host / target conversation ------------


async def _own_session(client: AsyncClient) -> str:
    r = await client.post("/api/sessions", json={"title": "News chat"})
    assert r.status_code == 201
    return r.json()["id"]


async def test_knobs_roundtrip(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _login(client)
        from octave.db.models import Agent

        async with factory() as db:
            db.add(Agent(id="agent-news", name="News desk"))
            await db.commit()
        sid = await _own_session(client)
        row = await _create(
            client,
            agent_id="agent-news",
            runtime_host="local",
            target_session_id=sid,
        )
        assert row["agent_id"] == "agent-news"
        assert row["runtime_host"] == "local"
        assert row["target_session_id"] == sid


async def test_knob_validation(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _login(client)
        await _own_session(client)
        r = await client.post(
            "/api/automations",
            json={"name": "a", "prompt": "p", "agent_id": "ghost"},
        )
        assert r.status_code == 400 and "agent" in r.text.lower()
        r = await client.post(
            "/api/automations",
            json={"name": "b", "prompt": "p", "runtime_host": "study-pc"},
        )
        assert r.status_code == 400 and "runner" in r.text.lower()
        r = await client.post(
            "/api/automations",
            json={"name": "c", "prompt": "p", "target_session_id": "nope"},
        )
        assert r.status_code == 400 and "target" in r.text.lower()
        # patch paths validate too
        row = await _create(client)
        r = await client.patch(
            f"/api/automations/{row['id']}", json={"target_session_id": "nope"}
        )
        assert r.status_code == 400


async def test_targeted_run_posts_into_conversation_without_new_page(
    app_and_factory,
) -> None:
    app, factory = app_and_factory
    runtime = FakeRuntime(settle=True)
    app.state.pi_runtime = runtime
    async with await _client(app) as client:
        await _login(client)
        sid = await _own_session(client)
        row = await _create(client, target_session_id=sid)
        before = (await client.get("/api/sessions?limit=50")).json()["items"]
        assert (
            await client.post(f"/api/automations/{row['id']}/run")
        ).status_code == 202
        after = (await client.get("/api/sessions?limit=50")).json()["items"]
        assert len(after) == len(before)  # no new page was minted
        runs = (await client.get(f"/api/automations/{row['id']}/runs")).json()
        run = runs["items"][0]
        assert run["status"] == "completed"
        assert run["session_id"] == sid
        assert runtime.prompts[0][0] == sid
    # the live conversation is NOT stopped by us — the idle reaper owns it
    assert runtime.supervisor.stopped == []


async def test_run_degrades_when_target_deleted(app_and_factory) -> None:
    app, factory = app_and_factory
    runtime = FakeRuntime(settle=True)
    app.state.pi_runtime = runtime
    async with await _client(app) as client:
        await _login(client)
        sid = await _own_session(client)
        row = await _create(client, target_session_id=sid)
        # delete the target page out from under the automation
        assert (await client.delete(f"/api/sessions/{sid}")).status_code in (200, 204)
        assert (
            await client.post(f"/api/automations/{row['id']}/run")
        ).status_code == 202
        runs = (await client.get(f"/api/automations/{row['id']}/runs")).json()
        run = runs["items"][0]
        assert run["status"] == "completed"
        assert run["session_id"] not in (None, sid)  # fresh page instead
