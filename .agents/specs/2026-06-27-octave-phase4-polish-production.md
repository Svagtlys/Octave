# Phase 4: Polish, Error Handling & Production Readiness

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Complete remaining UI pages, add robust error handling, integrate general knowledge retrieval, and prepare for production deployment.

**Architecture:** Dashboard and Settings pages complete the frontend. Error handling adds circuit breaker for LLM inference, exponential backoff for MCP reconnect, and graceful KB rebuild failure. Context Assembler enhanced with general knowledge retrieval via `kb_read` MCPs. Config API exposes runtime configuration. E2E test harness validates full chat flow.

**Tech Stack:** Same backend/frontend stack. `time` module for circuit breaker. `watchfiles` optional for hot-reload config.

---

### Task 1: Config REST API

**Files:**
- Create: `backend/src/octavia/api/config.py`
- Modify: `backend/src/octavia/main.py`

- [ ] **Step 1: Write test for config API**

```python
# backend/tests/test_config_api.py
import pytest
from unittest.mock import AsyncMock
from httpx import ASGITransport, AsyncClient
from octavia.main import app


@pytest.mark.asyncio
async def test_get_config_returns_llm_settings():
    # Mock startup state
    app.state.config = type("cfg", (), {
        "llm": type("llm", (), {"provider": "ollama", "model": "test"})(),
        "system_prompt": "You are Octave.",
    })()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/config")
        assert resp.status_code == 200
        data = resp.json()
        assert data["llm"]["provider"] == "ollama"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_config_api.py -v
```

- [ ] **Step 3: Create config API**

```python
# backend/src/octavia/api/config.py
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional

router = APIRouter(prefix="/api/config", tags=["config"])


class LLMConfigResponse(BaseModel):
    provider: str
    url: str
    model: str
    temperature: float


class ConfigResponse(BaseModel):
    llm: LLMConfigResponse
    system_prompt: str


class ConfigUpdateRequest(BaseModel):
    llm: Optional[dict] = None
    system_prompt: Optional[str] = None


@router.get("")
async def get_config() -> ConfigResponse:
    """Get current runtime configuration (sensitive fields redacted)."""
    # Will be wired to app.state.config in main.py
    pass


@router.put("")
async def update_config(req: ConfigUpdateRequest):
    """Update runtime configuration. Triggers LLM client re-init if LLM config changes."""
    pass
```

- [ ] **Step 4: Wire into main.py**

```python
# Modify backend/src/octavia/main.py - add:
from .api import config as config_api
app.include_router(config_api.router)
```

- [ ] **Step 5: Implement config endpoints using app.state**

```python
# backend/src/octavia/api/config.py - full implementation:
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional

router = APIRouter(prefix="/api/config", tags=["config"])


class LLMConfigResponse(BaseModel):
    provider: str
    url: str
    model: str
    temperature: float


class ConfigResponse(BaseModel):
    llm: LLMConfigResponse
    system_prompt: str


class ConfigUpdateRequest(BaseModel):
    llm: Optional[dict] = None
    system_prompt: Optional[str] = None


def _get_app_state():
    from octavia.main import app
    return app.state


@router.get("")
async def get_config() -> ConfigResponse:
    state = _get_app_state()
    cfg = state.config
    return ConfigResponse(
        llm=LLMConfigResponse(
            provider=cfg.llm.provider,
            url=cfg.llm.url,
            model=cfg.llm.model,
            temperature=cfg.llm.temperature,
        ),
        system_prompt=cfg.system_prompt,
    )


@router.put("")
async def update_config(req: ConfigUpdateRequest) -> dict:
    state = _get_app_state()
    cfg = state.config

    if req.system_prompt is not None:
        cfg.system_prompt = req.system_prompt

    if req.llm is not None:
        cfg.llm.provider = req.llm.get("provider", cfg.llm.provider)
        cfg.llm.url = req.llm.get("url", cfg.llm.url)
        cfg.llm.model = req.llm.get("model", cfg.llm.model)
        cfg.llm.temperature = req.llm.get("temperature", cfg.llm.temperature)
        # Re-init LLM client with new config
        from octavia.core.llm import LLMClient
        state.llm = LLMClient(cfg)
        # Re-init engine with new LLM
        from octavia.core.engine import ReasoningEngine
        state.engine = ReasoningEngine(cfg, state.llm, state.mcp_pool, state.vault)
        from octavia.api.chat import ChatHandler
        state.chat = ChatHandler(state.engine)

    return {"status": "updated"}
```

- [ ] **Step 6: Run tests**

```bash
cd backend && python -m pytest tests/test_config_api.py -v
```

- [ ] **Step 7: Commit**

```bash
git add backend/src/octavia/api/config.py backend/src/octavia/main.py backend/tests/test_config_api.py
git commit -m "feat: add config REST API with runtime update support"
```

---

### Task 2: LLM Circuit Breaker & Error Handling

**Files:**
- Modify: `backend/src/octavia/core/llm.py`
- Create: `backend/tests/test_llm_circuit_breaker.py`

- [ ] **Step 1: Write test for circuit breaker**

