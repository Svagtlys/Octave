"""PiRuntime composition tests (P1-7) — fake supervisor + fake stores.

Covers the glue invariants: DB-row -> transport argv assembly, dialog
method recording (client never chooses pi's field shape), frame fan-out,
and crash-resume-on-command.
"""

import asyncio

import pytest

from octave.pi_bridge import runtime as runtime_module
from octave.pi_bridge.client import PiRpcError
from octave.pi_bridge.config import PiRuntimeSettings
from octave.pi_bridge.pihome import PihomeRenderer
from octave.pi_bridge.runtime import PiRuntime
from octave.pi_bridge.supervisor import SessionLiveness, SupervisedSession


class FakeSupervisor:
    def __init__(self) -> None:
        self.clients: dict[str, object] = {}
        self.statuses: dict[str, SupervisedSession] = {}
        self.spawn_calls: list[str] = []
        self.respawn_calls: list[str] = []
        self.get_or_spawn_raises: Exception | None = None

    async def get_or_spawn(self, session_id: str):
        self.spawn_calls.append(session_id)
        if self.get_or_spawn_raises is not None:
            self.statuses.setdefault(
                session_id,
                SupervisedSession(
                    session_id=session_id, liveness=SessionLiveness.CRASHED
                ),
            )
            raise self.get_or_spawn_raises
        self.statuses[session_id] = SupervisedSession(
            session_id=session_id, liveness=SessionLiveness.LIVE
        )

    async def respawn(self, session_id: str):
        self.respawn_calls.append(session_id)
        self.statuses[session_id] = SupervisedSession(
            session_id=session_id, liveness=SessionLiveness.LIVE
        )

    def client(self, session_id: str):
        return self.clients.get(session_id)

    def status(self, session_id: str):
        return self.statuses.get(session_id)

    def start_reaper(self) -> None:
        pass

    async def shutdown(self) -> None:
        pass


class FakeClient:
    def __init__(self) -> None:
        self.ui_responses: list[tuple[str, dict]] = []
        self.requests: list[tuple[str, dict]] = []
        self.prompts: list[str] = []

    async def prompt(
        self,
        text: str,
        timeout: float = 30.0,
        images: list[dict] | None = None,
        streaming_behavior: str | None = None,
    ) -> str:
        self.prompts.append((text, streaming_behavior))
        return "started"

    async def request(self, command: str, timeout: float = 120.0, **fields):
        self.requests.append((command, fields))
        return {}

    async def send_extension_ui_response(self, request_id: str, **fields) -> None:
        self.ui_responses.append((request_id, fields))


class FakeStore:
    host = "local"
    pi_session_id: str | None = None
    owner = "alice"
    collab_profile: dict | None = None
    agent_prompt: str | None = None

    def __init__(self, db) -> None:
        pass

    async def get_pi_runtime(self, session_id):
        return (self.host, self.pi_session_id)

    async def get_session_owner(self, session_id):
        return self.owner

    async def get_collab_profile(self, session_id):
        return self.collab_profile

    async def get_spawn_agent_prompt(self, session_id):
        return self.agent_prompt


class _EmptyResult:
    def scalars(self):
        return self

    def all(self):
        return []

    def __iter__(self):
        return iter([])


class FakeDb:
    """Enough surface for McpConfigStore.list_rows() (fleet projection)."""

    async def execute(self, _stmt):
        return _EmptyResult()

    async def scalar(self, _stmt):
        return None  # RunnerStore.get_by_name -> unknown runner

    async def get(self, _model, _pk):
        return None  # user row fallback in context projection


class FakeDbCtx:
    async def __aenter__(self):
        return FakeDb()

    async def __aexit__(self, *args) -> bool:
        return False


@pytest.fixture
def renderer(tmp_path):
    template = tmp_path / "template"
    template.mkdir()
    (template / "settings.json").write_text("{}")
    return PihomeRenderer(
        base_dir=tmp_path / "homes", template_dir=template
    )


