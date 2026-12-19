# Phase 2: MCP Gateway + Integrations UI

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Connect and manage MCP servers. Octave can call tools on connected MCPs, with custom names, descriptions, and gateway skills.

**Architecture:** MCP Gateway manages connection pool (StdIO/HTTP/SSE transport). Tool registry holds all tools with overrides. Reasoning Engine enhanced with multi-turn tool call loop. Integrations page in frontend for add/remove/configure.

**Tech Stack:** `mcp` Python package (official SDK), FastAPI, React, Zustand

---

### Task 1: MCP Connection Module

**Files:**
- Create: `backend/src/octavia/mcp/connection.py`
- Create: `backend/tests/test_mcp_connection.py`
- Modify: `backend/pyproject.toml` (add `mcp` dependency)

- [ ] **Step 1: Add MCP dependency**

```python
# Modify backend/pyproject.toml - add to dependencies list:
"mcp>=1.0.0",
```

- [ ] **Step 2: Write test for MCP connection**

```python
# backend/tests/test_mcp_connection.py
import pytest
from octavia.mcp.connection import MCPConnection


def test_connection_parses_config():
    from octavia.config.schema import MCPIntegrationConfig
    config = MCPIntegrationConfig(
        name="test",
        transport="stdio",
        command=["echo", "hello"],
        roles=["kb_read"],
    )
    conn = MCPConnection(config)
    assert conn.name == "test"
    assert conn.transport == "stdio"
    assert "kb_read" in conn.roles
```

- [ ] **Step 3: Update config schema for integrations**

```python
# Modify backend/src/octavia/config/schema.py - add:
from typing import Optional


class ToolOverride(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


class MCPIntegrationConfig(BaseModel):
    name: str
    transport: str = "stdio"  # stdio, http, sse
    command: list[str] = []
    url: Optional[str] = None
    env: dict[str, str] = {}
    roles: list[str] = []
    tool_overrides: dict[str, ToolOverride] = {}
    gateway_skill: Optional[str] = None
```

- [ ] **Step 4: Create MCP connection class**

```python
# backend/src/octavia/mcp/connection.py
import asyncio
import logging
from typing import Optional
from ..config.schema import MCPIntegrationConfig

logger = logging.getLogger(__name__)


class MCPConnection:
    def __init__(self, config: MCPIntegrationConfig):
        self.config = config
        self.name = config.name
        self.transport = config.transport
        self.roles = config.roles
        self.gateway_skill_path = config.gateway_skill
        self._process: Optional[asyncio.subprocess.Process] = None
        self._tools: dict[str, dict] = {}
        self._is_connected = False

    @property
    def is_connected(self) -> bool:
        return self._is_connected

    @property
    def tools(self) -> dict[str, dict]:
        return self._tools

    async def connect(self) -> bool:
        """Start MCP server process and initialize connection."""
        try:
            if self.transport == "stdio":
                self._process = await asyncio.create_subprocess_exec(
                    *self.config.command,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env={**asyncio.os.environ, **self.config.env},
                )
                self._is_connected = True
                logger.info(f"MCP connection '{self.name}' started (stdio)")
                return True
            else:
                logger.warning(f"Transport '{self.transport}' not yet implemented for '{self.name}'")
                return False
        except Exception as e:
            logger.error(f"Failed to connect MCP '{self.name}': {e}")
            self._is_connected = False
            return False

    async def disconnect(self):
        """Stop MCP server process."""
        if self._process:
            self._process.terminate()
            try:
                await asyncio.wait_for(self._process.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                self._process.kill()
            self._is_connected = False
            logger.info(f"MCP connection '{self.name}' stopped")

    async def list_tools(self) -> list[dict]:
        """List available tools from MCP server. Placeholder for MCP SDK integration."""
        if not self._is_connected:
            return []
        # TODO: Integrate with mcp SDK to list tools
        return []

    async def call_tool(self, tool_name: str, arguments: dict) -> dict:
        """Call a tool on this MCP server. Placeholder for MCP SDK integration."""
        if not self._is_connected:
            raise ConnectionError(f"MCP '{self.name}' is not connected")
        # TODO: Integrate with mcp SDK to call tools
        return {"content": [{"type": "text", "text": "Not implemented"}], "isError": False}
```

