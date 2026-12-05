"""Agent assignments HTTP surface (issue #184).

GET readable by any authenticated user; PATCH owner-only (spec D2 — agent
definitions are shared instance-wide infrastructure, mirroring the
inference-settings posture). PATCH is a true partial update: only keys
present in the body merge into the stored JSON (model_fields_set); value
rules (tag regex, positive budget) fail loud as 422 on the request model;
the store re-validates the merged shape. Edits apply from the next turn
(#182 D12) — no locking, last-write-wins (spec D6).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.db.agent_store import AgentDefinitionStore
from octave.db.deps import get_db_session
from octave.db.errors import AgentAssignmentsInvalidError, AgentNotFoundError
from octave.db.models import User
from octave.db.types import AgentAssignments
from octave.mcp.tagging import TAG_NAME_PATTERN

__all__ = ["router"]

router = APIRouter(prefix="/agents", tags=["agents"])

_ASSIGNMENTS_ADAPTER: TypeAdapter[AgentAssignments] = TypeAdapter(AgentAssignments)


class AgentResponse(BaseModel):
    id: str
    name: str
    status: str
    assignments: AgentAssignments


class PatchAgentAssignments(BaseModel):
    """Partial assignments patch. Optional fields: presence in the request
    body (model_fields_set) selects merge keys. extra=ignore: unknown keys
    are dropped, never merged (spec §2)."""

    model_config = {"extra": "ignore"}

    prompt: str | None = None
    skills: list[str] | None = None
    preference_tags: list[str] | None = None
    tags: list[str] | None = None
    preference_names: list[str] | None = None
    token_budget: int | None = Field(default=None, ge=1)
    tools_default_searchable: bool | None = None

    @field_validator("tags")
    @classmethod
    def _tags_match_pattern(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return value
        for tag in value:
            if not TAG_NAME_PATTERN.match(tag):
                raise ValueError(
                    f"invalid tag {tag!r}: must match {TAG_NAME_PATTERN.pattern}"
                )
        return value


def _assignments_of(raw: dict[str, Any]) -> AgentAssignments:
    """Lenient read for GET (spec D9): corrupt stored JSON -> defaults."""
    try:
        return _ASSIGNMENTS_ADAPTER.validate_python(raw)
    except ValidationError:
        return AgentAssignments()


@router.get("/{agent_id}")
async def get_agent(
    agent_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> AgentResponse:
    row = await AgentDefinitionStore(session).get(agent_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return AgentResponse(
        id=row.id,
        name=row.name,
        status=row.status,
        assignments=_assignments_of(row.assignments),
    )


@router.patch("/{agent_id}")
async def patch_agent_assignments(
    agent_id: str,
    body: PatchAgentAssignments,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> AgentResponse:
    patch: dict[str, Any] = body.model_dump(exclude_unset=True)
    try:
        row = await AgentDefinitionStore(session).update_assignments(agent_id, patch)
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Agent not found") from exc
    except AgentAssignmentsInvalidError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await session.commit()
    return AgentResponse(
        id=row.id,
        name=row.name,
        status=row.status,
        assignments=_assignments_of(row.assignments),
    )