@pytest.fixture
def make_runtime(renderer, monkeypatch):
    FakeStore.host = "local"
    FakeStore.pi_session_id = None
    FakeStore.owner = "alice"
    FakeStore.collab_profile = None
    FakeStore.agent_prompt = None
    monkeypatch.setattr(runtime_module, "SessionStore", FakeStore)

    def _make() -> PiRuntime:
        settings = PiRuntimeSettings(runtime_enabled=True, bin="pi")
        rt = PiRuntime(
            settings=settings,
            session_factory=lambda: FakeDbCtx(),
            renderer=renderer,
            supervisor=FakeSupervisor(),
        )
        rt.frames = []

        async def capture(session_id, frame):
            rt.frames.append((session_id, frame))

        rt.attach_broadcast(capture)
        return rt

    return _make


async def test_transport_for_local_builds_pinned_argv(make_runtime) -> None:
    rt = make_runtime()
    transport = await rt._transport_for("sess-1")
    assert "--session-id" in transport._cmd
    assert transport._cmd[transport._cmd.index("--session-id") + 1] == "sess-1"
    assert "PI_CODING_AGENT_DIR" in transport._env
    # uncalibrated session: no append flag, default prompt untouched
    assert "--append-system-prompt" not in transport._cmd


async def test_transport_for_appends_collab_profile(make_runtime) -> None:
    rt = make_runtime()
    FakeStore.collab_profile = {"areas": {"code": "just-do-it"}, "notes": "no popups"}
    transport = await rt._transport_for("sess-1")
    cmd = transport._cmd
    assert "--append-system-prompt" in cmd
    text = cmd[cmd.index("--append-system-prompt") + 1]
    assert "Collaboration profile" in text
    assert "Code & technical" in text
    assert "no popups" in text


async def test_transport_for_injects_agent_system_prompt(make_runtime) -> None:
    rt = make_runtime()
    FakeStore.agent_prompt = "You are the News desk."
    transport = await rt._transport_for("sess-1")
    cmd = transport._cmd
    assert "--system-prompt" in cmd
    assert cmd[cmd.index("--system-prompt") + 1] == "You are the News desk."
    # replacement, not addition: the home SYSTEM.md still exists but the
    # flag wins; collab append (if any) still rides alongside
    assert "--append-system-prompt" not in cmd


async def test_transport_for_honors_recorded_pi_id(make_runtime) -> None:
    FakeStore.pi_session_id = "forked-7"
    rt = make_runtime()
    transport = await rt._transport_for("sess-1")
    assert transport._cmd[transport._cmd.index("--session-id") + 1] == "forked-7"


async def test_transport_for_unknown_runner_fails(make_runtime) -> None:
    FakeStore.host = "study-pc"
    rt = make_runtime()
    with pytest.raises(PiRpcError, match="no enabled runner"):
        await rt._transport_for("sess-1")


async def test_transport_for_missing_owner_fails(make_runtime) -> None:
    FakeStore.owner = None
    rt = make_runtime()
    with pytest.raises(PiRpcError, match="no owner"):
        await rt._transport_for("sess-1")


async def test_dialog_method_recorded_from_request_not_client(
    make_runtime,
) -> None:
    rt = make_runtime()
    fake = FakeClient()
    rt.supervisor.clients["s1"] = fake
    rt.supervisor.statuses["s1"] = SupervisedSession(
        session_id="s1", liveness=SessionLiveness.LIVE
    )
    # The request streams past on the event sink; THAT records the method.
    rt._on_event(
        "s1",
        {"type": "extension_ui_request", "id": "u1", "method": "confirm",
         "title": "T", "message": "M"},
    )
    assert rt._pending_ui[("s1", "u1")] == "confirm"
    # The client's frame never names the method — only its answer.
    await rt.respond_ui("s1", "u1", {"confirmed": True})
    assert fake.ui_responses == [("u1", {"confirmed": True})]


async def test_dialog_wrong_answer_shape_raises(make_runtime) -> None:
    rt = make_runtime()
    fake = FakeClient()
    rt.supervisor.clients["s1"] = fake
    rt.supervisor.statuses["s1"] = SupervisedSession(
        session_id="s1", liveness=SessionLiveness.LIVE
    )
    rt._on_event(
        "s1",
        {"type": "extension_ui_request", "id": "u1", "method": "confirm"},
    )
    # "value" is not a valid confirm answer: ValueError from shaping,
    # the request STAYS pending (no silent falsy resolve).
    with pytest.raises(ValueError, match="boolean 'confirmed'"):
        await rt.respond_ui("s1", "u1", {"value": "Allow"})
    assert fake.ui_responses == []
    assert ("s1", "u1") in rt._pending_ui
    # Correct answer now goes through, one-shot.
    await rt.respond_ui("s1", "u1", {"confirmed": True})
    assert fake.ui_responses == [("u1", {"confirmed": True})]
    assert ("s1", "u1") not in rt._pending_ui