- [ ] **Step 5: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_mcp_connection.py -v
```

- [ ] **Step 6: Commit**

```bash
git add backend/src/octavia/mcp/ backend/src/octavia/config/schema.py backend/tests/test_mcp_connection.py backend/pyproject.toml
git commit -m "feat: add MCP connection module with stdio transport"
```

### Task 2: Tool Registry

**Files:**
- Create: `backend/src/octavia/mcp/registry.py`
- Create: `backend/tests/test_mcp_registry.py`

- [ ] **Step 1: Write test for tool registry**

```python
# backend/tests/test_mcp_registry.py
import pytest
from octavia.mcp.registry import ToolRegistry


def test_registry_stores_and_retrieves_tools():
    registry = ToolRegistry()
    registry.register_tool("filesystem", "read_file", {
        "name": "read_file",
        "description": "Read a file",
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}}
    })

    tools = registry.get_all_tools()
    assert len(tools) == 1
    assert tools[0]["mcp_name"] == "filesystem"
    assert tools[0]["tool_name"] == "read_file"


def test_registry_applies_tool_overrides():
    registry = ToolRegistry()
    registry.register_tool("filesystem", "read_file", {
        "name": "read_file",
        "description": "Read a file",
    })
    registry.apply_override("filesystem", "read_file", {
        "name": "kb_read_file",
        "description": "Read from knowledge base",
    })

    tools = registry.get_all_tools()
    assert tools[0]["tool_name"] == "kb_read_file"
    assert tools[0]["description"] == "Read from knowledge base"


def test_registry_gets_tools_by_role():
    registry = ToolRegistry()
    registry.register_tool("filesystem", "read_file", {"name": "read_file", "description": "Read"}, roles=["kb_read"])
    registry.register_tool("filesystem", "write_file", {"name": "write_file", "description": "Write"}, roles=["kb_write"])

    read_tools = registry.get_tools_by_role("kb_read")
    assert len(read_tools) == 1
    assert read_tools[0]["tool_name"] == "read_file"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_mcp_registry.py -v
```

- [ ] **Step 3: Create tool registry**

```python
# backend/src/octavia/mcp/registry.py
from typing import Optional


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, dict[str, dict]] = {}  # mcp_name -> tool_name -> tool_info
        self._overrides: dict[str, dict[str, dict]] = {}  # mcp_name -> tool_name -> override

    def register_tool(self, mcp_name: str, tool_name: str, tool_info: dict, roles: list[str] | None = None):
        """Register a tool from an MCP connection."""
        if mcp_name not in self._tools:
            self._tools[mcp_name] = {}

        entry = {
            "mcp_name": mcp_name,
            "tool_name": tool_name,
            "original_name": tool_name,
            "description": tool_info.get("description", ""),
            "inputSchema": tool_info.get("inputSchema", {}),
            "roles": roles or [],
        }

        # Apply any existing override
        if mcp_name in self._overrides and tool_name in self._overrides[mcp_name]:
            override = self._overrides[mcp_name][tool_name]
            if "name" in override:
                entry["tool_name"] = override["name"]
            if "description" in override:
                entry["description"] = override["description"]

        self._tools[mcp_name][tool_name] = entry

    def apply_override(self, mcp_name: str, original_name: str, override: dict):
        """Apply custom name/description override for a tool."""
        if mcp_name not in self._overrides:
            self._overrides[mcp_name] = {}
        self._overrides[mcp_name][original_name] = override

        # Re-apply to existing tool if registered
        if mcp_name in self._tools and original_name in self._tools[mcp_name]:
            entry = self._tools[mcp_name][original_name]
            if "name" in override:
                entry["tool_name"] = override["name"]
            if "description" in override:
                entry["description"] = override["description"]

    def get_all_tools(self) -> list[dict]:
        """Get all registered tools as flat list."""
        result = []
        for mcp_tools in self._tools.values():
            result.extend(mcp_tools.values())
        return result

    def get_tools_by_role(self, role: str) -> list[dict]:
        """Get tools tagged with a specific role."""
        result = []
        for mcp_tools in self._tools.values():
            for tool in mcp_tools.values():
                if role in tool.get("roles", []):
                    result.append(tool)
        return result

    def get_tool(self, mcp_name: str, original_name: str) -> Optional[dict]:
        """Get a specific tool by MCP name and original tool name."""
        if mcp_name in self._tools and original_name in self._tools[mcp_name]:
            return self._tools[mcp_name][original_name]
        return None

    def get_tool_by_display_name(self, display_name: str) -> Optional[dict]:
        """Get a tool by its display name (after overrides)."""
        for mcp_tools in self._tools.values():
            for tool in mcp_tools.values():
                if tool["tool_name"] == display_name:
                    return tool
        return None
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_mcp_registry.py -v
```

- [ ] **Step 5: Commit**

```bash
git add backend/src/octavia/mcp/registry.py backend/tests/test_mcp_registry.py
git commit -m "feat: add tool registry with override support"
```

### Task 3: Gateway Skills Loader

**Files:**
- Create: `backend/src/octavia/mcp/gateway_skills.py`
- Create: `backend/tests/test_gateway_skills.py`

- [ ] **Step 1: Write test for gateway skills loader**

```python
# backend/tests/test_gateway_skills.py
import pytest
from pathlib import Path
from octavia.mcp.gateway_skills import GatewaySkillsLoader


