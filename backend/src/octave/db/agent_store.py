"""Agent definition writes (issues #184/#187).

The only writer for ``agents`` definition rows (create / assignments+binding
update / delete). VaultStore convention: constructed with the caller's
AsyncSession, never commits — routes own transaction boundaries.
``octave.agent.registry`` stays the read view.
"""

import uuid
from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from octave.db.errors import AgentAssignmentsInvalidError, AgentNotFoundError
from octave.db.models import Agent
from octave.db.types import AgentAssignments, ModelBinding

__all__ = ["AgentDefinitionStore"]

_ASSIGNMENTS_ADAPTER: TypeAdapter[AgentAssignments] = TypeAdapter(AgentAssignments)
_BINDING_ADAPTER: TypeAdapter[ModelBinding] = TypeAdapter(ModelBinding)


DEFAULT_AGENT_ID = "octave-default"
"""Built-in definition; routes re-export it. The pi runtime reads its
``assignments.prompt`` for SYSTEM.md."""


class AgentDefinitionStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, agent_id: str) -> Agent | None:
        return await self._session.get(Agent, agent_id)

    async def ensure_default(self) -> None:
        """Create the built-in ``octave-default`` definition if missing.

        The Agents UI's System-prompt field lives on this row, and the pi
        runtime renders it to ``<home>/SYSTEM.md``. Lazy-ensured on list
        (same posture as the inference-config default row) so a fresh
        install grows it the first time anyone opens the page; never
        clobbers an existing row. Caller commits."""
        if await self._session.get(Agent, DEFAULT_AGENT_ID) is None:
            self._session.add(
                Agent(id=DEFAULT_AGENT_ID, name="Octave", assignments={})
            )
            await self._session.flush()

    async def list_all(self) -> list[Agent]:
        """Every definition, name-ordered (issue #187 GET /api/agents)."""
        stmt = select(Agent).order_by(Agent.name, Agent.id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def create(
        self,
        *,
        name: str,
        model_binding: ModelBinding,
        assignments: AgentAssignments | None = None,
    ) -> Agent:
        """Insert one definition with a uuid4-hex id. The binding shape is
        validated here (write-time gate; tag *resolution* stays at turn
        start). Raises AgentAssignmentsInvalidError on a malformed
        assignments model. Never commits."""
        try:
            binding_dict = _BINDING_ADAPTER.validate_python(
                model_binding
            ).model_dump()
        except ValidationError as exc:
            raise AgentAssignmentsInvalidError(f"invalid model binding: {exc}") from exc
        agent = Agent(
            id=uuid.uuid4().hex,
            name=name,
            model_binding=binding_dict,
            # Defaults are never materialised into the row (D9 posture).
            assignments=assignments.model_dump() if assignments else {},
        )
        self._session.add(agent)
        await self._session.flush()
        return agent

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

    async def update_definition(
        self,
        agent_id: str,
        *,
        name: str | None = None,
        model_binding: ModelBinding | None = None,
    ) -> Agent:
        """Merge name/binding edits onto one definition (issue #187 PATCH).
        Presence-based (``None`` = leave untouched). Binding shape is
        re-validated. Raises AgentNotFoundError /
        AgentAssignmentsInvalidError; never commits."""
        agent = await self._session.get(Agent, agent_id)
        if agent is None:
            raise AgentNotFoundError(agent_id)
        if model_binding is not None:
            try:
                agent.model_binding = _BINDING_ADAPTER.validate_python(
                    model_binding
                ).model_dump()
            except ValidationError as exc:
                raise AgentAssignmentsInvalidError(
                    f"invalid model binding: {exc}"
                ) from exc
        if name is not None:
            agent.name = name
        await self._session.flush()
        return agent

    async def delete(self, agent_id: str) -> None:
        """Hard delete of one definition row. Referential safety is the
        route's problem (409 when serving sessions — the instances FK is
        RESTRICT); this deletes and flushes. Raises AgentNotFoundError."""
        agent = await self._session.get(Agent, agent_id)
        if agent is None:
            raise AgentNotFoundError(agent_id)
        await self._session.delete(agent)
        await self._session.flush()


def _lenient_dict(raw: Any) -> dict[str, Any]:
    """Stored assignments as a plain dict; corrupt shape -> empty (D9)."""
    try:
        _ASSIGNMENTS_ADAPTER.validate_python(raw)
    except ValidationError:
        return {}
    return dict(raw) if isinstance(raw, dict) else {}


async def model_for_tags(
    session: "AsyncSession", tags: "Sequence[str]"
) -> str | None:
    """Production tag lookup for :func:`octave.db.binding.resolve_binding`:
    AND-match over ``InferenceConfig.model_tags`` ({model_id: [tags]}),
    deterministic lexicographically-first qualifier (TagModelBinding
    contract). None = nothing qualifies (caller fails loud per binding
    semantics)."""
    from collections.abc import Sequence  # noqa: F811 (typing convenience)

    from octave.db.models.inference import InferenceConfig

    row = await session.get(InferenceConfig, "default")
    tag_map = (row.model_tags if row is not None else None) or {}
    need = set(tags)
    qualifiers = sorted(
        model_id
        for model_id, model_tags in tag_map.items()
        if need <= set(model_tags or [])
    )
    return qualifiers[0] if qualifiers else None