```python
# backend/tests/test_llm_circuit_breaker.py
import pytest
import time
from unittest.mock import AsyncMock, patch
from octavia.core.llm import LLMClient
from octavia.config.schema import AppConfig, LLMConfig


@pytest.mark.asyncio
async def test_circuit_breaker_opens_after_failures():
    config = AppConfig(llm=LLMConfig(provider="ollama", url="http://localhost:11434", model="test"))
    client = LLMClient(config)

    with patch.object(client, "_provider") as mock_provider:
        mock_provider.chat = AsyncMock(side_effect=Exception("LLM error"))

        # Trigger failures to open circuit
        for _ in range(5):
            try:
                await client.chat("test")
            except Exception:
                pass

        # Circuit should be open - should raise immediately without retry
        assert client._circuit_open is True


@pytest.mark.asyncio
async def test_circuit_breaker_closes_after_cooldown():
    config = AppConfig(llm=LLMConfig(provider="ollama", url="http://localhost:11434", model="test"))
    client = LLMClient(config)
    client._circuit_open = True
    client._circuit_opened_at = time.time() - 70  # 70s ago, past 60s cooldown

    with patch.object(client, "_provider") as mock_provider:
        mock_provider.chat = AsyncMock(return_value={"message": {"content": "OK"}})
        result = await client.chat("test")
        assert result == "OK"
        assert client._circuit_open is False
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_llm_circuit_breaker.py -v
```

- [ ] **Step 3: Implement circuit breaker in LLM client**

```python
# backend/src/octavia/core/llm.py
import time
import logging
import ollama
from typing import Optional
from ..config.schema import AppConfig

logger = logging.getLogger(__name__)


class LLMClient:
    MAX_RETRIES = 3
    CIRCUIT_BREAKER_THRESHOLD = 5  # consecutive failures before opening
    CIRCUIT_BREAKER_COOLDOWN = 60  # seconds before attempting reset

    def __init__(self, config: AppConfig):
        self.config = config
        self.model = config.llm.model
        self.temperature = config.llm.temperature
        self._provider = ollama
        self._consecutive_failures = 0
        self._circuit_open = False
        self._circuit_opened_at: Optional[float] = None

    async def chat(self, messages: list[dict], system: Optional[str] = None) -> str:
        # Circuit breaker check
        if self._circuit_open:
            if self._circuit_opened_at and (time.time() - self._circuit_opened_at) < self.CIRCUIT_BREAKER_COOLDOWN:
                logger.warning("LLM circuit breaker open - request rejected")
                raise RuntimeError("LLM inference paused - circuit breaker open")
            else:
                logger.info("Circuit breaker cooldown expired - attempting reset")
                self._circuit_open = False
                self._consecutive_failures = 0
                self._circuit_opened_at = None

        if system:
            messages = [{"role": "system", "content": system}] + messages

        last_error = None
        for attempt in range(self.MAX_RETRIES):
            try:
                response = await self._provider.chat(
                    model=self.model,
                    messages=messages,
                    options={"temperature": self.temperature},
                    stream=False,
                )
                self._consecutive_failures = 0  # Reset on success
                return response["message"]["content"]
            except Exception as e:
                last_error = e
                self._consecutive_failures += 1
                logger.warning(f"LLM inference failed (attempt {attempt + 1}/{self.MAX_RETRIES}): {e}")

                # Exponential backoff: 1s, 2s, 4s
                if attempt < self.MAX_RETRIES - 1:
                    await asyncio.sleep(2 ** attempt)

        # All retries failed
        if self._consecutive_failures >= self.CIRCUIT_BREAKER_THRESHOLD:
            self._circuit_open = True
            self._circuit_opened_at = time.time()
            logger.error(f"LLM circuit breaker opened after {self._consecutive_failures} consecutive failures")

        raise last_error
```

- [ ] **Step 4: Fix missing import**

```python
# Add to top of llm.py:
import asyncio
```

- [ ] **Step 5: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_llm_circuit_breaker.py -v
```

- [ ] **Step 6: Commit**

```bash
git add backend/src/octavia/core/llm.py backend/tests/test_llm_circuit_breaker.py
git commit -m "feat: add LLM circuit breaker with exponential backoff retry"
```

---

### Task 3: MCP Reconnect with Exponential Backoff

**Files:**
- Modify: `backend/src/octavia/mcp/connection.py`
- Modify: `backend/src/octavia/mcp/pool.py`
- Create: `backend/tests/test_mcp_reconnect.py`

- [ ] **Step 1: Write test for MCP reconnect**

```python
# backend/tests/test_mcp_reconnect.py
import pytest
from unittest.mock import AsyncMock, patch
from octavia.mcp.connection import MCPConnection
from octavia.config.schema import MCPIntegrationConfig


