"""MCP fleet HTTP surface (issue #172).

POST /servers/sync reconciles the persisted config to the live fleet.
Owner-only (instance-wide infra, the inference-settings precedent).
Read-only DB access: sync applies what is already persisted; row writes
belong to the future CRUD endpoints (#48).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.db.deps import get_db_session
from octave.db.models import McpServer, User
from octave.mcp.config_store import McpConfigStore
from octave.mcp.deps import get_mcp_manager, get_mcp_sync
from octave.mcp.manager import McpServerManager, ServerState, ServerStatus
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


class McpServerView(BaseModel):
    """One row of the list view. Explicit model = secret-redaction boundary:
    env/headers/command/url are structurally incapable of leaking (ADR 0002).
    ``last_error`` is already redacted (Octave exception messages)."""

    id: str
    name: str
    transport: Literal["stdio", "http"]
    enabled: bool
    state: Literal[
        "disabled", "stopped", "starting", "connected", "restarting", "crashed"
    ]
    last_error: str | None


class McpServerListResponse(BaseModel):
    servers: list[McpServerView]


def _merge_server_views(
    rows: Sequence[McpServer], statuses: Sequence[ServerStatus]
) -> list[McpServerView]:
    """Config rows drive the list; the fleet supplies live state.

    Derivation (spec §1, first match wins): disabled → "disabled"; enabled
    with no fleet entry → "stopped" (not yet synced); otherwise the
    manager's state passes through. Fleet-only ids (explicit ``configs=``
    boots without a row) are not listed — the DB is the source of truth.
    """
    by_id = {s.id: s for s in statuses}
    views: list[McpServerView] = []
    for row in rows:
        status = by_id.get(row.id)
        state: Literal["disabled"] | ServerState
        if not row.enabled:
            state = "disabled"
        elif status is None:
            state = "stopped"
        else:
            state = status.state
        views.append(
            McpServerView(
                id=row.id,
                name=row.name,
                transport=row.transport,  # type: ignore[arg-type]
                enabled=row.enabled,
                state=state,
                last_error=status.last_error if status else None,
            )
        )
    return views


@router.get("/servers")
async def list_servers(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    manager: Annotated[McpServerManager, Depends(get_mcp_manager)],
) -> McpServerListResponse:
    """Persisted rows merged with live fleet state (issue #47). Any
    authenticated user: reading is visibility, mutation (sync) is
    owner-only. Read-only — no commit."""
    rows = await McpConfigStore(session).list_rows()
    return McpServerListResponse(servers=_merge_server_views(rows, manager.status()))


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
