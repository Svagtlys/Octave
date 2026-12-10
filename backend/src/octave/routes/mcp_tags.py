"""MCP tool-tagging HTTP surface (PR #194).

Thin wrappers over the shipped octave.mcp.tagging services (issue #22):
tag-definition CRUD + per-tool assignment. No registry/manager/sync
dependency — tag routes never 503 on MCP state and never restart a server
(spec #22 D6 isolation: tag edits are invisible to sync diffing). Auth:
reads are visibility (any authenticated user), writes are owner-only —
mirrors the model-tag routes in settings_inference.py (#188).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.db.deps import get_db_session
from octave.db.models import User
from octave.mcp.errors import (
    McpTagInUse,
    McpTagInvalidName,
    McpTagNameTaken,
)
from octave.mcp.tagging import TAG_NAME_PATTERN, ToolTagStore

__all__ = ["router"]

router = APIRouter(prefix="/mcp", tags=["mcp"])


class ToolTagDefResponse(BaseModel):
    name: str
    description: str | None


class ToolTagRegistryResponse(BaseModel):
    tags: list[ToolTagDefResponse]


@router.get("/tags")
async def list_tool_tags(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ToolTagRegistryResponse:
    """The fleet-wide tag registry (name order). Any authenticated user."""
    defs = await ToolTagStore(session).list_tag_defs()
    return ToolTagRegistryResponse(
        tags=[
            ToolTagDefResponse(name=d.name, description=d.description) for d in defs
        ]
    )


class CreateToolTagRequest(BaseModel):
    name: str = Field(pattern=TAG_NAME_PATTERN)
    description: str | None = None


@router.post("/tags", status_code=201)
async def create_tool_tag(
    body: CreateToolTagRequest,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ToolTagDefResponse:
    """Register one tag. Pattern enforced by the request model (422 before
    the store); duplicate name is a 409."""
    try:
        row = await ToolTagStore(session).create_tag_def(
            name=body.name, description=body.description
        )
    except McpTagNameTaken as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except McpTagInvalidName as exc:  # defence in depth; pattern pre-validates
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await session.commit()
    return ToolTagDefResponse(name=row.name, description=row.description)


class UpdateToolTagRequest(BaseModel):
    description: str | None = None


@router.patch("/tags/{name}")
async def update_tool_tag(
    name: str,
    body: UpdateToolTagRequest,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ToolTagDefResponse:
    """Description-only edit (no rename — spec #22 D2). Absent name → 404."""
    row = await ToolTagStore(session).update_tag_def(name, description=body.description)
    if row is None:
        raise HTTPException(status_code=404, detail="tool tag not found")
    await session.commit()
    return ToolTagDefResponse(name=row.name, description=row.description)


@router.delete("/tags/{name}", status_code=204)
async def delete_tool_tag(
    name: str,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    force: bool = False,
) -> None:
    """Delete a definition. Referenced + no force → 409 with the offending
    ``server_ids`` (confirm-and-force flow, mirrors #188). Absent → 404.
    ``force`` strips assignments in the same transaction."""
    try:
        deleted = await ToolTagStore(session).delete_tag_def(name, force=force)
    except McpTagInUse as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "McpTagInUse",
                "detail": str(exc),
                "server_ids": list(exc.server_ids),
            },
        ) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="tool tag not found")
    await session.commit()
