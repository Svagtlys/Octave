"""Ephemeral connection probe (issue #48, spec §3).

Constructs a standalone McpClient, runs connect -> list_tools -> aclose,
and reports the outcome as data. Connection/protocol failures are results,
not exceptions: the route always answers 200 and the form renders the
error inline. Zero DB, zero fleet contact — the manager never learns the
probe happened. Exception messages are the established redacted surface
(same posture as ServerStatus.last_error); config values are never logged.
"""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass

from octave.mcp.client import McpClient
from octave.mcp.config import McpSettings, ServerConfig

__all__ = ["ProbeResult", "probe_server"]


@dataclass(frozen=True)
class ProbeResult:
    """Outcome of one ephemeral connect + tools/list."""

    ok: bool
    tool_count: int | None
    error: str | None


async def probe_server(
    config: ServerConfig, *, settings: McpSettings | None = None
) -> ProbeResult:
    client = McpClient(settings=settings)
    try:
        await client.connect(config)
        tools = await client.list_tools()
        return ProbeResult(ok=True, tool_count=len(tools), error=None)
    except Exception as exc:  # noqa: BLE001 — probe reports, never raises
        return ProbeResult(ok=False, tool_count=None, error=str(exc))
    finally:
        with suppress(Exception):
            await client.aclose()
