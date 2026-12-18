"""Surviving composition helpers (pi runtime swap, ADR 0004).

The request-flow composition root (decider/router/turn_runner/streaming)
was deleted with the in-house loop — pi owns the agent loop now. What
remains here is the one live consumer that never belonged to the loop:
session summaries, which generate text through the inference adapter on
the web tier's behalf (routes/summaries). It retires with the settings
rewrite when summaries move onto pi-authored turns (Phase 5).
"""

from collections.abc import Awaitable, Callable, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from octave.agent.errors import ModelBindingError
from octave.agent.summaries import SessionSummarizer
from octave.db.adapter import DbAdapter
from octave.db.types import ExplicitModelBinding
from octave.inference.adapter import InferenceAdapter
from octave.inference.tagging import ModelTagStore

__all__ = ["DEFAULT_AGENT_ID", "DEFAULT_AGENT_NAME", "build_session_summarizer"]

DEFAULT_AGENT_ID = "octave-default"
"""Well-known id of the built-in assistant definition (kept so the agents
UI can guard it; the runtime no longer spawns it)."""

DEFAULT_AGENT_NAME = "Octave"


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
    attempt. The empty model string falls through to the adapter's own
    default at request time.
    """
    if tag_lookup is None:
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
