"""Octave MCP exception hierarchy.

Wire-layer exceptions (the ``mcp`` SDK, ``httpx``, OS spawn failures) must
never escape ``octave.mcp.client``; they are translated at that boundary.
Fail-loud philosophy shared with the other plane error modules.
"""

from typing import Any

__all__ = [
    "McpConfigError",
    "McpConnectionError",
    "McpError",
    "McpNotConnectedError",
    "McpRpcError",
    "McpServerNameTaken",
    "McpTagInUse",
    "McpTagInvalidName",
    "McpTagNameTaken",
    "McpTagUndefined",
    "McpTimeoutError",
]


class McpError(Exception):
    """Base class for every MCP client failure."""


class McpConnectionError(McpError):
    """The server could not be reached, was spawned but died mid-session,
    or dropped unexpectedly. ``restart()`` may recover a dead connection."""


class McpNotConnectedError(McpError):
    """A method was used before connect() or after aclose()."""


class McpTimeoutError(McpError):
    """A request exceeded the configured timeout; the request is abandoned."""


class McpConfigError(McpError):
    """Server configuration is malformed (raised before any I/O)."""


class McpServerNameTaken(McpError):
    """Another mcp_servers row already owns this unique name."""


class McpRpcError(McpError):
    """A JSON-RPC 2.0 error response from the server.

    ``code`` is the JSON-RPC code verbatim so callers can branch on the
    standard set: -32700 parse error, -32600 invalid request, -32601 method
    not found, -32602 invalid params, -32603 internal error, and the
    -32000..-32099 server-error range MCP uses.
    """

    def __init__(self, message: str, *, code: int, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


class McpTagInvalidName(McpError):
    """Tool tag name fails ``^[a-z][a-z0-9_]{0,63}$`` (issue #22)."""


class McpTagNameTaken(McpError):
    """Another tool tag definition already owns this name."""

    def __init__(self, name: str) -> None:
        super().__init__(f"tool tag name already defined: {name!r}")


class McpTagInUse(McpError):
    """Delete blocked: per-server assignments still reference this tag
    (issue #22). ``server_ids`` lists the offending servers."""

    def __init__(self, message: str, *, server_ids: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.server_ids = server_ids


class McpTagUndefined(McpError):
    """Assignment references tags with no definition (issue #22).
    ``tags`` lists the offenders (deduplicated, first-seen order)."""

    def __init__(self, message: str, *, tags: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.tags = tags