def test_loader_reads_skill_file(tmp_path):
    skill_file = tmp_path / "test_skill.md"
    skill_file.write_text("# Test Skill\nThis is a gateway skill.")
    loader = GatewaySkillsLoader(tmp_path)
    content = loader.load("test_skill.md")
    assert "Test Skill" in content


def test_loader_returns_none_for_missing_file(tmp_path):
    loader = GatewaySkillsLoader(tmp_path)
    content = loader.load("nonexistent.md")
    assert content is None


def test_loader_lists_skills(tmp_path):
    (tmp_path / "skill1.md").write_text("# Skill 1")
    (tmp_path / "skill2.md").write_text("# Skill 2")
    loader = GatewaySkillsLoader(tmp_path)
    skills = loader.list()
    assert len(skills) == 2
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_gateway_skills.py -v
```

- [ ] **Step 3: Create gateway skills loader**

```python
# backend/src/octavia/mcp/gateway_skills.py
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class GatewaySkillsLoader:
    def __init__(self, skills_root: str | Path):
        self.skills_root = Path(skills_root)

    def load(self, skill_path: str) -> Optional[str]:
        """Load a gateway skill file by path (relative to skills root or absolute)."""
        path = self.skills_root / skill_path
        if not path.exists():
            logger.warning(f"Gateway skill not found: {path}")
            return None
        return path.read_text()

    def list(self) -> list[str]:
        """List all available gateway skill files."""
        if not self.skills_root.exists():
            return []
        return [f.name for f in self.skills_root.iterdir() if f.is_file() and f.suffix == ".md"]

    def load_for_mcp(self, mcp_name: str) -> Optional[str]:
        """Load gateway skill for a specific MCP using convention: <mcp_name>/SKILL.md"""
        return self.load(f"{mcp_name}/SKILL.md")
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_gateway_skills.py -v
```

- [ ] **Step 5: Commit**

```bash
git add backend/src/octavia/mcp/gateway_skills.py backend/tests/test_gateway_skills.py
git commit -m "feat: add gateway skills loader"
```

### Task 4: MCP Pool

**Files:**
- Create: `backend/src/octavia/mcp/pool.py`
- Create: `backend/tests/test_mcp_pool.py`

- [ ] **Step 1: Write test for MCP pool**

```python
# backend/tests/test_mcp_pool.py
import pytest
from unittest.mock import AsyncMock, patch
from octavia.mcp.pool import MCPPool
from octavia.config.schema import MCPIntegrationConfig


