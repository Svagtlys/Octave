"""Agent definitions HTTP surface (issue #187).

GET readable by any authenticated user (members see the picker and the
roster); POST/PATCH/DELETE owner-only (spec D5 — agent definitions are
shared instance-wide infrastructure, mirroring the inference-settings
posture). ``model_tag`` writes are validated against the ``ModelTagStore``
registry (spec D3): unknown tag -> 422; the stored binding is always a
``TagModelBinding``. PATCH merges assignments per #184 (explicit null
clears, corrupt self-heal) plus ``name``/``model_tag`` edits. DELETE is
gated 409 when the agent serves sessions or is ``octave-default`` (spec
D4). Edits apply from the next turn (D6): no locking, last-write-wins.

Plane note: this route imports ``ModelTagStore`` (inference plane) —
allowed; ``octave.db`` imports neither plane.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from octave.agent.composition import DEFAULT_AGENT_ID
from octave.auth.deps import get_current_user, require_owner
from octave.db.agent_store import AgentDefinitionStore
from octave.db.deps import get_db_session
from octave.db.errors import AgentAssignmentsInvalidError, AgentNotFoundError
from octave.db.models import AgentInstance, User
from octave.db.types import AgentAssignments, TagModelBinding
from octave.inference.tagging import ModelTagStore
from octave.mcp.tagging import TAG_NAME_PATTERN

from octave.context import compute_tool_availability
from octave.mcp.config_store import McpConfigStore
from octave.mcp.deps import get_tool_registry
from octave.mcp.manager import ServerState
from octave.mcp.registry import ToolRegistry
from octave.mcp.tagging import ToolTagFilter, ToolTagStore

__all__ = ["router"]

router = APIRouter(prefix="/agents", tags=["agents"])

_ASSIGNMENTS_ADAPTER: TypeAdapter[AgentAssignments] = TypeAdapter(AgentAssignments)


class AgentResponse(BaseModel):
    id: str
    name: str
    status: str
    model_binding: dict[str, Any] | None
    assignments: AgentAssignments


class AgentListResponse(BaseModel):
    items: list[AgentResponse]


def _validate_tag_list(value: list[str] | None) -> list[str] | None:
    if value is None:
        return value
    for tag in value:
        if not TAG_NAME_PATTERN.match(tag):
            raise ValueError(
                f"invalid tag {tag!r}: must match {TAG_NAME_PATTERN.pattern}"
            )
    return value


class CreateAgentRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    model_tags: list[str] = Field(min_length=1)

    @field_validator("model_tags")
    @classmethod
    def _model_tag_shape(cls, value: list[str]) -> list[str]:
        return _validate_tag_list(value) or value


class PatchAgentRequest(BaseModel):
    """Partial definition patch. Optional fields: presence in the request
    body (model_fields_set) selects merge keys. extra=ignore: unknown keys
    are dropped, never merged (spec §2). Every editable key must be listed
    here or it silently can't be sent (#184 gotcha)."""

    model_config = {"extra": "ignore"}

    name: str | None = Field(default=None, min_length=1, max_length=64)
    model_tags: list[str] | None = None
    prompt: str | None = None
    skills: list[str] | None = None
    preference_tags: list[str] | None = None
    tags: list[str] | None = None
    preference_names: list[str] | None = None
    token_budget: int | None = Field(default=None, ge=1)
    tools_default_searchable: bool | None = None

    @field_validator("model_tags")
    @classmethod
    def _model_tags_shape(cls, value: list[str] | None) -> list[str] | None:
        return _validate_tag_list(value)

    @field_validator("tags", "preference_tags")
    @classmethod
    def _tags_match_pattern(cls, value: list[str] | None) -> list[str] | None:
        return _validate_tag_list(value)


def _assignments_of(raw: dict[str, Any]) -> AgentAssignments:
    """Lenient read for GET (spec D9): corrupt stored JSON -> defaults."""
    try:
        return _ASSIGNMENTS_ADAPTER.validate_python(raw)
    except ValidationError:
        return AgentAssignments()


def _to_response(row: Any) -> AgentResponse:
    return AgentResponse(
        id=row.id,
        name=row.name,
        status=row.status,
        model_binding=row.model_binding,
        assignments=_assignments_of(row.assignments),
    )


async def _require_known_tags(session: AsyncSession, model_tags: list[str]) -> None:
    """Spec D3: every capability tag in the binding must exist in the
    tag-def registry; unknown -> 422."""
    for tag in model_tags:
        if await ModelTagStore(session).get_tag_def(tag) is None:
            raise HTTPException(status_code=422, detail=f"unknown model tag {tag!r}")