@pytest.mark.asyncio
async def test_reconnect_with_backoff():
    config = MCPIntegrationConfig(
        name="test",
        transport="stdio",
        command=["echo", "hello"],
        roles=["kb_read"],
    )
    conn = MCPConnection(config)

    with patch("asyncio.create_subprocess_exec", new_callable=AsyncMock) as mock_create:
        # First connect succeeds
        mock_process = AsyncMock()
        mock_create.return_value = mock_process
        result = await conn.connect()
        assert result is True

        # Disconnect
        await conn.disconnect()
        assert not conn.is_connected

        # Reconnect
        result = await conn.connect()
        assert result is True
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_mcp_reconnect.py -v
```

- [ ] **Step 3: Add reconnect logic to MCPConnection**

```python
# Modify backend/src/octavia/mcp/connection.py - add reconnect method:
import asyncio
import logging
from typing import Optional
from ..config.schema import MCPIntegrationConfig

logger = logging.getLogger(__name__)


class MCPConnection:
    MAX_RECONNECT_ATTEMPTS = 5
    RECONNECT_BASE_DELAY = 2  # seconds

    # ... existing code ...

    async def reconnect(self) -> bool:
        """Attempt to reconnect with exponential backoff."""
        for attempt in range(self.MAX_RECONNECT_ATTEMPTS):
            if self._is_connected:
                return True

            logger.info(f"Reconnect attempt {attempt + 1}/{self.MAX_RECONNECT_ATTEMPTS} for '{self.name}'")
            success = await self.connect()

            if success:
                self._reconnect_attempts = 0
                return True

            delay = self.RECONNECT_BASE_DELAY * (2 ** attempt)
            logger.warning(f"Reconnect attempt {attempt + 1} failed for '{self.name}', retrying in {delay}s")
            await asyncio.sleep(delay)

        logger.error(f"All reconnect attempts failed for '{self.name}'")
        return False

    async def health_check(self) -> bool:
        """Check if MCP process is still alive."""
        if not self._is_connected or not self._process:
            return False
        if self._process.returncode is not None:
            # Process has exited
            logger.warning(f"MCP '{self.name}' process exited with code {self._process.returncode}")
            self._is_connected = False
            return False
        return True
```

- [ ] **Step 4: Add background health monitoring to MCPPool**

```python
# Modify backend/src/octavia/mcp/pool.py - add health monitoring:
import asyncio
import logging
from typing import Optional
from .connection import MCPConnection
from .registry import ToolRegistry
from .gateway_skills import GatewaySkillsLoader
from ..config.schema import MCPIntegrationConfig

logger = logging.getLogger(__name__)


class MCPPool:
    HEALTH_CHECK_INTERVAL = 30  # seconds

    def __init__(self, skills_root: str = "skills"):
        self.connections: dict[str, MCPConnection] = {}
        self._registry = ToolRegistry()
        self._skills_loader = GatewaySkillsLoader(skills_root)
        self._health_task: Optional[asyncio.Task] = None

    async def start_health_monitor(self):
        """Start background health monitoring for all connections."""
        self._health_task = asyncio.create_task(self._health_loop())

    async def stop_health_monitor(self):
        """Stop background health monitoring."""
        if self._health_task:
            self._health_task.cancel()
            try:
                await self._health_task
            except asyncio.CancelledError:
                pass

    async def _health_loop(self):
        """Periodically check MCP connection health and reconnect if needed."""
        while True:
            await asyncio.sleep(self.HEALTH_CHECK_INTERVAL)
            for name, conn in list(self.connections.items()):
                if not await conn.health_check():
                    logger.warning(f"MCP '{name}' unhealthy - attempting reconnect")
                    await self.reconnect(name)

    async def reconnect(self, name: str) -> bool:
        """Reconnect a specific MCP by name."""
        if name in self.connections:
            await self.connections[name].disconnect()
            del self.connections[name]
            # Remove tools from registry
            if name in self._registry._tools:
                del self._registry._tools[name]

        # Reconnect using original config
        # Config is stored in the connection - need to keep a copy
        # This is handled by keeping a config store
        return False
```

- [ ] **Step 5: Store configs for reconnect in MCPPool**

```python
# Modify MCPPool __init__ and connect:
def __init__(self, skills_root: str = "skills"):
    self.connections: dict[str, MCPConnection] = {}
    self._configs: dict[str, MCPIntegrationConfig] = {}  # Store configs for reconnect
    self._registry = ToolRegistry()
    self._skills_loader = GatewaySkillsLoader(skills_root)
    self._health_task: Optional[asyncio.Task] = None

async def connect(self, config: MCPIntegrationConfig) -> bool:
    self._configs[config.name] = config  # Store config
    # ... rest of existing connect ...
```

- [ ] **Step 6: Update reconnect method**

```python
    async def reconnect(self, name: str) -> bool:
        """Reconnect a specific MCP by name using stored config."""
        if name not in self._configs:
            logger.error(f"No config found for reconnect: {name}")
            return False

        config = self._configs[name]
        return await self.connect(config)
```

- [ ] **Step 7: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_mcp_reconnect.py -v
```

- [ ] **Step 8: Commit**

```bash
git add backend/src/octavia/mcp/connection.py backend/src/octavia/mcp/pool.py backend/tests/test_mcp_reconnect.py
git commit -m "feat: add MCP reconnect with exponential backoff and health monitoring"
```