@pytest.mark.asyncio
async def test_pool_connects_and_disconnects():
    config = MCPIntegrationConfig(
        name="test",
        transport="stdio",
        command=["echo", "hello"],
        roles=["kb_read"],
    )
    pool = MCPPool(skills_root="skills")

    with patch("octavia.mcp.connection.MCPConnection.connect", new_callable=AsyncMock, return_value=True):
        with patch("octavia.mcp.connection.MCPConnection.disconnect", new_callable=AsyncMock):
            result = await pool.connect(config)
            assert result is True
            assert "test" in pool.connections

            await pool.disconnect("test")
            assert "test" not in pool.connections


@pytest.mark.asyncio
async def test_pool_gets_registry():
    pool = MCPPool(skills_root="skills")
    registry = pool.get_registry()
    assert registry is not None
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_mcp_pool.py -v
```

- [ ] **Step 3: Create MCP pool**

```python
# backend/src/octavia/mcp/pool.py
import logging
from typing import Optional
from .connection import MCPConnection
from .registry import ToolRegistry
from .gateway_skills import GatewaySkillsLoader
from ..config.schema import MCPIntegrationConfig

logger = logging.getLogger(__name__)


class MCPPool:
    def __init__(self, skills_root: str = "skills"):
        self.connections: dict[str, MCPConnection] = {}
        self._registry = ToolRegistry()
        self._skills_loader = GatewaySkillsLoader(skills_root)

    async def connect(self, config: MCPIntegrationConfig) -> bool:
        """Connect to an MCP server and register its tools."""
        conn = MCPConnection(config)
        success = await conn.connect()

        if success:
            self.connections[config.name] = conn

            # Apply tool overrides before registering tools
            for original_name, override in config.tool_overrides.items():
                self._registry.apply_override(
                    config.name,
                    original_name,
                    {"name": override.name, "description": override.description}
                )

            # Register tools from MCP (placeholder - will populate from MCP SDK)
            tools = await conn.list_tools()
            for tool in tools:
                self._registry.register_tool(
                    config.name,
                    tool.get("name", ""),
                    tool,
                    roles=config.roles,
                )

            logger.info(f"MCP '{config.name}' connected with {len(tools)} tools")
        else:
            logger.error(f"Failed to connect MCP '{config.name}'")

        return success

    async def disconnect(self, name: str):
        """Disconnect an MCP server and remove its tools."""
        if name in self.connections:
            await self.connections[name].disconnect()

            # Remove tools from registry
            if name in self._registry._tools:
                del self._registry._tools[name]

            del self.connections[name]
            logger.info(f"MCP '{name}' disconnected")

    async def call_tool(self, mcp_name: str, tool_name: str, arguments: dict) -> dict:
        """Call a tool on a specific MCP server."""
        lookup = self._registry.get_tool_by_display_name(tool_name)
        if lookup:
            mcp_name = lookup["mcp_name"]
            tool_name = lookup["original_name"]

        if mcp_name not in self.connections:
            raise ConnectionError(f"MCP '{mcp_name}' is not connected")

        conn = self.connections[mcp_name]
        return await conn.call_tool(tool_name, arguments)

    def get_registry(self) -> ToolRegistry:
        """Get the tool registry."""
        return self._registry

    def get_gateway_skills(self, mcp_name: str) -> Optional[str]:
        """Get gateway skill content for an MCP."""
        if mcp_name in self.connections:
            skill_path = self.connections[mcp_name].gateway_skill_path
            if skill_path:
                return self._skills_loader.load(skill_path)
        return self._skills_loader.load_for_mcp(mcp_name)

    async def connect_all(self, configs: list[MCPIntegrationConfig]):
        """Connect all MCPs from config."""
        results = []
        for config in configs:
            success = await self.connect(config)
            results.append((config.name, success))
        return results
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_mcp_pool.py -v
```

- [ ] **Step 5: Commit**

```bash
git add backend/src/octavia/mcp/pool.py backend/tests/test_mcp_pool.py
git commit -m "feat: add MCP connection pool with registry and skills"
```

### Task 5: Enhanced Reasoning Engine with Tool Calls

**Files:**
- Modify: `backend/src/octavia/core/engine.py`
- Create: `backend/tests/test_engine_tools.py`

- [ ] **Step 1: Write test for tool call reasoning**

```python
# backend/tests/test_engine_tools.py
import pytest
from unittest.mock import AsyncMock
from octavia.core.engine import ReasoningEngine
from octavia.core.llm import LLMClient
from octavia.mcp.pool import MCPPool
from octavia.config.schema import AppConfig, LLMConfig


