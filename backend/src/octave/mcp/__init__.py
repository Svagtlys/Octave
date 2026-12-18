"""MCP configuration layer — survivors of the pi runtime swap (ADR 0004).

The client/manager/registry/sync machinery is DELETED: pi is the MCP
client. What remains is the durable fleet configuration (rows + secret
merge + global settings) that the Phase-2 mcp.json renderer will project
into each pi home.
"""

from octave.mcp.config import HttpConfig, McpSettings, ServerConfig, StdioConfig
from octave.mcp.config_store import McpConfigStore, McpServerEntry
from octave.mcp.errors import (
    McpConfigError,
    McpConnectionError,
    McpError,
    McpNotConnectedError,
    McpRpcError,
    McpServerNameTaken,
    McpTagInUse,
    McpTagInvalidName,
    McpTagNameTaken,
    McpTagUndefined,
    McpTimeoutError,
)
from octave.mcp.global_config_store import (
    McpGlobalConfigEntry,
    McpGlobalConfigStore,
)
from octave.mcp.types import (
    Notification,
    ServerInfo,
    ToolContent,
    ToolInfo,
    ToolResult,
)

__all__ = [
    "HttpConfig",
    "McpConfigError",
    "McpConfigStore",
    "McpConnectionError",
    "McpError",
    "McpGlobalConfigEntry",
    "McpGlobalConfigStore",
    "McpNotConnectedError",
    "McpRpcError",
    "McpServerEntry",
    "McpServerNameTaken",
    "McpSettings",
    "McpTagInUse",
    "McpTagInvalidName",
    "McpTagNameTaken",
    "McpTagUndefined",
    "McpTimeoutError",
    "Notification",
    "ServerConfig",
    "ServerInfo",
    "StdioConfig",
    "ToolContent",
    "ToolInfo",
    "ToolResult",
]
