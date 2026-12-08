"""Composition root for the request flow (issue #60).

Pure wiring: callers resolve the seams (app.state in production, fakes in
tests) and own the session/transaction. Mirrors the ToolExecutor /
McpToolExecutor split: the router learns nothing about inference or MCP.
"""

from collections.abc import Awaitable, Callable, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from octave.agent.decider import LlmTurnDecider
from octave.agent.errors import ModelBindingError
from octave.agent.instances import AgentInstanceManager
from octave.agent.registry import AgentRegistry
from octave.agent.router import MessageRouter
from octave.agent.streaming import StreamSink
from octave.agent.summaries import SessionSummarizer
from octave.agent.turn_runner import DefaultTurnRunner
from octave.db.adapter import DbAdapter
from octave.db.models import Agent, AgentInstance
from octave.db.types import AgentStatus, ExplicitModelBinding
from octave.inference.adapter import InferenceAdapter
from octave.inference.tagging import ModelTagStore
from octave.mcp import ToolRegistry

__all__ = [
    "DEFAULT_AGENT_ID",
    "build_message_router",
    "build_session_summarizer",
    "ensure_default_agent",
]

DEFAULT_AGENT_ID = "octave-default"
"""Well-known id of the built-in assistant definition. The chat flow needs
at least one roster candidate per session; without a default agent,
``MessageRouter.deliver`` awaits the human forever and the chat looks dead
(model configured in Settings, yet no reply ever arrives)."""

DEFAULT_AGENT_NAME = "Octave"


async def ensure_default_agent(
    session: AsyncSession,
    *,
    adapter_name: str,
    model: str | None,
    session_id: str,
) -> None:
    """Guarantee the default Octave agent is spawned into ``session_id``.

    The definition is created on first use and its binding is kept in sync
    with the live engine config, so saving inference settings (hot-swap)
    immediately makes chat work without any agent management UI. A paused
    default definition is respected: no spawn, the session awaits its human.
    Never commits (caller-owned transaction convention).
    """
    binding = ExplicitModelBinding(
        kind="explicit", adapter=adapter_name, model=model or ""
    ).model_dump()
    agent = await session.get(Agent, DEFAULT_AGENT_ID)
    if agent is None:
        session.add(
            Agent(
                id=DEFAULT_AGENT_ID,
                name=DEFAULT_AGENT_NAME,
                model_binding=binding,
            )
        )
        await session.flush()
    else:
        if agent.status != str(AgentStatus.ACTIVE):
            return
        # Only engine-default (explicit) bindings follow the live config — a
        # tag binding is an owner's deliberate choice (issue #187: editing the
        # built-in agent's model tag must survive new chats).
        if (
            agent.model_binding is None
            or agent.model_binding.get("kind") == "explicit"
        ) and agent.model_binding != binding:
            # Engine config drifted (adapter swap / model change): follow it.
            agent.model_binding = binding
            await session.flush()
    # Fallback semantics: a session that already has any agent instance
    # owns its own roster — the default never joins it (multi-agent
    # orchestration stays explicit).
    existing = await session.execute(
        select(AgentInstance.id).where(AgentInstance.session_id == session_id)
    )
    if existing.first() is None:
        await AgentInstanceManager(session).spawn(
            agent_id=DEFAULT_AGENT_ID, session_id=session_id
        )


def build_message_router(
    session: AsyncSession,
    *,
    adapter: InferenceAdapter,
    tool_registry: ToolRegistry,
    adapter_name: str | None = None,
    tag_lookup: Callable[[Sequence[str]], Awaitable[str | None]] | None = None,
    max_agent_turns: int = 4,
    stream_sink: StreamSink | None = None,
) -> MessageRouter:
    """Assemble decider + manager + registry + runner into the driver.
    The sink reaches the runner only — decider tokens never stream (#45)."""
    if tag_lookup is None:
        # Issue #14: the production default — tag bindings resolve against
        # the stored registry. Callers may still inject their own lookup
        # (tests pass fakes).
        tag_lookup = ModelTagStore(session).resolve_models
    return MessageRouter(
        session=session,
        manager=AgentInstanceManager(session),
        registry=AgentRegistry(session),
        decider=LlmTurnDecider(adapter=adapter),
        turn_runner=DefaultTurnRunner(
            session,
            adapter=adapter,
            registry=tool_registry,
            adapter_name=adapter_name,
            tag_lookup=tag_lookup,
            stream_sink=stream_sink,
        ),
        max_agent_turns=max_agent_turns,
    )


def build_session_summarizer(
    session: AsyncSession,
    *,
    db_adapter: DbAdapter,
    adapter: InferenceAdapter | None = None,
    adapter_name: str | None = None,
    tag_lookup: Callable[[Sequence[str]], Awaitable[str | None]] | None = None,
) -> SessionSummarizer:
    """Wire the summarizer to the single configured inference adapter.

    ``adapter=None`` keeps the read paths (peek) usable when inference is
    unconfigured; ``adapter_for`` then fails loud on any generation
    attempt, mirroring DefaultTurnRunner's binding guard. The empty model
    string falls through to the adapter's own default at request time.
    """
    if tag_lookup is None:
        # Issue #14: the production default — tag bindings resolve against
        # the stored registry. Callers may still inject their own lookup
        # (tests pass fakes).
        tag_lookup = ModelTagStore(session).resolve_models
    name = adapter_name or "openai"
    binding = ExplicitModelBinding(
        kind="explicit",
        adapter=name,
        model=(adapter.config.default_model if adapter else "") or "",
    )

    def adapter_for(requested: str | None) -> InferenceAdapter:
        if adapter is None or requested != name:
            raise ModelBindingError(
                f"summary binding requests adapter {requested!r} but only "
                f"{name!r} is configured"
            )
        return adapter

    return SessionSummarizer(
        session=session,
        db_adapter=db_adapter,
        binding=binding,
        adapter_for=adapter_for,
        tag_lookup=tag_lookup,
    )