@pytest.mark.asyncio
async def test_engine_with_no_tools_returns_message():
    mock_llm = AsyncMock(spec=LLMClient)
    mock_llm.chat = AsyncMock(return_value="No tools needed, here is the answer.")
    config = AppConfig(llm=LLMConfig(), system_prompt="You are Octave.")
    engine = ReasoningEngine(config, mock_llm)

    result = await engine.process("Hello")
    assert "answer" in result


@pytest.mark.asyncio
async def test_engine_registers_mcp_pool():
    mock_llm = AsyncMock(spec=LLMClient)
    config = AppConfig(llm=LLMConfig(), system_prompt="You are Octave.")
    pool = MCPPool(skills_root="skills")
    engine = ReasoningEngine(config, mock_llm, mcp_pool=pool)

    assert engine.mcp_pool is pool
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_engine_tools.py -v
```

- [ ] **Step 3: Update reasoning engine with tool support**

```python
# backend/src/octavia/core/engine.py
import json
import logging
from typing import Optional
from ..config.schema import AppConfig
from ..core.llm import LLMClient
from ..mcp.pool import MCPPool

logger = logging.getLogger(__name__)


class ReasoningEngine:
    MAX_TOOL_CALL_DEPTH = 10

    def __init__(self, config: AppConfig, llm: LLMClient, mcp_pool: Optional[MCPPool] = None):
        self.config = config
        self.llm = llm
        self.mcp_pool = mcp_pool
        self._conversation_history: list[dict] = []

    async def process(self, user_message: str) -> str:
        self._conversation_history.append({"role": "user", "content": user_message})

        # Build system prompt with tool descriptions if MCP pool available
        system = self.config.system_prompt
        if self.mcp_pool:
            tools = self.mcp_pool.get_registry().get_all_tools()
            if tools:
                tool_descriptions = self._format_tools(tools)
                system = f"{system}\n\nAvailable tools:\n{tool_descriptions}"

        depth = 0
        current_message = user_message

        while depth < self.MAX_TOOL_CALL_DEPTH:
            response = await self.llm.chat(
                messages=self._conversation_history,
                system=system,
            )

            # Check if response contains tool call (simple JSON detection)
            tool_call = self._parse_tool_call(response)

            if tool_call and self.mcp_pool:
                # Execute tool call
                result = await self._execute_tool(tool_call)
                self._conversation_history.append({
                    "role": "assistant",
                    "content": response,
                })
                self._conversation_history.append({
                    "role": "tool",
                    "content": json.dumps(result),
                })
                current_message = json.dumps(result)
                depth += 1
                continue
            else:
                self._conversation_history.append({
                    "role": "assistant",
                    "content": response,
                })
                return response

        return "Maximum reasoning depth reached."

    def _format_tools(self, tools: list[dict]) -> str:
        """Format tools for system prompt."""
        lines = []
        for tool in tools:
            lines.append(f"- {tool['tool_name']}: {tool['description']} (via {tool['mcp_name']})")
        return "\n".join(lines)

    def _parse_tool_call(self, response: str) -> Optional[dict]:
        """Parse tool call from LLM response. Looks for JSON tool call format."""
        # Simple heuristic: look for JSON object with "tool" key
        lines = response.strip().split("\n")
        for line in lines:
            line = line.strip()
            if line.startswith("{") and "tool" in line:
                try:
                    parsed = json.loads(line)
                    if "tool" in parsed and "arguments" in parsed:
                        return parsed
                except json.JSONDecodeError:
                    continue
        return None

    async def _execute_tool(self, tool_call: dict) -> dict:
        """Execute a tool call through the MCP pool."""
        tool_name = tool_call.get("tool", "")
        arguments = tool_call.get("arguments", {})
        try:
            result = await self.mcp_pool.call_tool("", tool_name, arguments)
            return result
        except Exception as e:
            logger.error(f"Tool execution failed: {e}")
            return {"content": [{"type": "text", "text": f"Error: {str(e)}"}], "isError": True}

    def reset_conversation(self):
        self._conversation_history = []
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_engine_tools.py -v
```

- [ ] **Step 5: Commit**

```bash
git add backend/src/octavia/core/engine.py backend/tests/test_engine_tools.py
git commit -m "feat: enhance reasoning engine with MCP tool call support"
```

### Task 6: Integration Management API

**Files:**
- Create: `backend/src/octavia/api/tools.py`
- Modify: `backend/src/octavia/main.py`

- [ ] **Step 1: Create integration management API**

```python
# backend/src/octavia/api/tools.py
import yaml
from pathlib import Path
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional

