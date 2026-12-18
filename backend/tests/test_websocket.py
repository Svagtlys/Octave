"""WebSocket handshake auth (issue #122) + echo flow regression.

Identity rides the ``octave_session`` cookie the browser attaches to the
upgrade (no token in query strings — spec: nothing leaks into access
logs). Unknown/missing cookie -> close 4401 before accept; ``join`` on a
session the user neither owns nor participates in -> close 4403.

Seeding runs in the app's own lifespan so the sqlite engine and the
TestClient share one event loop.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from octave.agent import AgentInstanceManager
from octave.agent.composition import (
    build_message_router,  # noqa: F401  (documented surface)
)
from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.auth.service import AuthService
from octave.auth.store import AuthStore
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import (
    Agent,
    AgentInstance,
    Base,
    Participant,
    Session,
    SessionParticipant,
    User,
)
from octave.inference.types import Message  # noqa: F401
from octave.websocket.connection import router as ws_router
from tests.agent.fakes import ScriptedAdapter, final_result, tool_call, tool_result
from tests.agent.test_turn_runner import FakeRegistry


def _make_app(tmp_path: Path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'ws.db'}")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            engine, expire_on_commit=False
        )
        app.state.db_session_factory = factory
        app.state.auth_hasher = DummyHasher()
        app.state.auth_settings = AuthSettings()

        async with factory() as s:
            store = AuthStore(s)
            alice = await store.create_user(
                username="alice", display_name="Alice", password_hash="dummy$pw"
            )
            bob = await store.create_user(
                username="bob", display_name="Bob", password_hash="dummy$pw"
            )
            # create_user already inserted each user's Participant row;
            # reuse alice's rather than inserting a second one.
            alice_pid = await s.scalar(
                select(Participant.id).where(Participant.user_id == alice.id)
            )
            s.add(Session(id="s_alice", created_by_user_id=alice.id, status="active"))
            s.add(SessionParticipant(session_id="s_alice", participant_id=alice_pid))
            s.add(Session(id="s_bob", created_by_user_id=bob.id, status="active"))
            await s.commit()
            service = AuthService(
                store=AuthStore(s), hasher=DummyHasher(), settings=AuthSettings()
            )
            app.state.tokens = {
                "alice": await service.login("alice", "pw"),
                "bob": await service.login("bob", "pw"),
            }
            await s.commit()
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(lifespan=lifespan)
    app.include_router(ws_router)
    return app


@pytest.fixture
def ws_client(tmp_path: Path):
    with TestClient(_make_app(tmp_path)) as client:
        yield client


def _cookie(token: str) -> dict[str, str]:
    return {"cookie": f"octave_session={token}"}


def test_handshake_without_cookie_closes_4401(ws_client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        with ws_client.websocket_connect("/ws"):
            pass
    assert exc.value.code == 4401


def test_handshake_with_garbage_cookie_closes_4401(ws_client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        with ws_client.websocket_connect("/ws", headers=_cookie("not-a-token")):
            pass
    assert exc.value.code == 4401


def test_echo_with_valid_cookie(ws_client: TestClient) -> None:
    token = ws_client.app.state.tokens["alice"]
    with ws_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "ping", "payload": "hello"}))
        response = json.loads(ws.receive_text())
    assert response["type"] == "pong"
    assert response["payload"] == "hello"


def test_join_own_session_ok(ws_client: TestClient) -> None:
    token = ws_client.app.state.tokens["alice"]
    with ws_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
        response = json.loads(ws.receive_text())
    assert response == {"type": "joined", "session_id": "s_alice", "runtime": "legacy"}


def test_join_foreign_session_closes_4403(ws_client: TestClient) -> None:
    token = ws_client.app.state.tokens["bob"]
    with ws_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
    assert exc.value.code == 4403


# --- user_message flow (issue #60) -------------------------------------

_FAKE_BINDING = {"kind": "explicit", "adapter": "fake", "model": "mock-model"}


def _make_pipeline_app(tmp_path: Path) -> FastAPI:
    """App with the full request-flow seams: scripted adapter + fake MCP
    registry on app.state, agent spawned into s_alice."""
    app = _make_app(tmp_path)
    # Capture the original lifespan BEFORE reassignment: reading
    # app.router.lifespan_context inside the new one would resolve to the
    # new function itself (infinite recursion).
    base = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(inner_app: FastAPI) -> AsyncIterator[None]:
        async with base(inner_app):
            async with inner_app.state.db_session_factory() as s:
                s.add(Agent(id="a_oct", name="Octave", model_binding=_FAKE_BINDING))
                await s.commit()
            async with inner_app.state.db_session_factory() as s:
                await AgentInstanceManager(s).spawn(
                    agent_id="a_oct", session_id="s_alice"
                )
                await s.commit()
            inner_app.state.inference_adapter = ScriptedAdapter(
                [
                    tool_result(tool_call("c1", "mcp__fs__write", '{"a": 1}')),
                    final_result("File written."),
                ]
            )
            inner_app.state.inference_adapter_name = "fake"
            inner_app.state.mcp_registry = FakeRegistry()
            yield

    app.router.lifespan_context = lifespan
    return app


@pytest.fixture
def pipeline_client(tmp_path: Path):
    with TestClient(_make_pipeline_app(tmp_path)) as client:
        yield client


def test_user_message_drives_full_flow_and_broadcasts(
    pipeline_client: TestClient,
) -> None:
    token = pipeline_client.app.state.tokens["alice"]
    with pipeline_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
        assert json.loads(ws.receive_text())["type"] == "joined"
        ws.send_text(
            json.dumps(
                {"type": "user_message", "session_id": "s_alice", "content": "hi"}
            )
        )
        frames: list[dict] = []
        while len([f for f in frames if f["type"] == "event"]) < 5:
            frames.append(json.loads(ws.receive_text()))
    events = [f for f in frames if f["type"] == "event"]
    assert [f["kind"] for f in events] == [
        "user_message",
        "context_injection",
        "tool_call",
        "tool_result",
        "assistant_message",
    ]
    assert [f["seq"] for f in events] == [1, 2, 3, 4, 5]
    assert events[0]["content"] == "hi"
    assert events[0]["author"] == "Alice"
    assert events[4]["content"] == "File written."
    assert events[4]["author"] == "Octave"


def test_user_message_streams_before_committed_events(
    pipeline_client: TestClient,
) -> None:
    """stream_* frames arrive while the turn runs, before the post-commit
    event broadcast (issue #45)."""
    token = pipeline_client.app.state.tokens["alice"]
    with pipeline_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
        assert json.loads(ws.receive_text())["type"] == "joined"
        ws.send_text(
            json.dumps(
                {"type": "user_message", "session_id": "s_alice", "content": "hi"}
            )
        )
        frames: list[dict] = []
        while not any(
            f["type"] == "event" and f.get("kind") == "assistant_message"
            for f in frames
        ):
            frames.append(json.loads(ws.receive_text()))
    stream_types = [f["type"] for f in frames if f["type"].startswith("stream_")]
    assert stream_types == [
        "stream_tool_start",
        "stream_tool_args",
        "stream_tool_result",
        "stream_text",
    ]
    start = frames[0]
    assert start["session_id"] == "s_alice"
    assert start["round"] == 0 and start["index"] == 0
    assert start["call_id"] == "c1" and start["name"] == "mcp__fs__write"
    assert frames[2]["is_error"] is False
    assert frames[3]["delta"] == "File written."
    # Stream frames all precede the committed event frames.
    assert next(i for i, f in enumerate(frames) if f["type"] == "event") == 4


def test_user_message_without_adapter_sends_error_frame(
    ws_client: TestClient,
) -> None:
    """ws_client app has no inference_adapter on state -> error frame,
    socket stays open."""
    token = ws_client.app.state.tokens["alice"]
    with ws_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
        json.loads(ws.receive_text())  # joined
        ws.send_text(
            json.dumps(
                {"type": "user_message", "session_id": "s_alice", "content": "hi"}
            )
        )
        frame = json.loads(ws.receive_text())
        assert frame["type"] == "error"
        assert "not configured" in frame["error"]
        ws.send_text(json.dumps({"type": "ping", "payload": "still alive"}))
        assert json.loads(ws.receive_text())["type"] == "pong"


def test_user_message_foreign_session_closes_4403(
    pipeline_client: TestClient,
) -> None:
    token = pipeline_client.app.state.tokens["bob"]
    with pipeline_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(
            json.dumps(
                {"type": "user_message", "session_id": "s_alice", "content": "hi"}
            )
        )
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
    assert exc.value.code == 4403


# --- default agent wiring (chat works out of the box) -------------------


def _make_no_agent_app(tmp_path: Path) -> FastAPI:
    """App with the pipeline seams configured but NO agent seeded — the
    user-facing scenario: inference settings saved, fresh session, chat
    must still answer."""
    app = _make_app(tmp_path)
    base = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(inner_app: FastAPI) -> AsyncIterator[None]:
        async with base(inner_app):
            inner_app.state.inference_adapter = ScriptedAdapter(
                [final_result("Hello from Octave!")]
            )
            inner_app.state.inference_adapter_name = "fake"
            inner_app.state.mcp_registry = FakeRegistry()
            yield

    app.router.lifespan_context = lifespan
    return app


def test_message_without_seeded_agent_gets_reply(tmp_path: Path) -> None:
    """No Agent/instance exists anywhere: the default Octave agent must be
    ensured on the fly so the turn runs and a reply lands. Deterministic
    ordering: the server handles frames sequentially, so the pong that
    follows our trailing ping bounds the chat frames."""
    with TestClient(_make_no_agent_app(tmp_path)) as client:
        token = client.app.state.tokens["alice"]
        with client.websocket_connect("/ws", headers=_cookie(token)) as ws:
            ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
            assert json.loads(ws.receive_text())["type"] == "joined"
            ws.send_text(
                json.dumps(
                    {"type": "user_message", "session_id": "s_alice", "content": "hi"}
                )
            )
            ws.send_text(json.dumps({"type": "ping", "payload": "sync"}))
            frames: list[dict] = []
            while True:
                frame = json.loads(ws.receive_text())
                if frame["type"] == "pong":
                    break
                frames.append(frame)
    events = [f for f in frames if f["type"] == "event"]
    assert [f["kind"] for f in events] == [
        "user_message",
        "context_injection",
        "assistant_message",
    ]
    assert events[2]["content"] == "Hello from Octave!"
    assert events[2]["author"] == "Octave"
    assert not [f for f in frames if f["type"] == "error"]


# --- chosen-agent spawn (issue #187) ------------------------------------


def _make_chosen_agent_app(
    tmp_path: Path, *, agent_status: str = "active", lock_roster: bool = False
) -> FastAPI:
    """Pipeline app where s_alice picks a_chosen (sessions.agent_id). No
    default agent seeded — spawn must honor the choice, not fall back."""
    app = _make_app(tmp_path)
    base = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(inner_app: FastAPI) -> AsyncIterator[None]:
        async with base(inner_app):
            async with inner_app.state.db_session_factory() as s:
                s.add(
                    Agent(
                        id="a_chosen",
                        name="Chosen",
                        status=agent_status,
                        model_binding=_FAKE_BINDING,
                    )
                )
                row = await s.get(Session, "s_alice")
                assert row is not None
                row.agent_id = "a_chosen"
                await s.commit()
            if lock_roster:
                # An instance of ANOTHER agent already locks the roster.
                async with inner_app.state.db_session_factory() as s:
                    s.add(
                        Agent(
                            id="a_locker",
                            name="Locker",
                            model_binding=_FAKE_BINDING,
                        )
                    )
                    await s.commit()
                async with inner_app.state.db_session_factory() as s:
                    await AgentInstanceManager(s).spawn(
                        agent_id="a_locker", session_id="s_alice"
                    )
                    await s.commit()
            inner_app.state.inference_adapter = ScriptedAdapter(
                [final_result("Chosen replies.")]
            )
            inner_app.state.inference_adapter_name = "fake"
            inner_app.state.mcp_registry = FakeRegistry()
            yield

    app.router.lifespan_context = lifespan
    return app


def _drain_until_pong(ws) -> list[dict]:
    ws.send_text(json.dumps({"type": "ping", "payload": "sync"}))
    frames: list[dict] = []
    while True:
        frame = json.loads(ws.receive_text())
        if frame["type"] == "pong":
            return frames
        frames.append(frame)


def _db_instance_pairs(tmp_path: Path) -> tuple[set[tuple[str, str]], bool]:
    """Reopen the temp DB (after the TestClient loop is gone): every
    ``(session_id, agent_id)`` instance pair and whether the built-in
    ``octave-default`` definition exists."""
    import asyncio

    async def _check() -> tuple[set[tuple[str, str]], bool]:
        engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'ws.db'}")
        try:
            async with async_sessionmaker(engine)() as s:
                rows = (
                    await s.execute(
                        select(AgentInstance.session_id, AgentInstance.agent_id)
                    )
                ).all()
                default = await s.get(Agent, "octave-default")
        finally:
            await engine.dispose()
        return {(r[0], r[1]) for r in rows}, default is not None

    return asyncio.run(_check())


