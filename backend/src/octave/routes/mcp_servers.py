"""MCP fleet configuration HTTP surface — CRUD only (deletion PR 2, ADR 0004).

Rows are the durable fleet config; the in-house manager/registry/sync was
deleted with the loop — pi connects to servers itself once the mcp.json
renderer lands (Phase 2). Until then these endpoints only manage rows, so
"connected"/tool-explorer semantics are gone: state collapses to
``configured`` / ``disabled``.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.db.deps import get_db_session
from octave.db.models import McpServer, User
from octave.mcp.config import HttpConfig, ServerConfig, StdioConfig
from octave.mcp.config_store import McpConfigStore
from octave.mcp.errors import McpServerNameTaken
from octave.mcp.secrets import SecretMergeError, merge_secret_map

__all__ = ["router"]

router = APIRouter(prefix="/mcp", tags=["mcp"])


class McpServerView(BaseModel):
    """One row of the list view. Explicit model = secret-redaction boundary:
    env/headers/command/url are structurally incapable of leaking (ADR 0002)."""

    id: str
    name: str
    transport: Literal["stdio", "http"]
    enabled: bool
    state: Literal["configured", "disabled"]


class McpServerListResponse(BaseModel):
    servers: list[McpServerView]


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


def _merged_config(row: McpServer, body: McpServerUpdateBody) -> ServerConfig:
    """Resolve an update body against the stored row into a complete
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


@router.get("/servers")
async def list_servers(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> McpServerListResponse:
    """Persisted config rows. Read-only — no commit."""
    rows = await McpConfigStore(session).list_rows()
    return McpServerListResponse(
        servers=[
            McpServerView(
                id=row.id,
                name=row.name,
                transport=row.transport,  # type: ignore[arg-type]
                enabled=row.enabled,
                state="configured" if row.enabled else "disabled",
            )
            for row in rows
        ]
    )


@router.get("/servers/{server_id}")
async def get_server(
    server_id: str,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> McpServerDetail:
    """Owner-only detail for the edit form. Read-only."""
    return _detail_from_row(await _row_or_404(session, server_id))


@router.post("/servers", status_code=201)
async def create_server(
    body: McpServerCreateBody,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> McpServerDetail:
    """Persist one server row (reaches pi when the mcp.json renderer ships)."""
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
    return _detail_from_row(await _row_or_404(session, entry.id))


@router.put("/servers/{server_id}")
async def update_server(
    server_id: str,
    body: McpServerUpdateBody,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> McpServerDetail:
    """Full update with per-key secret merge (spec §2)."""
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
    return _detail_from_row(await _row_or_404(session, server_id))


@router.patch("/servers/{server_id}")
async def toggle_server(
    server_id: str,
    body: McpToggleBody,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> McpServerDetail:
    """Enable/disable the row."""
    if not await McpConfigStore(session).set_enabled(server_id, body.enabled):
        raise HTTPException(status_code=404, detail="MCP server not found")
    await session.commit()
    return _detail_from_row(await _row_or_404(session, server_id))


@router.delete("/servers/{server_id}", status_code=204)
async def delete_server(
    server_id: str,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> None:
    """Remove the row."""
    if not await McpConfigStore(session).delete(server_id):
        raise HTTPException(status_code=404, detail="MCP server not found")
    await session.commit()