async def test_unknown_dialog_id_fails(make_runtime) -> None:
    rt = make_runtime()
    with pytest.raises(PiRpcError, match="no pending dialog"):
        await rt.respond_ui("s1", "ghost", {"confirmed": True})


async def test_settled_clears_pending_dialogs(make_runtime) -> None:
    rt = make_runtime()
    rt._on_event(
        "s1", {"type": "extension_ui_request", "id": "u1", "method": "input"}
    )
    assert ("s1", "u1") in rt._pending_ui
    rt._on_event("s1", {"type": "agent_settled"})
    assert ("s1", "u1") not in rt._pending_ui


async def test_events_fanout_translated(make_runtime) -> None:
    rt = make_runtime()
    rt._on_event(
        "s1",
        {"type": "message_update",
         "assistantMessageEvent": {"type": "text_delta", "delta": "hi"}},
    )
    await asyncio.sleep(0.02)  # let the fan-out task run
    assert rt.frames == [
        (
            "s1",
            {"type": "pi_event", "session_id": "s1",
             "event": {"t": "delta", "data": "hi"}},
        )
    ]


async def test_state_change_fans_out_status(make_runtime) -> None:
    rt = make_runtime()
    rt._on_state_change(
        SupervisedSession(
            session_id="s1",
            liveness=SessionLiveness.CRASHED,
            crash_info="exit=1 oops",
        )
    )
    await asyncio.sleep(0.02)
    assert rt.frames == [
        ("s1", {"type": "pi_status", "session_id": "s1",
                "state": "crashed", "crash_info": "exit=1 oops"})
    ]


async def test_crashed_session_resumes_on_next_command(make_runtime) -> None:
    rt = make_runtime()
    fake = FakeClient()
    supervisor: FakeSupervisor = rt.supervisor
    supervisor.clients["s1"] = fake
    supervisor.get_or_spawn_raises = PiRpcError("session 's1' is crashed: ...")
    await rt.prompt("s1", "still there?")
    assert supervisor.respawn_calls == ["s1"]
    assert fake.prompts == [("still there?", None)]


async def test_failed_session_does_not_auto_retry(make_runtime) -> None:
    rt = make_runtime()
    supervisor: FakeSupervisor = rt.supervisor
    supervisor.get_or_spawn_raises = PiRpcError("session 's1' is failed: ...")
    supervisor.statuses["s1"] = SupervisedSession(
        session_id="s1", liveness=SessionLiveness.FAILED
    )
    with pytest.raises(PiRpcError, match="failed"):
        await rt.prompt("s1", "hi")
    assert supervisor.respawn_calls == []


async def test_prompt_midrun_rejection_retries_as_steer(make_runtime) -> None:
    """A send during a live run must never be lost: pi's streaming
    rejection triggers a steer retry (rpc-commands.md#prompt)."""
    from octave.pi_bridge.client import PiRpcError

    rt = make_runtime()

    class StreamingRejectClient(FakeClient):
        async def prompt(self, text, timeout=30.0, images=None,
                         streaming_behavior=None):
            self.prompts.append((text, streaming_behavior))
            if streaming_behavior is None:
                raise PiRpcError(
                    "prompt failed: Agent is already streaming; specify "
                    "streamingBehavior ('steer' or 'followUp') to queue"
                )
            return "queued"

    fake = StreamingRejectClient()
    rt.supervisor.clients["s1"] = fake
    rt.supervisor.statuses["s1"] = SupervisedSession(
        session_id="s1", liveness=SessionLiveness.LIVE
    )
    result = await rt.prompt("s1", "mid-thinking interjection")
    assert result == "queued"
    assert fake.prompts == [
        ("mid-thinking interjection", None),
        ("mid-thinking interjection", "steer"),
    ]