def test_chosen_agent_spawns_and_answers(tmp_path: Path) -> None:
    app = _make_chosen_agent_app(tmp_path)
    with TestClient(app) as client:
        token = client.app.state.tokens["alice"]
        with client.websocket_connect("/ws", headers=_cookie(token)) as ws:
            ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
            assert json.loads(ws.receive_text())["type"] == "joined"
            ws.send_text(
                json.dumps(
                    {"type": "user_message", "session_id": "s_alice", "content": "hi"}
                )
            )
            frames = _drain_until_pong(ws)
    events = [f for f in frames if f["type"] == "event"]
    assistant = [f for f in events if f["kind"] == "assistant_message"]
    assert assistant and assistant[0]["author"] == "Chosen"
    assert not [f for f in frames if f["type"] == "error"]
    # The chosen agent got the instance; the default was never created.
    pairs, default_exists = _db_instance_pairs(tmp_path)
    assert ("s_alice", "a_chosen") in pairs
    assert not default_exists


def test_chosen_agent_paused_sends_error_frame(tmp_path: Path) -> None:
    app = _make_chosen_agent_app(tmp_path, agent_status="paused")
    with TestClient(app) as client:
        token = client.app.state.tokens["alice"]
        with client.websocket_connect("/ws", headers=_cookie(token)) as ws:
            ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
            assert json.loads(ws.receive_text())["type"] == "joined"
            ws.send_text(
                json.dumps(
                    {"type": "user_message", "session_id": "s_alice", "content": "hi"}
                )
            )
            frame = json.loads(ws.receive_text())
            assert frame["type"] == "error"
            ws.send_text(json.dumps({"type": "ping", "payload": "still alive"}))
            assert json.loads(ws.receive_text())["type"] == "pong"


