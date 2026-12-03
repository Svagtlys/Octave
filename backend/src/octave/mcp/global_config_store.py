"""MCP global config persistence — the singleton ``mcp_global_config`` row.

Plane-owned store (the InferenceConfigStore pattern, issue #58): one
``AsyncSession`` per instance, **never commits** — routes own transaction
boundaries. No secrets here; every field is a non-sensitive tuning knob.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import McpGlobalConfig
from octave.mcp.config import McpSettings

__all__ = ["SINGLETON_ID", "McpGlobalConfigEntry", "McpGlobalConfigStore"]

SINGLETON_ID = "default"
"""Fixed PK — there is exactly one global MCP config."""


@dataclass(frozen=True)
class McpGlobalConfigEntry:
    """The saved global config, ready to project into ``McpSettings``."""

    default_transport: str
    request_timeout_seconds: float
    initialize_timeout_seconds: float
    restart_base_delay_seconds: float
    restart_max_delay_seconds: float
    restart_max_attempts: int
    id: str = SINGLETON_ID
    """Always the fixed singleton id — carried for debugging/assertions."""

    def to_mcp_settings(self) -> McpSettings:
        """The single projection point. The three env-only knobs
        (``list_tools_max_pages``/``probe_timeout_seconds``/
        ``stabilization_seconds``) keep their ``McpSettings`` defaults."""
        return McpSettings(
            request_timeout_seconds=self.request_timeout_seconds,
            initialize_timeout_seconds=self.initialize_timeout_seconds,
            restart_base_delay_seconds=self.restart_base_delay_seconds,
            restart_max_delay_seconds=self.restart_max_delay_seconds,
            restart_max_attempts=self.restart_max_attempts,
        )


def _to_entry(row: McpGlobalConfig) -> McpGlobalConfigEntry:
    return McpGlobalConfigEntry(
        default_transport=row.transport,
        request_timeout_seconds=row.request_timeout_seconds,
        initialize_timeout_seconds=row.initialize_timeout_seconds,
        restart_base_delay_seconds=row.restart_base_delay_seconds,
        restart_max_delay_seconds=row.restart_max_delay_seconds,
        restart_max_attempts=row.restart_max_attempts,
    )


class McpGlobalConfigStore:
    """CRUD over the singleton ``mcp_global_config`` row. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self) -> McpGlobalConfigEntry | None:
        row = await self._session.get(McpGlobalConfig, SINGLETON_ID)
        return None if row is None else _to_entry(row)

    async def upsert(
        self,
        *,
        default_transport: str,
        request_timeout_seconds: float,
        initialize_timeout_seconds: float,
        restart_base_delay_seconds: float,
        restart_max_delay_seconds: float,
        restart_max_attempts: int,
    ) -> McpGlobalConfigEntry:
        """Insert or fully replace the singleton (every field always provided)."""
        values = {
            "transport": default_transport,
            "request_timeout_seconds": request_timeout_seconds,
            "initialize_timeout_seconds": initialize_timeout_seconds,
            "restart_base_delay_seconds": restart_base_delay_seconds,
            "restart_max_delay_seconds": restart_max_delay_seconds,
            "restart_max_attempts": restart_max_attempts,
        }
        row = await self._session.get(McpGlobalConfig, SINGLETON_ID)
        if row is None:
            row = McpGlobalConfig(id=SINGLETON_ID, **values)
            self._session.add(row)
        else:
            for column, value in values.items():
                setattr(row, column, value)
        await self._session.flush()
        return _to_entry(row)