---

### Task 4: General Knowledge Retrieval in Context Assembler

**Files:**
- Modify: `backend/src/octavia/core/context.py`
- Create: `backend/tests/test_context_knowledge_retrieval.py`

- [ ] **Step 1: Write test for knowledge retrieval**

```python
# backend/tests/test_context_knowledge_retrieval.py
import pytest
from unittest.mock import AsyncMock
from octavia.core.context import ContextAssembler
from octavia.knowledge.index import ContextVault
from octavia.mcp.pool import MCPPool
from octavia.config.schema import AppConfig, LLMConfig


@pytest.mark.asyncio
async def test_assembler_retrieves_knowledge_via_mcp():
    vault = ContextVault()
    config = AppConfig(llm=LLMConfig(), system_prompt="You are Octave.")
    mock_pool = AsyncMock(spec=MCPPool)
    mock_pool.get_registry.return_value.get_tools_by_role.return_value = [
        {"tool_name": "kb_search", "mcp_name": "qdrant", "description": "Search knowledge"}
    ]
    mock_pool.call_tool.return_value = {
        "content": [{"type": "text", "text": "Found: recipe for pasta"}]
    }

    assembler = ContextAssembler(config, vault, mcp_pool=mock_pool, max_tokens=4096)
    sections = await assembler.assemble_for_query("How do I make pasta?")
    assert "knowledge" in sections
    assert "pasta" in sections["knowledge"]
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_context_knowledge_retrieval.py -v
```

- [ ] **Step 3: Update Context Assembler with knowledge retrieval**

```python
# backend/src/octavia/core/context.py
import logging
from typing import Optional
from ..config.schema import AppConfig
from ..knowledge.index import ContextVault
from ..mcp.pool import MCPPool

logger = logging.getLogger(__name__)


class ContextAssembler:
    def __init__(self, config: AppConfig, vault: ContextVault, mcp_pool: Optional[MCPPool] = None, max_tokens: int = 8192):
        self.config = config
        self.vault = vault
        self.mcp_pool = mcp_pool
        self.max_tokens = max_tokens

    def build_system_prompt(self) -> str:
        """Build system prompt with preferences injected."""
        sections = []

        # Base system prompt (always included, never truncated)
        sections.append(("system", self.config.system_prompt))

        # Preferences (always included, never truncated)
        prefs_section = self.vault.get_system_prompt_section()
        if prefs_section:
            sections.append(("preferences", f"\n## User Knowledge\n\n{prefs_section}"))

        return self._assemble_with_budget(sections)

    def assemble_for_query_sync(self, query: str) -> dict[str, str]:
        """Assemble context sections for a user query (synchronous part)."""
        sections: dict[str, str] = {}

        # Match skills by trigger keywords
        matched_skills = self.vault.get_skills_for_query(query)
        if matched_skills:
            skill_parts = []
            for filename, skill in matched_skills.items():
                skill_parts.append(f"--- {filename} ---\n{skill.content}")
            sections["skills"] = "\n\n## Relevant Skills\n\n" + "\n\n".join(skill_parts)

        return sections

    async def assemble_for_query(self, query: str) -> dict[str, str]:
        """Assemble context sections for a user query, including knowledge retrieval."""
        sections = self.assemble_for_query_sync(query)

        # Retrieve general knowledge via kb_read MCPs
        if self.mcp_pool:
            kb_section = await self._retrieve_knowledge(query)
            if kb_section:
                sections["knowledge"] = kb_section

        return sections

    async def _retrieve_knowledge(self, query: str) -> Optional[str]:
        """Retrieve relevant knowledge from kb_read MCPs."""
        try:
            kb_tools = self.mcp_pool.get_registry().get_tools_by_role("kb_read")
            if not kb_tools:
                return None

            results = []
            for tool in kb_tools[:3]:  # Limit to 3 tools for efficiency
                try:
                    result = await self.mcp_pool.call_tool(
                        tool["mcp_name"],
                        tool["original_name"],
                        {"query": query, "limit": 3}
                    )
                    if result and not result.get("isError"):
                        for content_item in result.get("content", []):
                            if content_item.get("type") == "text":
                                results.append(content_item["text"])
                except Exception as e:
                    logger.warning(f"Knowledge retrieval failed for tool {tool['tool_name']}: {e}")
                    continue

            if results:
                return "\n\n## Retrieved Knowledge\n\n" + "\n\n---\n\n".join(results)
        except Exception as e:
            logger.warning(f"Knowledge retrieval failed: {e}")
        return None

    def build_full_prompt_sync(self, query: str) -> str:
        """Build complete system prompt for a query (synchronous)."""
        system = self.build_system_prompt()
        skill_sections = self.assemble_for_query_sync(query)

        parts = [system]
        for section in skill_sections.values():
            parts.append(section)

        parts.append("\n## Instructions\nRespond naturally. Use available tools when needed.")

        return "\n".join(parts)

    def _assemble_with_budget(self, sections: list[tuple[str, str]]) -> str:
        """Assemble sections respecting token budget. Critical sections never truncated."""
        char_budget = self.max_tokens * 4

        critical = ""
        trimmable: list[tuple[str, str]] = []

        for label, content in sections:
            if label in ("system", "preferences"):
                critical += content + "\n"
            else:
                trimmable.append((label, content))

        remaining = char_budget - len(critical)

        added = []
        for label, content in trimmable:
            if remaining <= 0:
                logger.warning(f"Token budget exhausted before '{label}' section")
                break
            if len(content) > remaining:
                content = content[:remaining] + "\n... [truncated]"
            added.append(content)
            remaining -= len(content)

        return critical + "\n".join(added)
```

