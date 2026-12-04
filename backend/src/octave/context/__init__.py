"""Context Manager service layer (issues #34, #35).

Archives completed agent runs into the vault for future linked runs to
query, and injects standing vault context (preferences / skills / prompts)
per agent at session start. Imports ``octave.db`` + ``octave.inference``
only — never ``octave.agent`` (design spec 2026-09-30, Decision 9).
"""

from octave.context.archiver import ArchiveReport, ContextArchiver
from octave.context.brackets import TurnBracket, reconstruct_turns
from octave.context.budget import bundle_tokens, estimate_tokens, resolve_budget
from octave.context.errors import (
    AgentNotFound,
    ContextBudgetExceededError,
    ModelBindingNotResolved,
    ParticipantNotFound,
    SessionNotFound,
)
from octave.context.injection import ContextBundle, ContextInjector, InjectedItem
from octave.context.tool_availability import (
    ToolAvailabilityPlan,
    ToolKey,
    compute_tool_availability,
)

__all__ = [
    "AgentNotFound",
    "ArchiveReport",
    "ContextArchiver",
    "ContextBudgetExceededError",
    "ContextBundle",
    "ContextInjector",
    "InjectedItem",
    "ModelBindingNotResolved",
    "ParticipantNotFound",
    "SessionNotFound",
    "ToolAvailabilityPlan",
    "ToolKey",
    "TurnBracket",
    "bundle_tokens",
    "compute_tool_availability",
    "estimate_tokens",
    "reconstruct_turns",
    "resolve_budget",
]