async def test_prompt_non_streaming_error_is_not_retried(make_runtime) -> None:
    """Only pi's streaming rejection steers; other failures surface."""
    from octave.pi_bridge.client import PiRpcError

    rt = make_runtime()

    class BrokenClient(FakeClient):
        async def prompt(self, text, timeout=30.0, images=None,
                         streaming_behavior=None):
            self.prompts.append((text, streaming_behavior))
            raise PiRpcError("prompt failed: model not found")

    fake = BrokenClient()
    rt.supervisor.clients["s1"] = fake
    rt.supervisor.statuses["s1"] = SupervisedSession(
        session_id="s1", liveness=SessionLiveness.LIVE
    )
    import pytest

    with pytest.raises(PiRpcError, match="model not found"):
        await rt.prompt("s1", "doomed")
    assert fake.prompts == [("doomed", None)]


async def test_steer_archives_live_thinking_for_ui(make_runtime) -> None:
    """A steer while the model is thinking must tell the UI to split the
    thinking block (piTranscript 'thinking_archive') so post-steer
    reasoning renders as a NEW block after the user's row."""
    rt = make_runtime()
    fake = FakeClient()
    rt.supervisor.clients["s1"] = fake
    rt.supervisor.statuses["s1"] = SupervisedSession(
        session_id="s1", liveness=SessionLiveness.LIVE
    )
    # In-flight thinking on this turn (as buffered by _persist_stream).
    rt._turn_thinking.setdefault("s1", []).append("mid-thought…")

    await rt.steer("s1", "actually, do it this way")

    assert fake.requests == [("steer", {"message": "actually, do it this way"})]
    await asyncio.sleep(0.02)  # let the fan-out task run
    assert rt.frames[-1][1] == {
        "type": "pi_event",
        "session_id": "s1",
        "event": {"t": "thinking_archive"},
    }


async def test_steer_without_thinking_sends_no_archive(make_runtime) -> None:
    rt = make_runtime()
    fake = FakeClient()
    rt.supervisor.clients["s1"] = fake
    rt.supervisor.statuses["s1"] = SupervisedSession(
        session_id="s1", liveness=SessionLiveness.LIVE
    )

    await rt.steer("s1", "follow-up nudge")

    assert fake.requests == [("steer", {"message": "follow-up nudge"})]
    await asyncio.sleep(0.02)
    for _sid, frame in rt.frames:
        assert frame.get("event", {}).get("t") != "thinking_archive"


# ---- durable transcript (events table) ----------------------------------


async def _seed_session(factory) -> None:
    from octave.db.models import Session, User

    async with factory() as db:
        db.add(
            User(id="u1", username="alice", password_hash=None, display_name="Alice")
        )
        db.add(Session(id="s1", created_by_user_id="u1"))
        await db.commit()



async def test_stream_persists_tools_and_assistant(make_runtime, tmp_path) -> None:
    """The events table must contain what the user saw: tool rows in
    stream order, then one assistant row with accumulated text+thinking."""
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from octave.db._bootstrap import create_sqlite_engine
    from octave.db.models import Base, Event
    from octave.pi_bridge.persist import TranscriptWriter

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    await _seed_session(factory)
    rt = make_runtime()
    rt._session_factory = factory
    rt.transcript = TranscriptWriter(factory)

    rt._on_event("s1", {"type": "message_update",
                        "assistantMessageEvent": {"type": "thinking_delta", "delta": "hmm "}})
    rt._on_event("s1", {"type": "message_update",
                        "assistantMessageEvent": {"type": "text_delta", "delta": "Hello "}})
    rt._on_event("s1", {"type": "tool_execution_start",
                        "toolCallId": "c1", "toolName": "read", "args": {"path": "a"}})
    rt._on_event("s1", {"type": "tool_execution_end", "toolCallId": "c1",
                        "toolName": "read", "isError": False,
                        "result": {"content": [{"type": "text", "text": "body"}]}})
    rt._on_event("s1", {"type": "message_update",
                        "assistantMessageEvent": {"type": "text_delta", "delta": "world"}})
    rt._on_event("s1", {"type": "agent_settled"})
    await rt.transcript.flush("s1")

    async with factory() as db:
        rows = (await db.execute(select(Event.kind, Event.payload).order_by(Event.seq))).all()
    kinds = [r.kind for r in rows]
    assert kinds == ["tool_call", "tool_result", "assistant_message"]
    assert rows[0].payload["arguments"] == '{"path": "a"}'
    assert rows[1].payload["content"] == "body"
    assert rows[2].payload["content"] == "Hello world"
    assert rows[2].payload["thinking"] == "hmm "