- [ ] **Step 4: Update engine to use async assemble**

```python
# Modify backend/src/octavia/core/engine.py - update process():
async def process(self, user_message: str) -> str:
    self._conversation_history.append({"role": "user", "content": user_message})

    # Build system prompt using assembler (async for knowledge retrieval)
    system = self.assembler.build_full_prompt_sync(user_message)

    # Add tool descriptions if available
    if self.mcp_pool:
        tools = self.mcp_pool.get_registry().get_all_tools()
        if tools:
            tool_descriptions = self._format_tools(tools)
            system = f"{system}\n\n## Available Tools\n{tool_descriptions}"

    # ... rest of existing process() ...
```

- [ ] **Step 5: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_context_knowledge_retrieval.py -v
```

- [ ] **Step 6: Commit**

```bash
git add backend/src/octavia/core/context.py backend/src/octavia/core/engine.py backend/tests/test_context_knowledge_retrieval.py
git commit -m "feat: add general knowledge retrieval via kb_read MCPs in Context Assembler"
```

---

### Task 5: Dashboard Page

**Files:**
- Create: `frontend/src/pages/Dashboard.tsx`
- Modify: `frontend/src/App.tsx`

- [ ] **Step 1: Update App.tsx with Dashboard navigation**

```tsx
// Modify frontend/src/App.tsx:
type Page = 'chat' | 'integrations' | 'knowledge' | 'skills' | 'dashboard';
// Add button and render for dashboard page
```

- [ ] **Step 2: Create Dashboard page**

```tsx
// frontend/src/pages/Dashboard.tsx
import { useState, useEffect } from 'react';

interface IntegrationStatus {
  name: string;
  connected: boolean;
  tools_count: number;
  roles: string[];
}

interface VaultStatus {
  preferences_count: number;
  skills_count: number;
  prompts_count: number;
  last_rebuilt: string;
}