@router.get("")
async def list_agents(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> AgentListResponse:
    """Every definition (management page + chat picker), name-ordered."""
    rows = await AgentDefinitionStore(session).list_all()
    return AgentListResponse(items=[_to_response(row) for row in rows])


@router.get("/{agent_id}")
async def get_agent(
    agent_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> AgentResponse:
    row = await AgentDefinitionStore(session).get(agent_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return _to_response(row)


@router.post("", status_code=201)
async def create_agent(
    body: CreateAgentRequest,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> AgentResponse:
    """Create one definition bound to capability tags (spec D3): stored as
    ``TagModelBinding(kind="tag", tags=[…])`` resolved at turn start."""
    await _require_known_tags(session, body.model_tags)
    row = await AgentDefinitionStore(session).create(
        name=body.name,
        model_binding=TagModelBinding(kind="tag", tags=body.model_tags),
    )
    await session.commit()
    return _to_response(row)


@router.patch("/{agent_id}")
async def patch_agent(
    agent_id: str,
    body: PatchAgentRequest,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> AgentResponse:
    """Partial update: definition fields + assignments merge (see module
    docstring). Applies from the next turn (D6)."""
    fields = body.model_fields_set
    assignments_patch: dict[str, Any] = {
        key: value
        for key, value in body.model_dump(exclude_unset=True).items()
        if key not in {"name", "model_tags"}
    }
    model_tags = body.model_tags
    if "model_tags" in fields:
        if not model_tags:
            raise HTTPException(
                status_code=422, detail="model_tags cannot be null or empty"
            )
        await _require_known_tags(session, model_tags)
    store = AgentDefinitionStore(session)
    try:
        binding = (
            TagModelBinding(kind="tag", tags=model_tags) if model_tags else None
        )
        if fields - {"name", "model_tags"}:
            await store.update_assignments(agent_id, assignments_patch)
        row = await store.update_definition(
            agent_id, name=body.name, model_binding=binding
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Agent not found") from exc
    except AgentAssignmentsInvalidError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await session.commit()
    return _to_response(row)


@router.delete("/{agent_id}", status_code=204)
async def delete_agent(
    agent_id: str,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Hard delete one definition. 409 for ``octave-default`` (fallback
    infrastructure, D4) and while any instance serves a session (the
    instances FK is RESTRICT — this gate is the app-level door). 204
    otherwise; sessions' ``agent_id`` clears via SET NULL."""
    if agent_id == DEFAULT_AGENT_ID:
        raise HTTPException(
            status_code=409, detail="the built-in agent cannot be deleted"
        )
    serving = await session.scalar(
        select(AgentInstance.id).where(AgentInstance.agent_id == agent_id).limit(1)
    )
    if serving is not None:
        raise HTTPException(status_code=409, detail="agent is serving sessions")
    try:
        await AgentDefinitionStore(session).delete(agent_id)
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Agent not found") from exc
    await session.commit()
    return Response(status_code=204)


# -- Availability tier view (issue #185, ADR 0003) ------------------------------


class AvailabilityToolView(BaseModel):
    name: str
    description: str | None
    tags: list[str]
    tier: Literal["injected", "searchable"]


class ServerAvailabilityView(BaseModel):
    server_id: str
    server_name: str
    state: ServerState
    tools: list[AvailabilityToolView]


class ToolAvailabilityResponse(BaseModel):
    agent_id: str
    agent_name: str
    agent_tags: list[str]
    tools_default_searchable: bool
    counts: dict[str, int]
    servers: list[ServerAvailabilityView]
    disconnected_servers: list[str]


@router.get("/{agent_id}/tool-availability")
async def get_agent_tool_availability(
    agent_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
) -> ToolAvailabilityResponse:
    """Per-agent availability tiers over the MCP fleet (issue #185). Reading
    is visibility (spec D3): any authenticated user. Registered servers only;
    enabled-but-unregistered rows are named in ``disconnected_servers`` (D6).
    Native meta-tools are exempt from tiers (ADR 0003) and never appear."""
    row = await AgentDefinitionStore(session).get(agent_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    assignments = _assignments_of(row.assignments)
    tagged = await ToolTagFilter(
        registry=registry, store=ToolTagStore(session)
    ).tagged_inventory()
    tool_tags = {
        (t.server_id, t.tool.name): t.tags for srv in tagged for t in srv.tools
    }
    plan = compute_tool_availability(
        agent_tags=frozenset(assignments.effective_tags),
        default_searchable=assignments.tools_default_searchable,
        tool_tags=tool_tags,
    )
    servers = [
        ServerAvailabilityView(
            server_id=srv.inventory.server_id,
            server_name=srv.inventory.server_name,
            state=srv.inventory.state,
            tools=sorted(
                [
                    AvailabilityToolView(
                        name=t.tool.name,
                        description=t.tool.description,
                        tags=sorted(t.tags),
                        tier="injected"
                        if (t.server_id, t.tool.name) in plan.injected
                        else "searchable",
                    )
                    for t in srv.tools
                ],
                key=lambda view: view.name,
            ),
        )
        for srv in tagged
    ]
    registered_ids = {srv.server_id for srv in servers}
    disconnected = [
        r.name
        for r in await McpConfigStore(session).list_rows(enabled_only=True)
        if r.id not in registered_ids
    ]
    return ToolAvailabilityResponse(
        agent_id=row.id,
        agent_name=row.name,
        agent_tags=assignments.effective_tags,
        tools_default_searchable=assignments.tools_default_searchable,
        counts={
            "injected": len(plan.injected),
            "searchable": len(plan.searchable),
        },
        servers=servers,
        disconnected_servers=disconnected,
    )
