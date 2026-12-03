"""MCP client core — typed façade over the official mcp SDK.

Quarantine rule (see design spec): only ``client.py`` and ``transport.py``
import ``mcp``. Everything re-exported here is Octave-owned; SDK types
never cross this boundary.
"""

from octave.mcp.client import McpClient
from octave.mcp.config import HttpConfig, McpSettings, ServerConfig, StdioConfig
from octave.mcp.config_store import McpConfigStore, McpServerEntry
from octave.mcp.deps import get_mcp_manager, get_tool_registry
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
from octave.mcp.lifespan import mcp_lifespan
from octave.mcp.manager import McpServerManager, ServerState, ServerStatus
from octave.mcp.registry import ServerToolInventory, ToolRegistry
from octave.mcp.tagging import (
    ServerTaggedInventory,
    TaggedTool,
    ToolTagFilter,
    ToolTagStore,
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
    "McpClient",
    "McpConfigError",
    "McpConfigStore",
    "McpConnectionError",
    "McpError",
    "McpGlobalConfigEntry",
    "McpGlobalConfigStore",
    "McpNotConnectedError",
    "McpRpcError",
    "McpServerEntry",
    "McpServerManager",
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
    "ServerState",
    "ServerStatus",
    "ServerTaggedInventory",
    "ServerToolInventory",
    "StdioConfig",
    "TaggedTool",
    "ToolContent",
    "ToolInfo",
    "ToolRegistry",
    "ToolResult",
    "ToolTagFilter",
    "ToolTagStore",
    "get_mcp_manager",
    "get_tool_registry",
    "mcp_lifespan",
]
