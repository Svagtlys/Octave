"""MCP fleet HTTP surface (issue #172).

POST /servers/sync reconciles the persisted config to the live fleet.
Owner-only (instance-wide infra, the inference-settings precedent).
Read-only DB access: sync applies what is already persisted; row writes
belong to the future CRUD endpoints (#48).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.db.deps import get_db_session
from octave.db.models import McpServer, User
from octave.mcp.config import HttpConfig, ServerConfig, StdioConfig
from octave.mcp.config_store import McpConfigStore
from octave.mcp.deps import get_mcp_manager, get_mcp_sync, get_tool_registry
from octave.mcp.errors import McpConfigError, McpServerNameTaken
from octave.mcp.manager import McpServerManager, ServerState, ServerStatus
from octave.mcp.probe import probe_server
from octave.mcp.registry import ServerToolInventory, ToolRegistry
from octave.mcp.secrets import SecretMergeError, merge_secret_map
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


# --- CRUD + ephemeral test (issue #48) ---


class McpServerDetail(BaseModel):
    """Owner-only detail for the edit form. env/headers are key-visible /
    value-masked (values are None by construction — the redaction boundary
    extends the #47 posture: keys are metadata, values are secrets)."""

    id: str
    name: str
    enabled: bool
    transport: Literal["stdio", "http"]
    command: str | None = None
    args: list[str] | None = None
    env_keys: dict[str, None] | None = None
    url: str | None = None
    headers_keys: dict[str, None] | None = None


def _detail_from_row(row: McpServer) -> McpServerDetail:
    if row.transport == "stdio":
        return McpServerDetail(
            id=row.id,
            name=row.name,
            enabled=row.enabled,
            transport="stdio",
            command=row.command,
            args=list(row.args or []),
            env_keys={key: None for key in (row.env or {})},
        )
    return McpServerDetail(
        id=row.id,
        name=row.name,
        enabled=row.enabled,
        transport="http",
        url=row.url,
        headers_keys={key: None for key in (row.headers or {})},
    )


class McpServerCreateBody(BaseModel):
    name: str
    enabled: bool = True
    transport: Literal["stdio", "http"]
    command: str | None = None
    args: list[str] | None = None
    env: dict[str, str] | None = None
    url: str | None = None
    headers: dict[str, str] | None = None

    @model_validator(mode="after")
    def _coherent(self) -> McpServerCreateBody:
        if self.transport == "stdio" and not self.command:
            raise ValueError("stdio transport requires a non-empty command")
        if self.transport == "http" and not self.url:
            raise ValueError("http transport requires a non-empty url")
        return self


class McpServerUpdateBody(BaseModel):
    """Partial update. Plaintext fields replace stored values; env/headers
    carry per-key keep semantics (null = keep, absent = delete — spec §2)."""

    name: str | None = None
    enabled: bool | None = None
    transport: Literal["stdio", "http"] | None = None
    command: str | None = None
    args: list[str] | None = None
    env: dict[str, str | None] | None = None
    url: str | None = None
    headers: dict[str, str | None] | None = None


class McpToggleBody(BaseModel):
    enabled: bool


class McpTestBody(McpServerUpdateBody):
    """Form config + optional server_id (edit mode: blank secrets merge
    from the stored row before probing)."""

    server_id: str | None = None


class McpTestResponse(BaseModel):
    ok: bool
    tool_count: int | None
    error: str | None


def _merged_config(row: McpServer, body: McpServerUpdateBody) -> ServerConfig:
    """Resolve an update/test body against the stored row into a complete
    config. Same transport: omitted plaintext keeps stored values. Changed
    transport: the new transport's plaintext fields must be provided.
    Secret maps go through merge_secret_map (SecretMergeError -> 422)."""
    transport = body.transport or row.transport
    same = body.transport is None or body.transport == row.transport
    try:
        if transport == "stdio":
            command = body.command or (row.command if same else None)
            if not command:
                raise HTTPException(
                    status_code=422,
                    detail="stdio transport requires a non-empty command",
                )
            args = (
                body.args
                if body.args is not None
                else (list(row.args or []) if same else [])
            )
            env = merge_secret_map(dict(row.env or {}), body.env)
            return StdioConfig(command=command, args=args, env=env)
        url = body.url or (row.url if same else None)
        if not url:
            raise HTTPException(
                status_code=422, detail="http transport requires a non-empty url"
            )
        headers = merge_secret_map(dict(row.headers or {}), body.headers)
        return HttpConfig(url=url, headers=headers)
    except SecretMergeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _row_or_404(session: AsyncSession, server_id: str) -> McpServer:
    row = await session.get(McpServer, server_id)
    if row is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    return row


@router.get("/servers/{server_id}")
async def get_server(
    server_id: str,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> McpServerDetail:
    """Owner-only detail for the edit form (issue #48). Read-only."""
    return _detail_from_row(await _row_or_404(session, server_id))


@router.post("/servers", status_code=201)
async def create_server(
    body: McpServerCreateBody,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sync: Annotated[FleetSynchronizer, Depends(get_mcp_sync)],
) -> McpServerDetail:
    """Create + immediately reconcile this server in the live fleet."""
    if body.transport == "stdio":
        config: ServerConfig = StdioConfig(
            command=body.command or "",
            args=list(body.args or []),
            env=dict(body.env or {}),
        )
    else:
        config = HttpConfig(url=body.url or "", headers=dict(body.headers or {}))
    try:
        entry = await McpConfigStore(session).create(
            name=body.name, config=config, enabled=body.enabled
        )
    except McpServerNameTaken as exc:
        raise HTTPException(
            status_code=409,
            detail=f"a server named {body.name!r} already exists",
        ) from exc
    await session.commit()
    row = await _row_or_404(session, entry.id)
    try:
        await sync.apply_row(row)
    except Exception as exc:  # noqa: BLE001 — row committed; fleet failed
        raise HTTPException(
            status_code=502,
            detail="Saved, but the live fleet could not be updated",
        ) from exc
    return _detail_from_row(row)


@router.put("/servers/{server_id}")
async def update_server(
    server_id: str,
    body: McpServerUpdateBody,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sync: Annotated[FleetSynchronizer, Depends(get_mcp_sync)],
) -> McpServerDetail:
    """Full update with per-key secret merge (spec §2), then auto-apply."""
    row = await _row_or_404(session, server_id)
    config = _merged_config(row, body)
    try:
        entry = await McpConfigStore(session).update(
            server_id, name=body.name, config=config, enabled=body.enabled
        )
    except McpServerNameTaken as exc:
        raise HTTPException(
            status_code=409,
            detail=f"a server named {body.name!r} already exists",
        ) from exc
    if entry is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    await session.commit()
    row = await _row_or_404(session, server_id)
    try:
        await sync.apply_row(row)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail="Saved, but the live fleet could not be updated",
        ) from exc
    return _detail_from_row(row)


@router.patch("/servers/{server_id}")
async def toggle_server(
    server_id: str,
    body: McpToggleBody,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sync: Annotated[FleetSynchronizer, Depends(get_mcp_sync)],
) -> McpServerDetail:
    """Enable/disable + auto-apply (disable retires from the fleet)."""
    if not await McpConfigStore(session).set_enabled(server_id, body.enabled):
        raise HTTPException(status_code=404, detail="MCP server not found")
    await session.commit()
    row = await _row_or_404(session, server_id)
    try:
        await sync.apply_row(row)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail="Saved, but the live fleet could not be updated",
        ) from exc
    return _detail_from_row(row)


