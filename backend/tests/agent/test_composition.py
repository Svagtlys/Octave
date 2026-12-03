"""build_message_router wires the full driver (issue #60).

End-to-end over real SQLite with the scripted adapter: one deliver()
produces the whole stage chain in the transcript, in order. The LLM
decider's 1:1 fast path needs no completion call for the single agent.
"""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.agent import AgentInstanceManager
from octave.agent.composition import (
    DEFAULT_AGENT_ID,
    build_message_router,
    ensure_default_agent,
)
from octave.agent.router import StopReason
from octave.db.config import DbConfig
from octave.db.event_store import EventStore
from octave.db.models import Agent, AgentInstance, Base, Session, User
from octave.db.sqlite_adapter import SqliteVecAdapter
from octave.db.types import AgentStatus, EventKind
from tests.agent.fakes import ScriptedAdapter, final_result, tool_call, tool_result
from tests.agent.test_turn_runner import FakeRegistry  # reuse the fake

_FAKE_BINDING = {"kind": "explicit", "adapter": "fake", "model": "mock-model"}


async def _seed(session_factory) -> None:
    async with session_factory() as session:
        session.add(User(id="u_1", username="alice", display_name="Alice"))
        session.add(Agent(id="a_1", name="Octave", model_binding=_FAKE_BINDING))
        session.add(Session(id="s_1", created_by_user_id="u_1", status="active"))
        await session.commit()
    async with session_factory() as session:
        await AgentInstanceManager(session).spawn(agent_id="a_1", session_id="s_1")
        await session.commit()
    async with session_factory() as session:
        # alice's participant is created by the users' create path in tests:
        # add one manually and make her a member.
        from sqlalchemy import select

        from octave.db.models import Participant, SessionParticipant

        pid = await session.scalar(
            select(Participant.id).where(Participant.user_id == "u_1")
        )
        if pid is None:
            participant = Participant(id="p_u1", user_id="u_1", label="Alice")
            session.add(participant)
            await session.flush()
            pid = participant.id
        session.add(SessionParticipant(session_id="s_1", participant_id=pid))
        await session.commit()


