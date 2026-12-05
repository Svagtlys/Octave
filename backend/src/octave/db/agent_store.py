"""Agent definition writes (issue #184).

The only writer for ``agents.assignments``. VaultStore convention:
constructed with the caller's AsyncSession, never commits — routes own
transaction boundaries. ``octave.agent.registry`` stays the read view.
"""

from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from octave.db.errors import AgentAssignmentsInvalidError, AgentNotFoundError
from octave.db.models import Agent
from octave.db.types import AgentAssignments

__all__ = ["AgentDefinitionStore"]

_ASSIGNMENTS_ADAPTER: TypeAdapter[AgentAssignments] = TypeAdapter(AgentAssignments)


class AgentDefinitionStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, agent_id: str) -> Agent | None:
        return await self._session.get(Agent, agent_id)

    async def update_assignments(self, agent_id: str, patch: dict[str, Any]) -> Agent:
        """Merge ``patch`` keys into stored assignments and write back.

        Only keys actually present (stored + patched) are written — defaults
        are never materialised into the row. Stored JSON that fails
        validation is treated as empty (the lenient-read posture, spec D9 —
        self-heals on first valid write). Validation runs on the MERGED dict
        so a partial patch cannot corrupt sibling keys. Raises
        AgentNotFoundError / AgentAssignmentsInvalidError; never commits.
        """
        agent = await self._session.get(Agent, agent_id)
        if agent is None:
            raise AgentNotFoundError(agent_id)
        base = _lenient_dict(agent.assignments)
        merged = {**base, **patch}
        try:
            _ASSIGNMENTS_ADAPTER.validate_python(merged)
        except ValidationError as exc:
            raise AgentAssignmentsInvalidError(str(exc)) from exc
        agent.assignments = merged
        flag_modified(agent, "assignments")
        await self._session.flush()
        return agent


def _lenient_dict(raw: Any) -> dict[str, Any]:
    """Stored assignments as a plain dict; corrupt shape -> empty (D9)."""
    try:
        _ASSIGNMENTS_ADAPTER.validate_python(raw)
    except ValidationError:
        return {}
    return dict(raw) if isinstance(raw, dict) else {}