@router.delete("/servers/{server_id}", status_code=204)
async def delete_server(
    server_id: str,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sync: Annotated[FleetSynchronizer, Depends(get_mcp_sync)],
) -> None:
    """Remove the row + retire the fleet entry."""
    if not await McpConfigStore(session).delete(server_id):
        raise HTTPException(status_code=404, detail="MCP server not found")
    await session.commit()
    try:
        await sync.remove_row(server_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail="Deleted, but the live fleet could not be updated",
        ) from exc


@router.post("/servers/test")
async def test_server(
    body: McpTestBody,
    request: Request,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> McpTestResponse:
    """Ephemeral connect with the (unsaved) form config — never persists,
    never touches the fleet. With server_id, blank secret values keep the
    stored ones (merge, spec §3)."""
    if body.server_id is not None:
        config = _merged_config(await _row_or_404(session, body.server_id), body)
    elif body.transport == "http":
        if not body.url:
            raise HTTPException(
                status_code=422, detail="http transport requires a non-empty url"
            )
        config = HttpConfig(
            url=body.url,
            headers={k: v for k, v in (body.headers or {}).items() if v},
        )
    else:
        if not body.command:
            raise HTTPException(
                status_code=422,
                detail="stdio transport requires a non-empty command",
            )
        config = StdioConfig(
            command=body.command,
            args=list(body.args or []),
            env={k: v for k, v in (body.env or {}).items() if v},
        )
    manager = getattr(request.app.state, "mcp_manager", None)
    result = await probe_server(
        config, settings=manager.settings if manager is not None else None
    )
    return McpTestResponse(
        ok=result.ok, tool_count=result.tool_count, error=result.error
    )


# --- Tool explorer (issue #49) ---


class McpToolView(BaseModel):
    """One discovered tool. ``input_schema`` is the raw JSON Schema dict,
    forwarded untouched (Octave never interprets it)."""

    name: str
    description: str | None
    input_schema: dict[str, Any]


class McpServerToolsResponse(BaseModel):
    """One server's tool inventory for the explorer page. Header fields come
    from the row (source of truth); freshness from the registry. Config
    material is structurally absent — this is not a detail view."""

    server_id: str
    server_name: str
    transport: Literal["stdio", "http"]
    enabled: bool
    state: Literal[
        "disabled", "stopped", "starting", "connected", "restarting", "crashed"
    ]
    registered: bool
    fetched_at: datetime | None
    last_error: str | None
    tools: list[McpToolView]


def _derived_state(
    row: McpServer, inventory: ServerToolInventory | None
) -> Literal[
    "disabled", "stopped", "starting", "connected", "restarting", "crashed"
]:
    """Same derivation as _merge_server_views (spec §2.2): disabled wins, then
    enabled-but-unregistered is 'stopped', else the live/registered state."""
    if not row.enabled:
        return "disabled"
    if inventory is None:
        return "stopped"
    return inventory.state


def _tools_response(
    row: McpServer,
    *,
    registered: bool,
    inventory: ServerToolInventory | None,
) -> McpServerToolsResponse:
    return McpServerToolsResponse(
        server_id=row.id,
        server_name=row.name,
        transport=row.transport,  # type: ignore[arg-type]
        enabled=row.enabled,
        state=_derived_state(row, inventory),
        registered=registered,
        fetched_at=inventory.fetched_at if inventory else None,
        last_error=inventory.last_error if inventory else None,
        tools=(
            [
                McpToolView(
                    name=t.name,
                    description=t.description,
                    input_schema=t.input_schema,
                )
                for t in inventory.tools
            ]
            if inventory is not None
            else []
        ),
    )


@router.get("/servers/{server_id}/tools")
async def get_server_tools(
    server_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
) -> McpServerToolsResponse:
    """One server's cached tool inventory (issue #49). Any authenticated user:
    reading is visibility. Row is the 404 gate; a row the fleet hasn't
    registered reads as ``registered: false`` with an empty tool list."""
    row = await _row_or_404(session, server_id)
    try:
        inventory = await registry.inventory_for(server_id)
    except McpConfigError:
        return _tools_response(row, registered=False, inventory=None)
    return _tools_response(row, registered=True, inventory=inventory)


@router.post("/servers/{server_id}/tools/refresh")
async def refresh_server_tools(
    server_id: str,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
) -> McpServerToolsResponse:
    """Force re-discovery for one server (issue #49). Owner-only (it spends a
    tools/list round-trip against a live server). A server the fleet hasn't
    registered is a 409; a discovery I/O failure is NOT an error — refresh
    keeps last-known-good tools and records last_error, so the response is 200
    with last_error set."""
    row = await _row_or_404(session, server_id)
    try:
        await registry.refresh(server_id)
    except McpConfigError as exc:
        raise HTTPException(status_code=409, detail="server is not running") from exc
    inventory = await registry.inventory_for(server_id)
    return _tools_response(row, registered=True, inventory=inventory)


class FleetToolView(BaseModel):
    """One tool with its server identity for composer autocomplete (#113)."""

    server_id: str
    server_name: str
    state: Literal[
        "disabled", "stopped", "starting", "connected", "restarting", "crashed"
    ]
    name: str
    description: str | None
    input_schema: dict[str, Any]


class FleetToolsResponse(BaseModel):
    tools: list[FleetToolView]


@router.get("/tools")
async def list_fleet_tools(
    user: Annotated[User, Depends(get_current_user)],
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
) -> FleetToolsResponse:
    """Fleet-wide tool snapshot for the composer's `!` autocomplete (issue
    #113). Any authenticated user — reading is visibility, mirroring
    GET /servers/{id}/tools. Stale inventories refresh synchronously."""
    inventories = await registry.inventory()
    return FleetToolsResponse(
        tools=[
            FleetToolView(
                server_id=inv.server_id,
                server_name=inv.server_name,
                state=inv.state,
                name=tool.name,
                description=tool.description,
                input_schema=tool.input_schema,
            )
            for inv in inventories
            for tool in inv.tools
        ]
    )