async def test_record_user_message_persists_and_survives_unknown_user(make_runtime, tmp_path) -> None:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from octave.db._bootstrap import create_sqlite_engine
    from octave.db.models import Base, Event
    from octave.pi_bridge.persist import TranscriptWriter

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't2.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    await _seed_session(factory)
    rt = make_runtime()
    rt._session_factory = factory
    rt.transcript = TranscriptWriter(factory)

    await rt.record_user_message("s1", "no-such-user", "mid-thinking steer")
    await rt.transcript.flush("s1")

    async with factory() as db:
        rows = (await db.execute(select(Event.kind, Event.payload))).all()
    assert rows == [
        ("user_message", {"content": "mid-thinking steer", "attachments": None})
    ]


# ---- per-agent model binding (the "small tag loaded 3.8 Chat" bug) ----


async def _seed_binding_env(factory) -> None:
    from octave.db.models import Agent, Session, User
    from octave.db.models.inference import InferenceConfig

    await _seed_session(factory)
    async with factory() as db:
        db.add(
            Agent(
                id="a_oct",
                name="Octave",
                model_binding={"kind": "tag", "tags": ["small", "tools"]},
                assignments={},
            )
        )
        db.add(
            Agent(
                id="a_exp",
                name="Explicit",
                model_binding={"kind": "explicit", "adapter": "local-model",
                               "model": "Some-Model-9B"},
                assignments={},
            )
        )
        db.add(
            InferenceConfig(
                id="default",
                adapter="lemonade",
                base_url="http://engine",
                default_model="Qwen3.8-Chat",
                model_tags={
                    "Qwen3.8-Chat": ["tools", "vision"],
                    "Qwen3-4B-Instruct-2507-GGUF": ["small", "tools"],
                    "other-small": ["small"],
                },
            )
        )
        db.add(Session(id="s_tag", created_by_user_id="u1", agent_id="a_oct"))
        db.add(Session(id="s_exp", created_by_user_id="u1", agent_id="a_exp"))
        db.add(Session(id="s_none", created_by_user_id="u1"))
        await db.commit()


def _binding_runtime(make_runtime, factory):
    rt = make_runtime()
    rt._session_factory = factory
    return rt


async def test_agent_tag_binding_resolves_over_global(make_runtime, tmp_path) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from octave.db._bootstrap import create_sqlite_engine
    from octave.db.models import Base

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'b.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    await _seed_binding_env(factory)
    rt = _binding_runtime(make_runtime, factory)

    assert await rt.resolve_model_for_session("s_tag") == (
        "local-model",
        "Qwen3-4B-Instruct-2507-GGUF",
    )
    assert await rt.resolve_model_for_session("s_exp") == ("local-model", "Some-Model-9B")
    # no agent -> None (global default chain stands)
    assert await rt.resolve_model_for_session("s_none") is None


async def test_unresolvable_tag_falls_back_with_warning(make_runtime, tmp_path) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from octave.db._bootstrap import create_sqlite_engine
    from octave.db.models import Agent, Base, Session

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'b2.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    await _seed_binding_env(factory)
    async with factory() as db:
        db.add(
            Agent(
                id="a_bad",
                name="Broken",
                model_binding={"kind": "tag", "tags": ["nonexistent-tag"]},
                assignments={},
            )
        )
        db.add(Session(id="s_bad", created_by_user_id="u1", agent_id="a_bad"))
        await db.commit()
    rt = _binding_runtime(make_runtime, factory)

    assert await rt.resolve_model_for_session("s_bad") is None  # + loud log


def test_supervisor_prefers_model_resolver_over_default() -> None:
    import asyncio as aio

    from octave.pi_bridge.supervisor import PiSupervisor

    sup = PiSupervisor(
        transport_factory=lambda sid: None,
        default_model=("local-model", "GLOBAL"),
        model_resolver=lambda sid: aio.sleep(0, ("local-model", "AGENT")),
    )
    assert aio.run(sup._resolve_default_model("s1")) == ("local-model", "AGENT")
