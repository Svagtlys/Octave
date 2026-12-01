"""probe_server — ephemeral connect against the echo fixture (issue #48).

The probe must never raise, never persist, and never touch the manager:
failures come back as ProbeResult(ok=False, error=...). The ok path spawns
the real stdio fixture (same pattern as test_stdio_integration.py).
"""

import sys
from pathlib import Path

from octave.mcp.config import McpSettings, StdioConfig
from octave.mcp.probe import probe_server

_ECHO_SERVER = Path(__file__).parent / "fixtures" / "echo_server.py"


async def test_probe_ok_reports_tool_count() -> None:
    result = await probe_server(
        StdioConfig(command=sys.executable, args=[str(_ECHO_SERVER)]),
        settings=McpSettings(initialize_timeout_seconds=15.0),
    )
    assert result.ok is True
    assert result.tool_count == 3  # echo, fail_tool, slow_tool
    assert result.error is None


async def test_probe_bad_command_returns_error_not_exception() -> None:
    result = await probe_server(
        StdioConfig(command="/nonexistent/octave-test-binary"),
        settings=McpSettings(initialize_timeout_seconds=5.0),
    )
    assert result.ok is False
    assert result.tool_count is None
    assert isinstance(result.error, str) and result.error
