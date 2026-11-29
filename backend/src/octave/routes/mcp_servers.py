"""MCP fleet HTTP surface (issue #172).

POST /servers/sync reconciles the persisted config to the live fleet.
Owner-only (instance-wide infra, the inference-settings precedent).
Read-only DB access: sync applies what is already persisted; row writes
belong to the future CRUD endpoints (#48).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import require_owner
from octave.db.deps import get_db_session
from octave.db.models import User
from octave.mcp.config_store import McpConfigStore
from octave.mcp.deps import get_mcp_sync
from octave.mcp.sync import FleetSynchronizer

__all__ = ["router"]

router = APIRouter(prefix="/mcp", tags=["mcp"])


class SyncResponse(BaseModel):
    started: list[str]
    stopped: list[str]
    replaced: list[str]
    renamed: list[str]
    unchanged: list[str]
    skipped: list[str]
    failed: list[str]


@router.post("/servers/sync")
async def sync_servers(
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sync: Annotated[FleetSynchronizer, Depends(get_mcp_sync)],
) -> SyncResponse:
    """Apply persisted MCP server config to the live fleet, no restart."""
    rows = await McpConfigStore(session).list_rows()
    report = await sync.sync_rows(rows)
    return SyncResponse(
        started=list(report.started),
        stopped=list(report.stopped),
        replaced=list(report.replaced),
        renamed=list(report.renamed),
        unchanged=list(report.unchanged),
        skipped=list(report.skipped),
        failed=list(report.failed),
    )