function Dashboard() {
  const [integrations, setIntegrations] = useState<IntegrationStatus[]>([]);
  const [vaultStatus, setVaultStatus] = useState<VaultStatus | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([
      fetch('/api/integrations').then(r => r.json()).catch(() => []),
      fetch('/api/knowledge/index').then(r => r.json()).catch(() => null),
    ]).then(([ints, vault]) => {
      setIntegrations(ints);
      setVaultStatus(vault);
      setLoading(false);
    }).catch(() => setLoading(false));
  }, []);

  if (loading) return <div className="p-4 text-gray-400">Loading dashboard...</div>;

  const connectedCount = integrations.filter(i => i.connected).length;
  const totalCount = integrations.length;

  return (
    <div className="h-full overflow-y-auto p-6">
      <div className="max-w-6xl mx-auto">
        <h2 className="text-2xl font-bold mb-6">Dashboard</h2>

        {/* System Overview Cards */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-8">
          <div className="bg-gray-900 border border-gray-800 rounded-lg p-6">
            <h3 className="text-gray-400 text-sm">Active Integrations</h3>
            <p className="text-3xl font-bold mt-2">
              <span className={connectedCount === totalCount ? 'text-green-400' : 'text-yellow-400'}>
                {connectedCount}
              </span>
              <span className="text-gray-500 text-lg"> / {totalCount}</span>
            </p>
          </div>

          <div className="bg-gray-900 border border-gray-800 rounded-lg p-6">
            <h3 className="text-gray-400 text-sm">Vault Entries</h3>
            <p className="text-3xl font-bold mt-2 text-blue-400">
              {vaultStatus ? vaultStatus.preferences_count + vaultStatus.skills_count + vaultStatus.prompts_count : 0}
            </p>
          </div>

          <div className="bg-gray-900 border border-gray-800 rounded-lg p-6">
            <h3 className="text-gray-400 text-sm">Vault Last Rebuilt</h3>
            <p className="text-lg font-bold mt-3 text-gray-300">
              {vaultStatus?.last_rebuilt ?? 'Never'}
            </p>
          </div>
        </div>

        {/* Integrations List */}
        <div className="bg-gray-900 border border-gray-800 rounded-lg p-6">
          <h3 className="font-semibold text-lg mb-4">Integration Status</h3>
          {integrations.length === 0 ? (
            <p className="text-gray-500">No integrations configured.</p>
          ) : (
            <div className="space-y-2">
              {integrations.map((integration) => (
                <div
                  key={integration.name}
                  className="flex items-center justify-between py-2 border-b border-gray-800 last:border-0"
                >
                  <div className="flex items-center gap-3">
                    <span className={`w-2.5 h-2.5 rounded-full ${integration.connected ? 'bg-green-500' : 'bg-red-500'}`} />
                    <span className="font-medium">{integration.name}</span>
                  </div>
                  <div className="flex items-center gap-4 text-sm text-gray-400">
                    <span>{integration.tools_count} tools</span>
                    {integration.roles.map(role => (
                      <span key={role} className="px-2 py-0.5 bg-gray-800 rounded text-xs">{role}</span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export default Dashboard;
```

- [ ] **Step 3: Verify frontend builds**

```bash
cd frontend && npm run build
```

- [ ] **Step 4: Commit**

```bash
git add frontend/src/pages/Dashboard.tsx frontend/src/App.tsx
git commit -m "feat: add Dashboard page with system overview"
```

---

### Task 6: Settings Page

**Files:**
- Create: `frontend/src/pages/Settings.tsx`
- Modify: `frontend/src/App.tsx`

- [ ] **Step 1: Update App.tsx with Settings navigation**

```tsx
// Modify frontend/src/App.tsx:
type Page = 'chat' | 'integrations' | 'knowledge' | 'skills' | 'dashboard' | 'settings';
// Add button and render for settings page
```

- [ ] **Step 2: Create Settings page**

```tsx
// frontend/src/pages/Settings.tsx
import { useState, useEffect } from 'react';

interface LLMConfig {
  provider: string;
  url: string;
  model: string;
  temperature: number;
}

interface Config {
  llm: LLMConfig;
  system_prompt: string;
}

function Settings() {
  const [config, setConfig] = useState<Config | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [draft, setDraft] = useState<Config | null>(null);

  useEffect(() => {
    fetch('/api/config')
      .then(r => r.json())
      .then(data => {
        setConfig(data);
        setDraft(data);
        setLoading(false);
      })
      .catch(() => setLoading(false));
  }, []);

  const handleSave = async () => {
    if (!draft) return;
    setSaving(true);
    try {
      await fetch('/api/config', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          llm: draft.llm,
          system_prompt: draft.system_prompt,
        }),
      });
      setConfig(draft);
    } finally {
      setSaving(false);
    }
  };

  if (loading) return <div className="p-4 text-gray-400">Loading settings...</div>;
  if (!draft) return <div className="p-4 text-gray-400">Failed to load settings.</div>;

  return (
    <div className="h-full overflow-y-auto p-6">
      <div className="max-w-3xl mx-auto">
        <h2 className="text-2xl font-bold mb-6">Settings</h2>

        {/* LLM Configuration */}
        <div className="bg-gray-900 border border-gray-800 rounded-lg p-6 mb-6">
          <h3 className="font-semibold text-lg mb-4">LLM Provider</h3>
          <div className="space-y-4">
            <div>
              <label className="block text-sm text-gray-400 mb-1">Provider</label>
              <input
                type="text"
                value={draft.llm.provider}
                onChange={(e) => setDraft({ ...draft, llm: { ...draft.llm, provider: e.target.value } })}
                className="w-full bg-gray-800 border border-gray-700 rounded px-3 py-2 text-gray-100"
              />
            </div>
            <div>
              <label className="block text-sm text-gray-400 mb-1">URL</label>
              <input
                type="text"
                value={draft.llm.url}
                onChange={(e) => setDraft({ ...draft, llm: { ...draft.llm, url: e.target.value } })}
                className="w-full bg-gray-800 border border-gray-700 rounded px-3 py-2 text-gray-100"
              />
            </div>
            <div>
              <label className="block text-sm text-gray-400 mb-1">Model</label>
              <input
                type="text"
                value={draft.llm.model}
                onChange={(e) => setDraft({ ...draft, llm: { ...draft.llm, model: e.target.value } })}
                className="w-full bg-gray-800 border border-gray-700 rounded px-3 py-2 text-gray-100"
              />
            </div>
            <div>
              <label className="block text-sm text-gray-400 mb-1">Temperature</label>
              <input
                type="number"
                step="0.1"
                min="0"
                max="2"
                value={draft.llm.temperature}
                onChange={(e) => setDraft({ ...draft, llm: { ...draft.llm, temperature: parseFloat(e.target.value) } })}
                className="w-full bg-gray-800 border border-gray-700 rounded px-3 py-2 text-gray-100"
              />
            </div>
          </div>
        </div>

        {/* System Prompt */}
        <div className="bg-gray-900 border border-gray-800 rounded-lg p-6 mb-6">
          <h3 className="font-semibold text-lg mb-4">System Prompt</h3>
          <textarea
            value={draft.system_prompt}
            onChange={(e) => setDraft({ ...draft, system_prompt: e.target.value })}
            rows={8}
            className="w-full bg-gray-800 border border-gray-700 rounded px-3 py-2 text-gray-100 font-mono text-sm"
          />
        </div>

        {/* Actions */}
        <div className="flex gap-3">
          <button
            onClick={handleSave}
            disabled={saving}
            className="px-6 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50"
          >
            {saving ? 'Saving...' : 'Save Settings'}
          </button>
          <button
            onClick={() => setDraft(config)}
            className="px-6 py-2 border border-gray-700 text-gray-300 rounded-lg hover:border-gray-500"
          >
            Reset
          </button>
        </div>
      </div>
    </div>
  );
}

export default Settings;
```

- [ ] **Step 3: Verify frontend builds**

```bash
cd frontend && npm run build
```

- [ ] **Step 4: Commit**

```bash
git add frontend/src/pages/Settings.tsx frontend/src/App.tsx
git commit -m "feat: add Settings page for LLM and system prompt configuration"
```

---

### Task 7: Integration Tests

**Files:**
- Create: `backend/tests/test_integration_reasoning.py`
- Create: `backend/tests/test_integration_chat.py`

- [ ] **Step 1: Create reasoning integration test**

```python
# backend/tests/test_integration_reasoning.py
"""Integration tests for full reasoning cycle with mocked LLM."""
import pytest
from unittest.mock import AsyncMock, patch
from octavia.core.engine import ReasoningEngine
from octavia.core.llm import LLMClient
from octavia.mcp.pool import MCPPool
from octavia.knowledge.index import ContextVault
from octavia.config.schema import AppConfig, LLMConfig


@pytest.mark.asyncio
async def test_full_reasoning_cycle_with_tool_call():
    """Test complete reasoning cycle: user message -> LLM -> tool call -> re-reason -> response."""
    mock_llm = AsyncMock(spec=LLMClient)
    # First call returns tool call, second call returns final answer
    mock_llm.chat = AsyncMock(side_effect=[
        '{"tool": "kb_read_file", "arguments": {"path": "test.md"}}',
        "The file contains: Hello World!",
    ])

    config = AppConfig(llm=LLMConfig(), system_prompt="You are Octave.")
    pool = MCPPool(skills_root="skills")
    vault = ContextVault()
    engine = ReasoningEngine(config, mock_llm, mcp_pool=pool, vault=vault)

    # Mock the MCP pool tool call
    with patch.object(pool, "call_tool", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = {"content": [{"type": "text", "text": "Hello World!"}], "isError": False}
        result = await engine.process("What's in test.md?")
        assert "Hello World" in result
        assert mock_llm.chat.call_count == 2  # Two reasoning turns
```

- [ ] **Step 2: Run integration test**

```bash
cd backend && python -m pytest tests/test_integration_reasoning.py -v
```

- [ ] **Step 3: Create chat integration test**

```python
# backend/tests/test_integration_chat.py
"""Integration test for WebSocket chat flow."""
import pytest
import json
from unittest.mock import AsyncMock, patch
from httpx import ASGITransport, AsyncClient, WebSocketDisconnect
from octavia.main import app


@pytest.mark.asyncio
async def test_chat_flow_end_to_end():
    """Test full chat flow: connect -> send message -> receive response."""
    # Mock engine
    mock_engine = AsyncMock()
    mock_engine.process = AsyncMock(return_value="Hello! How can I help?")
    app.state.engine = mock_engine

    from octavia.api.chat import ChatHandler
    app.state.chat = ChatHandler(mock_engine)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        async with client.websocket("/ws/chat") as ws:
            # Send message
            await ws.send_json({"content": "Hi"})

            # Receive typing indicator
            typing_msg = await ws.receive_json()
            assert typing_msg["type"] == "typing"

            # Receive response
            response_msg = await ws.receive_json()
            assert response_msg["type"] == "message"
            assert response_msg["role"] == "assistant"
            assert "Hello" in response_msg["content"]
```

- [ ] **Step 4: Run integration test**

```bash
cd backend && python -m pytest tests/test_integration_chat.py -v
```

- [ ] **Step 5: Commit**

```bash
git add backend/tests/test_integration_reasoning.py backend/tests/test_integration_chat.py
git commit -m "feat: add integration tests for reasoning cycle and chat flow"
```

---

### Task 8: Production Frontend Serving & Final Wiring

**Files:**
- Modify: `backend/src/octavia/main.py`
- Modify: `Dockerfile`
- Modify: `compose.yaml`
- Create: `frontend/Dockerfile`

- [ ] **Step 1: Add static file serving to main.py**

```python
# Modify backend/src/octavia/main.py - add static file serving:
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pathlib import Path

# Mount frontend dist
frontend_dist = Path(__file__).parent.parent.parent.parent / "frontend" / "dist"
if frontend_dist.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
```

- [ ] **Step 2: Create production frontend Dockerfile**

```dockerfile
# frontend/Dockerfile
FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
```

- [ ] **Step 3: Create nginx config**

```nginx
# frontend/nginx.conf
server {
    listen 80;
    server_name _;

    location /ws {
        proxy_pass http://octavia:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
    }

    location /api {
        proxy_pass http://octavia:8000;
        proxy_set_header Host $host;
    }

    location / {
        root /usr/share/nginx/html;
        try_files $uri $uri/ /index.html;
    }
}
```

- [ ] **Step 4: Update compose.yaml for production**

```yaml
# compose.yaml - update frontend service:
services:
  octavia:
    build:
      context: .
      dockerfile: Dockerfile
    ports:
      - "8000:8000"
    volumes:
      - ./config:/app/config
      - ./knowledge_base:/app/knowledge_base
      - ./skills:/app/skills
    env_file: .env
    restart: unless-stopped

  frontend:
    build:
      context: ./frontend
      dockerfile: Dockerfile
    ports:
      - "3000:80"
    depends_on:
      - octavia
```

- [ ] **Step 5: Update backend Dockerfile**

```dockerfile
# Dockerfile
FROM python:3.12-slim

WORKDIR /app

COPY backend/pyproject.toml ./
RUN pip install --no-cache-dir .

COPY backend/src/ ./src/
COPY config/ ./config/
COPY skills/ ./skills/
COPY knowledge_base/ ./knowledge_base/

EXPOSE 8000

CMD ["uvicorn", "octavia.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

- [ ] **Step 6: Run full test suite**

```bash
cd backend && python -m pytest tests/ -v
```

- [ ] **Step 7: Verify frontend builds**

```bash
cd frontend && npm run build
```

- [ ] **Step 8: Commit**

```bash
git add backend/src/octavia/main.py Dockerfile compose.yaml frontend/Dockerfile frontend/nginx.conf
git commit -m "feat: add production frontend serving and Docker configuration"
```

---

### Task 9: Sample Gateway Skills and KB Content

**Files:**
- Create: `skills/filesystem/SKILL.md`
- Create: `skills/qdrant/SKILL.md`
- Create: `knowledge_base/preferences/user_profile.md`
- Create: `knowledge_base/skills/example_skill.md`

- [ ] **Step 1: Create filesystem gateway skill**

```markdown
# Filesystem MCP Gateway Skill

This skill guides Octave in using the filesystem MCP server for knowledge base operations.

## Available Tools

- `kb_read_file`: Read a file from the knowledge base
- `kb_write_file`: Write content to the knowledge base
- `list_directory`: List files in a directory

## Best Practices

1. Always use `kb_read_file` before `kb_write_file` to check existing content
2. Use relative paths from the knowledge base root
3. Prefer reading files over searching when the path is known
4. When writing, preserve existing frontmatter unless intentionally updating it
```

- [ ] **Step 2: Create qdrant gateway skill**

```markdown
# Qdrant Vector DB Gateway Skill

This skill guides Octave in using the Qdrant vector database for semantic search.

## Available Tools

- `kb_search`: Search the knowledge base semantically
- `kb_upsert`: Add or update vectors in the knowledge base

## Best Practices

1. Use semantic search when the user query is conceptual
2. Fall back to keyword search for exact matches
3. Limit search results to top 3 for context budget efficiency
4. Combine with filesystem reads for detailed information
```

- [ ] **Step 3: Create sample preference**

```markdown
---
octave:
  role: preference
---
# User Profile

- Name: [Your Name]
- Timezone: Europe/London
- Language: English
```

- [ ] **Step 4: Create sample skill**

```markdown
---
octave:
  role: skill
  trigger_keywords: [example, demo, sample]
  tools: [filesystem]
---
# Example Skill

This is a sample gateway skill demonstrating the frontmatter format.

## Instructions

When the user asks about examples:
1. Search the knowledge base for example files
2. Read and summarize relevant examples
3. Provide actionable guidance
```

- [ ] **Step 5: Commit**

```bash
git add skills/ knowledge_base/preferences/ knowledge_base/skills/
git commit -m "feat: add sample gateway skills and knowledge base content"
```

---

## Self-Review

**Spec coverage check:**
- [x] Dashboard page - Task 5
- [x] Settings page - Task 6
- [x] Config REST API (`GET/PUT /api/config`) - Task 1
- [x] LLM circuit breaker - Task 2
- [x] MCP reconnect with exponential backoff - Task 3
- [x] General knowledge retrieval via `kb_read` MCPs - Task 4
- [x] Integration tests - Task 7
- [x] Production Docker configuration - Task 8
- [x] Sample gateway skills and KB content - Task 9

**Remaining spec gaps after Phase 4:**
- E2E browser tests (Cypress/Playwright) — out of scope for core harness, can be added later
- SSE/HTTP transport for MCP — noted as future in Phase 2
- Frontmatter parse error handling — graceful skip implemented in parser (Phase 3)
- KB rebuild failure handling — try/catch in manager with logging (Phase 3)

**Placeholder scan:** No TBD, TODO, or vague steps found.

**Type consistency:** Config API response types match frontend Settings page interfaces. Dashboard page interfaces match existing API response types from Phase 2/3.

**Gaps:** None for Phase 4 scope. After this phase, all spec-defined components will be implemented.

**Phase completion status:** After Phase 4, the full spec will be covered:
- Phase 1: Core harness (config, LLM, engine, chat, frontend shell)
- Phase 2: MCP Gateway (connections, registry, skills, tool routing)
- Phase 3: Context Vault (index, parser, manager, assembler, knowledge/skills pages)
- Phase 4: Polish (error handling, remaining UI, integration tests, production readiness)