def test_locked_roster_never_spawns_chosen_or_default(tmp_path: Path) -> None:
    """An existing instance (another agent) locks the roster: the chosen
    agent never joins, and the default fallback is not consulted either —
    the turn runs on the locked roster's agent."""
    app = _make_chosen_agent_app(tmp_path, lock_roster=True)
    with TestClient(app) as client:
        token = client.app.state.tokens["alice"]
        with client.websocket_connect("/ws", headers=_cookie(token)) as ws:
            ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
            assert json.loads(ws.receive_text())["type"] == "joined"
            ws.send_text(
                json.dumps(
                    {"type": "user_message", "session_id": "s_alice", "content": "hi"}
                )
            )
            frames = _drain_until_pong(ws)
    events = [f for f in frames if f["type"] == "event"]
    assistant = [f for f in events if f["kind"] == "assistant_message"]
    assert assistant and assistant[0]["author"] == "Locker"
    assert not [f for f in frames if f["type"] == "error"]
    pairs, default_exists = _db_instance_pairs(tmp_path)
    assert pairs == {("s_alice", "a_locker")}
    assert not default_exists


def test_user_message_into_terminal_session_sends_error_frame(
    tmp_path: Path,
) -> None:
    """Issue #167 defect: ensure_default_agent ran outside the per-frame
    try/except, so a message into a completed session raised
    TerminalSessionError through the outer handler and killed the socket.
    Expected after fix: error frame, socket stays alive."""
    app = _make_no_agent_app(tmp_path)
    base = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(inner_app: FastAPI) -> AsyncIterator[None]:
        async with base(inner_app):
            async with inner_app.state.db_session_factory() as s:
                alice_id = await s.scalar(
                    select(User.id).where(User.username == "alice")
                )
                pid = await s.scalar(
                    select(Participant.id).where(Participant.user_id == alice_id)
                )
                s.add(
                    Session(
                        id="s_done",
                        created_by_user_id=alice_id,
                        status="completed",
                    )
                )
                s.add(SessionParticipant(session_id="s_done", participant_id=pid))
                await s.commit()
            yield

    app.router.lifespan_context = lifespan
    with TestClient(app) as client:
        token = client.app.state.tokens["alice"]
        with client.websocket_connect("/ws", headers=_cookie(token)) as ws:
            ws.send_text(
                json.dumps(
                    {"type": "user_message", "session_id": "s_done", "content": "hi"}
                )
            )
            frame = json.loads(ws.receive_text())
            assert frame["type"] == "error"
            ws.send_text(json.dumps({"type": "ping", "payload": "still alive"}))
            assert json.loads(ws.receive_text())["type"] == "pong"