async def test_deliver_produces_full_stage_chain(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed(session_factory)
    adapter = ScriptedAdapter(
        [tool_result(tool_call("c1", "mcp__fs__write", "{}")), final_result("Done")]
    )
    async with session_factory() as session:
        router = build_message_router(
            session, adapter=adapter, tool_registry=FakeRegistry(), adapter_name="fake"
        )
        outcome = await router.deliver(
            "s_1", author_participant_id="p_u1", content="make a file"
        )
        await session.commit()
    assert outcome.stop_reason == StopReason.AWAIT_USER
    assert len(outcome.turns) == 1

    async with session_factory() as session:
        events = await EventStore(session).read("s_1")
    assert [e.kind for e in events] == [
        "user_message",
        "context_injection",
        "tool_call",
        "tool_result",
        "assistant_message",
    ]
    # The bracket covers the runner's appends through the reply event.
    turn = outcome.turns[0]
    assert turn.seq_start == 2 and turn.seq_end == 5


@pytest_asyncio.fixture
async def vec_env(
    tmp_path: Path,
) -> AsyncIterator[tuple[SqliteVecAdapter, async_sessionmaker[AsyncSession]]]:
    """Vec-enabled DB: VaultStore.upsert calls remove_vector, so the vec0
    table must exist (mirrors tests/agent/test_summaries.py::env)."""
    config = DbConfig(
        adapter="sqlite",
        url=f"sqlite+aiosqlite:///{tmp_path / 'composition.db'}",
        embedding_dim=4,
    )
    adapter = SqliteVecAdapter(config)
    engine = adapter.make_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await adapter.ensure_vector_store(conn)
    yield adapter, adapter.make_session_factory(engine)
    await engine.dispose()


async def test_build_session_summarizer_peek_reads_collected_summary(
    vec_env: tuple[SqliteVecAdapter, async_sessionmaker[AsyncSession]],
) -> None:
    """The helper is the production seam: collect persists, peek reads back."""
    from octave.agent.composition import build_session_summarizer
    from octave.db.models import Participant, SessionParticipant

    adapter, factory = vec_env
    async with factory() as session:
        session.add(User(id="u_1", username="alice", display_name="Alice"))
        session.add(Participant(id="p_u1", user_id="u_1", label="Alice"))
        session.add(Session(id="s_1", created_by_user_id="u_1", status="active"))
        session.add(SessionParticipant(session_id="s_1", participant_id="p_u1"))
        await EventStore(session).append(
            "s_1",
            EventKind.USER_MESSAGE,
            author_participant_id="p_u1",
            payload={"content": "hello"},
        )
        await session.commit()

    scripted = ScriptedAdapter([final_result("Title: Recap\nWe said hello.")])
    async with factory() as session:
        summarizer = build_session_summarizer(
            session,
            db_adapter=adapter,
            adapter=scripted,
            adapter_name="fake",
        )
        summary = await summarizer.collect("s_1", force=True)
        await session.commit()
    assert summary is not None and summary.title == "Recap"
    assert len(scripted.requests) == 1

    async with factory() as session:
        peeked = await build_session_summarizer(session, db_adapter=adapter).peek("s_1")
    assert peeked is not None
    assert peeked.title == "Recap" and peeked.content == "We said hello."
    assert peeked.model_name == "fake"


# -- ensure_default_agent -----------------------------------------------------


async def _seed_session_only(session_factory) -> None:
    async with session_factory() as session:
        session.add(User(id="u_1", username="alice", display_name="Alice"))
        session.add(Session(id="s_1", created_by_user_id="u_1", status="active"))
        await session.commit()


async def test_ensure_default_agent_creates_and_spawns_once(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_session_only(session_factory)
    for _ in range(2):  # idempotent
        async with session_factory() as session:
            await ensure_default_agent(
                session, adapter_name="openai", model="llama", session_id="s_1"
            )
            await session.commit()
    async with session_factory() as session:
        agent = await session.get(Agent, DEFAULT_AGENT_ID)
        instances = (
            await session.execute(
                select(AgentInstance).where(AgentInstance.agent_id == DEFAULT_AGENT_ID)
            )
        ).all()
    assert agent is not None
    assert agent.model_binding == {
        "kind": "explicit",
        "adapter": "openai",
        "model": "llama",
    }
    assert len(instances) == 1


async def test_ensure_default_agent_follows_binding_drift(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_session_only(session_factory)
    async with session_factory() as session:
        await ensure_default_agent(
            session, adapter_name="openai", model="llama", session_id="s_1"
        )
        await session.commit()
    async with session_factory() as session:
        await ensure_default_agent(
            session, adapter_name="openai", model="qwen", session_id="s_1"
        )
        await session.commit()
    async with session_factory() as session:
        agent = await session.get(Agent, DEFAULT_AGENT_ID)
    assert agent is not None and agent.model_binding["model"] == "qwen"


async def test_ensure_default_agent_respects_paused(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_session_only(session_factory)
    async with session_factory() as session:
        session.add(
            Agent(
                id=DEFAULT_AGENT_ID,
                name="Octave",
                model_binding={"kind": "explicit", "adapter": "openai", "model": "m"},
                status=str(AgentStatus.PAUSED),
            )
        )
        await session.commit()
    async with session_factory() as session:
        await ensure_default_agent(
            session, adapter_name="openai", model="m", session_id="s_1"
        )
        await session.commit()
    async with session_factory() as session:
        instances = (
            await session.execute(
                select(AgentInstance).where(AgentInstance.agent_id == DEFAULT_AGENT_ID)
            )
        ).all()
    assert instances == []


async def test_ensure_default_agent_defers_to_existing_roster(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A session that already owns an agent keeps its roster exclusive —
    the default never joins a session with any instance."""
    async with session_factory() as session:
        session.add(User(id="u_1", username="alice", display_name="Alice"))
        session.add(Agent(id="a_mine", name="Mine", model_binding=_FAKE_BINDING))
        session.add(Session(id="s_1", created_by_user_id="u_1", status="active"))
        await session.commit()
    async with session_factory() as session:
        await AgentInstanceManager(session).spawn(agent_id="a_mine", session_id="s_1")
        await session.commit()
    async with session_factory() as session:
        await ensure_default_agent(
            session, adapter_name="openai", model="m", session_id="s_1"
        )
        await session.commit()
    async with session_factory() as session:
        instances = (
            await session.execute(
                select(AgentInstance).where(AgentInstance.session_id == "s_1")
            )
        ).all()
    assert len(instances) == 1


async def test_default_tag_lookup_resolves_from_db(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Production wiring (issue #14): an agent with a tag binding resolves
    through the DB-backed ModelTagStore the builder defaults in — no call
    site passes a lookup."""
    from octave.db.models import (
        InferenceConfig,
        ModelTagDef,
        Participant,
        SessionParticipant,
    )

    async with session_factory() as session:
        session.add(User(id="u_9", username="tagger", display_name="Tagger"))
        session.add(
            Agent(
                id="a_tag",
                name="Tagged",
                model_binding={"kind": "tag", "tag": "quick"},
            )
        )
        session.add(Session(id="s_tag", created_by_user_id="u_9", status="active"))
        session.add(ModelTagDef(name="quick"))
        session.add(
            InferenceConfig(
                id="default",
                adapter="fake",
                base_url="http://fake.test/v1",
                model_tags={"chosen-model": ["quick"]},
            )
        )
        await session.commit()
    async with session_factory() as session:
        await AgentInstanceManager(session).spawn(agent_id="a_tag", session_id="s_tag")
        participant = Participant(id="p_tag", user_id="u_9", label="Tagger")
        session.add(participant)
        await session.flush()
        session.add(SessionParticipant(session_id="s_tag", participant_id="p_tag"))
        await session.commit()

    adapter = ScriptedAdapter([final_result("Tagged reply")])
    async with session_factory() as session:
        router = build_message_router(
            session, adapter=adapter, tool_registry=FakeRegistry(), adapter_name="fake"
        )
        outcome = await router.deliver(
            "s_tag", author_participant_id="p_tag", content="hi"
        )
        await session.commit()
    assert len(outcome.turns) == 1
    # The tag binding resolved through the defaulted DB-backed lookup:
    assert adapter.requests[0].model == "chosen-model"