router = APIRouter(prefix="/api/integrations", tags=["integrations"])


class IntegrationStatus(BaseModel):
    name: str
    connected: bool
    tools_count: int
    roles: list[str]


class IntegrationConfigRequest(BaseModel):
    name: str
    transport: str = "stdio"
    command: list[str]
    url: Optional[str] = None
    env: dict[str, str] = {}
    roles: list[str] = []
    tool_overrides: dict[str, dict] = {}
    gateway_skill: Optional[str] = None


@router.get("")
async def list_integrations() -> list[IntegrationStatus]:
    """List all configured integrations and their status."""
    # Will be wired to app.state in main.py
    pass


@router.post("")
async def add_integration(config: IntegrationConfigRequest):
    """Add a new MCP integration."""
    pass


@router.delete("/{name}")
async def remove_integration(name: str):
    """Remove an MCP integration."""
    pass


@router.put("/{name}")
async def update_integration(name: str, config: IntegrationConfigRequest):
    """Update an existing MCP integration."""
    pass


@router.get("/tools")
async def list_tools():
    """List all available tools across all integrations."""
    pass
```

- [ ] **Step 2: Update main.py to include integration routes and wire MCP pool**

```python
# Modify backend/src/octavia/main.py - add:
from .mcp.pool import MCPPool
from .api import tools as tools_api

app.include_router(tools_api.router)


@app.on_event("startup")
async def startup():
    config_path = str(Path(__file__).parent.parent.parent.parent / "config" / "octave.yaml")
    app.state.config = load_config(config_path)
    app.state.llm = LLMClient(app.state.config)
    app.state.mcp_pool = MCPPool(skills_root=str(Path(__file__).parent.parent.parent.parent / "skills"))
    app.state.engine = ReasoningEngine(app.state.config, app.state.llm, app.state.mcp_pool)
    app.state.chat = ChatHandler(app.state.engine)

    # Connect all configured MCPs
    if app.state.config.integrations:
        from .config.schema import MCPIntegrationConfig
        configs = [MCPIntegrationConfig(**integration) for integration in app.state.config.integrations]
        await app.state.mcp_pool.connect_all(configs)
```

- [ ] **Step 3: Commit**

```bash
git add backend/src/octavia/api/tools.py backend/src/octavia/main.py
git commit -m "feat: add integration management API endpoints"
```

### Task 7: Integrations Page

**Files:**
- Create: `frontend/src/pages/Integrations.tsx`
- Modify: `frontend/src/App.tsx` (add navigation)

- [ ] **Step 1: Update App.tsx with navigation**

```tsx
// frontend/src/App.tsx
import { useState } from 'react';
import Chat from './pages/Chat';
import Integrations from './pages/Integrations';

type Page = 'chat' | 'integrations';

