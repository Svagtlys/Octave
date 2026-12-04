"""Derived tool availability policy (issue #182, ADR 0003).

Pure classifier: tags in, tier plan out. The context plane may import neither
``octave.agent`` nor ``octave.mcp`` (tests/context/test_package.py), so this
module speaks stdlib types only; the agent plane adapts its ``TaggedTool``
join into the plain mapping below.

Rule (ADR 0003, verbatim): a *tagged* tool is injected iff the agent carries
any of its tags, else searchable; *untagged* tools are injected unless the
agent's ``tools_default_searchable`` flag flips that default.
"""

from collections.abc import Mapping
from dataclasses import dataclass

__all__ = ["ToolAvailabilityPlan", "ToolKey", "compute_tool_availability"]


ToolKey = tuple[str, str]
"""(server_id, tool_name) — the registry addressing key."""


@dataclass(frozen=True)
class ToolAvailabilityPlan:
    """Per-agent-per-turn tier assignment. Every key lands in exactly one."""

    injected: frozenset[ToolKey]
    """Schemas go into the model request."""

    searchable: frozenset[ToolKey]
    """Absent from the request; reachable via search_tools/call_tool."""


def compute_tool_availability(
    *,
    agent_tags: frozenset[str],
    default_searchable: bool,
    tool_tags: Mapping[ToolKey, frozenset[str]],
) -> ToolAvailabilityPlan:
    """Two-tier split per ADR 0003. Pure and deterministic.

    ``tool_tags`` maps every discovered tool to its tag set (empty = untagged).
    Tag comparison is exact intersection: tool tags are validated lowercase
    snake_case at write time (mcp/tagging.py TAG_NAME_PATTERN) and
    ``AgentAssignments.effective_tags`` is case-folded (#34).
    """
    injected: set[ToolKey] = set()
    searchable: set[ToolKey] = set()
    for key, tags in tool_tags.items():
        if tags:
            (injected if tags & agent_tags else searchable).add(key)
        elif default_searchable:
            searchable.add(key)
        else:
            injected.add(key)
    return ToolAvailabilityPlan(
        injected=frozenset(injected), searchable=frozenset(searchable)
    )
