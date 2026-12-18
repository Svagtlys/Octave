"""Agent plane — survivors of the pi runtime swap (ADR 0004).

The in-house agent loop (ToolLoop/MessageRouter/decider/turn runners/
streaming/meta-tools/mcp executor) is DELETED: pi owns the agent loop,
tool execution and MCP client. What remains serves the web tier until
its own retirement milestones: session summaries (``summaries`` +
``service``), the agents-table registry the admin UI reads (``registry``),
instance lifecycle helpers (``instances``, dropped with the
``agent_instances`` table), and the shared error vocabulary (``errors``).
"""

from octave.agent.errors import (
    AgentError,
    AgentNotFoundError,
    AgentPausedError,
    DeciderChoiceError,
    InstanceExistsError,
    InstanceNotFoundError,
    InvalidTransitionError,
    ModelBindingError,
    NotAMemberError,
    RoutingError,
    SessionNotFoundError,
    SummaryError,
    TerminalSessionError,
    ToolLoopLimitError,
    TurnInProgressError,
)
from octave.agent.instances import AgentInstanceManager, ResolvedModel, resolve_model
from octave.agent.registry import AgentRegistry, RunningAgent
from octave.agent.service import DEFAULT_AGENT_ID, build_session_summarizer
from octave.agent.summaries import (
    HeadTailDigest,
    SessionSummarizer,
    SessionSummary,
    SummaryContext,
    TranscriptDigest,
)
from octave.agent.types import ToolOutcome, ToolTurn
from octave.tools.errors import ToolError

__all__ = [
    "AgentError",
    "AgentInstanceManager",
    "AgentNotFoundError",
    "AgentPausedError",
    "AgentRegistry",
    "DEFAULT_AGENT_ID",
    "DeciderChoiceError",
    "HeadTailDigest",
    "InstanceExistsError",
    "InstanceNotFoundError",
    "InvalidTransitionError",
    "ModelBindingError",
    "NotAMemberError",
    "ResolvedModel",
    "RoutingError",
    "RunningAgent",
    "SessionNotFoundError",
    "SessionSummarizer",
    "SessionSummary",
    "SummaryContext",
    "SummaryError",
    "TerminalSessionError",
    "ToolError",
    "ToolLoopLimitError",
    "ToolOutcome",
    "ToolTurn",
    "TranscriptDigest",
    "TurnInProgressError",
    "build_session_summarizer",
    "resolve_model",
]