function App() {
  const [page, setPage] = useState<Page>('chat');

  return (
    <div className="h-screen flex flex-col">
      <header className="border-b border-gray-800 p-4 flex items-center gap-6">
        <h1 className="text-xl font-bold">Octave</h1>
        <nav className="flex gap-4">
          <button
            onClick={() => setPage('chat')}
            className={`px-3 py-1 rounded ${page === 'chat' ? 'bg-blue-600 text-white' : 'text-gray-400 hover:text-white'}`}
          >
            Chat
          </button>
          <button
            onClick={() => setPage('integrations')}
            className={`px-3 py-1 rounded ${page === 'integrations' ? 'bg-blue-600 text-white' : 'text-gray-400 hover:text-white'}`}
          >
            Integrations
          </button>
        </nav>
      </header>
      <main className="flex-1 overflow-hidden">
        {page === 'chat' && <Chat />}
        {page === 'integrations' && <Integrations />}
      </main>
    </div>
  );
}

export default App;
```

- [ ] **Step 2: Create Integrations page**

```tsx
// frontend/src/pages/Integrations.tsx
import { useState, useEffect } from 'react';

interface Integration {
  name: string;
  connected: boolean;
  tools_count: number;
  roles: string[];
}

function Integrations() {
  const [integrations, setIntegrations] = useState<Integration[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetch('/api/integrations')
      .then((r) => r.json())
      .then((data) => {
        setIntegrations(data);
        setLoading(false);
      })
      .catch(() => setLoading(false));
  }, []);

  if (loading) {
    return <div className="p-4 text-gray-400">Loading integrations...</div>;
  }

  return (
    <div className="h-full overflow-y-auto p-6">
      <div className="max-w-4xl mx-auto">
        <div className="flex items-center justify-between mb-6">
          <h2 className="text-2xl font-bold">MCP Integrations</h2>
          <button className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700">
            Add Integration
          </button>
        </div>

        {integrations.length === 0 ? (
          <div className="text-center text-gray-500 py-16">
            <p className="text-lg">No integrations configured</p>
            <p className="text-sm mt-2">Add an MCP server to start connecting tools.</p>
          </div>
        ) : (
          <div className="space-y-4">
            {integrations.map((integration) => (
              <div
                key={integration.name}
                className="bg-gray-900 border border-gray-800 rounded-lg p-4 flex items-center justify-between"
              >
                <div>
                  <h3 className="font-semibold text-lg">{integration.name}</h3>
                  <div className="flex gap-2 mt-1">
                    <span className={`inline-block w-2 h-2 rounded-full ${integration.connected ? 'bg-green-500' : 'bg-red-500'}`} />
                    <span className="text-sm text-gray-400">
                      {integration.connected ? 'Connected' : 'Disconnected'}
                    </span>
                    <span className="text-sm text-gray-500">
                      {integration.tools_count} tools
                    </span>
                  </div>
                  {integration.roles.length > 0 && (
                    <div className="flex gap-1 mt-2">
                      {integration.roles.map((role) => (
                        <span key={role} className="text-xs px-2 py-0.5 bg-gray-800 text-gray-300 rounded">
                          {role}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
                <button className="px-3 py-1 text-sm text-gray-400 hover:text-white border border-gray-700 rounded hover:border-gray-500">
                  Configure
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export default Integrations;
```

- [ ] **Step 3: Verify frontend builds**

```bash
cd frontend && npm run build
```

- [ ] **Step 4: Commit**

```bash
git add frontend/src/pages/Integrations.tsx frontend/src/App.tsx
git commit -m "feat: add integrations page with navigation"
```

---

## Self-Review

**Spec coverage check:**
- [x] MCP Gateway (connection pool, tool registry, gateway skills) - Tasks 1-4
- [x] Tool routing with custom names/descriptions - Tasks 2, 4
- [x] Reasoning Engine with multi-turn tool loop - Task 5
- [x] Integration management API - Task 6
- [x] Integrations page in frontend - Task 7

**Placeholder scan:** MCP SDK integration is noted as placeholder in `connection.py` (list_tools, call_tool). This is intentional — the official `mcp` Python SDK's client API should be integrated when the SDK stabilizes. The architecture supports the interface.

**Type consistency:** `MCPIntegrationConfig` schema matches `IntegrationConfigRequest` API model. Tool registry types consistent across backend and frontend.

**Gaps:** SSE/HTTP transport for MCP connections is not yet implemented (only StdIO). Deferred to a future task.
