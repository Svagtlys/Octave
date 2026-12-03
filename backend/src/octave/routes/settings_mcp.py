"""MCP global settings HTTP surface (issue #58).

GET is readable by any authenticated user; writes are owner-only
(instance-wide infrastructure, the inference-settings precedent #57). No
secrets cross this surface. Saving updates the live manager's settings
(lazy apply) after the DB write commits. Routes own commits.
"""

from __future__ import annotations

from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.db.deps import get_db_session
from octave.db.models import User
from octave.mcp.config import McpSettings
from octave.mcp.global_config_store import McpGlobalConfigEntry, McpGlobalConfigStore

__all__ = ["router"]

router = APIRouter(prefix="/settings/mcp", tags=["settings"])

_DEFAULT_TRANSPORT = "stdio"


class McpGlobalConfigResponse(BaseModel):
    source: Literal["db", "env"]
    default_transport: Literal["stdio", "http"]
    request_timeout_seconds: float
    initialize_timeout_seconds: float
    restart_base_delay_seconds: float
    restart_max_delay_seconds: float
    restart_max_attempts: int


class UpdateMcpGlobalConfigRequest(BaseModel):
    default_transport: Literal["stdio", "http"]
    request_timeout_seconds: float = Field(gt=0)
    initialize_timeout_seconds: float = Field(gt=0)
    restart_base_delay_seconds: float = Field(gt=0)
    restart_max_delay_seconds: float = Field(gt=0)
    restart_max_attempts: int = Field(ge=1)

    @model_validator(mode="after")
    def _check_backoff_ordering(self) -> UpdateMcpGlobalConfigRequest:
        if self.restart_max_delay_seconds < self.restart_base_delay_seconds:
            raise ValueError(
                "restart_max_delay_seconds must be >= restart_base_delay_seconds"
            )
        return self


def _entry_response(
    entry: McpGlobalConfigEntry, *, source: Literal["db", "env"]
) -> McpGlobalConfigResponse:
    return McpGlobalConfigResponse(
        source=source,
        # DB CHECK ck_mcp_global_config_transport guarantees the domain.
        default_transport=cast(Literal["stdio", "http"], entry.default_transport),
        request_timeout_seconds=entry.request_timeout_seconds,
        initialize_timeout_seconds=entry.initialize_timeout_seconds,
        restart_base_delay_seconds=entry.restart_base_delay_seconds,
        restart_max_delay_seconds=entry.restart_max_delay_seconds,
        restart_max_attempts=entry.restart_max_attempts,
    )


def _env_entry() -> McpGlobalConfigEntry:
    """Project env ``McpSettings`` into the entry shape (transport defaulted)."""
    env = McpSettings()
    return McpGlobalConfigEntry(
        default_transport=_DEFAULT_TRANSPORT,
        request_timeout_seconds=env.request_timeout_seconds,
        initialize_timeout_seconds=env.initialize_timeout_seconds,
        restart_base_delay_seconds=env.restart_base_delay_seconds,
        restart_max_delay_seconds=env.restart_max_delay_seconds,
        restart_max_attempts=env.restart_max_attempts,
    )


@router.get("")
async def get_mcp_config(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> McpGlobalConfigResponse:
    """The saved row when present; otherwise the env bootstrap config
    (shape-identical, ``source: "env"``)."""
    entry = await McpGlobalConfigStore(session).get()
    if entry is not None:
        return _entry_response(entry, source="db")
    return _entry_response(_env_entry(), source="env")


@router.put("")
async def put_mcp_config(
    body: UpdateMcpGlobalConfigRequest,
    request: Request,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> McpGlobalConfigResponse:
    """Save the singleton and lazily apply to the live manager.

    The manager update is best-effort: an absent manager (degraded boot) does
    not fail the save — the row persists and the next boot reconciles."""
    entry = await McpGlobalConfigStore(session).upsert(
        default_transport=body.default_transport,
        request_timeout_seconds=body.request_timeout_seconds,
        initialize_timeout_seconds=body.initialize_timeout_seconds,
        restart_base_delay_seconds=body.restart_base_delay_seconds,
        restart_max_delay_seconds=body.restart_max_delay_seconds,
        restart_max_attempts=body.restart_max_attempts,
    )
    await session.commit()
    manager = getattr(request.app.state, "mcp_manager", None)
    if manager is not None:
        manager.update_settings(entry.to_mcp_settings())
    return _entry_response(entry, source="db")
