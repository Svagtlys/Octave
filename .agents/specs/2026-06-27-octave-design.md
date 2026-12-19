# Octave - Design Specification

**Date:** 2026-06-27
**Status:** Approved
**Author:** Architect Session

---

## Overview

Octave is a local-first agent harness that acts as a proactive personal assistant. It gathers, sorts, stores, and presents knowledge to improve the user's life — both reactively (through a chat interface) and proactively (through scheduled polling and event-driven automation via external tools like n8n).

Octave is intentionally bare-bones: it is the **glue** tying together pluggable MCP (Model Context Protocol) servers. It makes autonomous decisions about what to do and when, but delegates all execution to connected MCP servers.

### Core Principles

- **Local-first:** All data stays on-prem. Minimal external API calls.
- **MCP as the universal abstraction:** Every integration — filesystem, vector DB, camera, email, automation — connects via MCP.
- **Swappable components:** No built-in scheduler, no built-in file watcher, no built-in vector DB. Everything is an MCP server connected through configuration.
- **User-owned knowledge:** KB is the external data store (filesystem, vector DB, etc.) managed by MCP servers. The user owns this data but it lives outside Octave.
- **Context Vault:** The in-harness index containing only content injected into LLM context (preferences, skills, prompts). Built by the KB Manager from tagged KB content. Presented as markdown in the web UI for review and editing.

---

## System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                     External MCP Servers                    │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌────────────┐  │
│  │ Filesys  │  │  Vector  │  │ Camera   │  │   n8n      │  │
│  │   MCP    │  │    DB    │  │   MCP    │  │   MCP      │  │
│  └────┬─────┘  └────┬─────┘  └────┬─────┘  └────┬───────┘  │
└───────┼─────────────┼─────────────┼──────────────┼──────────┘
        │             │             │              │
        ▼             ▼             ▼              ▼
┌─────────────────────────────────────────────────────────────┐
│                      Octave Backend                         │
│  ┌──────────────────────────────────────────────────────┐   │
│  │                    MCP Gateway                       │   │
│  │  - Connection pool (StdIO/HTTP/SSE)                  │   │
│  │  - Tool registry (custom names/descriptions)         │   │
│  │  - Gateway skill loader                              │   │
│  │  - Role tagging (kb_read, kb_write, scheduled, etc.) │   │
│  └──────────────────┬───────────────────────────────────┘   │
│                     │                                       │
│         ┌───────────┴───────────┐                           │
│         ▼                       ▼                           │
│  ┌──────────────┐        ┌──────────────┐                  │
│  │ Context      │───────▶│ Context Vault│                  │
│  │ Assembler    │        │ Manager      │                  │
│  │              │        │ (Indexer)    │                  │
│  │ - Load prefs │        │ - Scan KB    │                  │
│  │ - Load skills│        │ - Parse tags │                  │
│  │ - Retrieve   │        │ - Build vault│                  │
│  │   knowledge  │        │ - Expose     │                  │
│  │ - Attach gw  │        │   rebuild    │                  │
│  │   skills     │        │   tools      │                  │
│  └──────┬───────┘        └──────────────┘                  │
│         ▼                                                  │
│  ┌──────────────┐                                          │
│  │ Reasoning    │                                          │
│  │ Engine       │                                          │
│  │              │                                          │
│  │ - Assemble   │                                          │
│  │   context    │                                          │
│  │ - LLM infer  │                                          │
│  │ - Execute    │                                          │
│  │   tools      │                                          │
│  │ - Multi-turn │                                          │
│  │   loop       │                                          │
│  └──────┬───────┘                                          │
│         │                                                  │
│  ┌──────┴───────┐                                          │
│  │ REST/WS API  │                                          │
│  └──────┬───────┘                                          │
└─────────┼──────────────────────────────────────────────────┘
          │
          ▼
┌──────────────────┐
│  Octave Frontend │
│  (Web UI)        │
│  - Chat          │
│  - Integrations  │
│  - Knowledge     │
│  - Skills        │
│  - Dashboard     │
│  - Settings      │
└──────────────────┘
```

### Data Flows

**Reactive (User Query):**
1. User sends message via Web UI
2. Reasoning Engine requests context from Context Assembler
3. Context Assembler loads preferences, relevant skills, retrieves knowledge via `kb_read` MCPs
4. Assembled prompt sent to LLM
5. LLM responds with message or tool calls
6. Tool calls routed through MCP Gateway to appropriate MCP servers
7. Results fed back into reasoning loop until final response
8. Response delivered to user via Web UI

**Proactive (Automated Events):**
1. External automation (n8n) polls MCP servers on schedule or reacts to webhooks
2. Automation sends events to Octave via WebSocket or HTTP endpoint
3. Reasoning Engine processes event, assembles context, reasons with LLM
4. Engine decides action: notify user, write to KB, call MCP tool, schedule future action
5. If scheduling needed, engine tells n8n (via n8n MCP) to create/trigger workflow

---

## Core Components

### 1. MCP Gateway

Manages all MCP server connections and tool routing.

**Responsibilities:**
- Start, stop, restart MCP servers (StdIO, HTTP, SSE transport)
- Maintain tool registry with custom names and descriptions per connection
- Load and cache gateway skills for each MCP
- Tag MCPs with functional roles
- Route tool calls to correct MCP connection

**Functional Roles:**

| Role | Description | Example |
|------|-------------|---------|
| `kb_read` | Tools that retrieve knowledge | FS `read_file`, VDB `search` |
| `kb_write` | Tools that persist knowledge | FS `write_file` |

All other MCP tools are available for the LLM to call on demand. Scheduling and event-driven triggers are delegated to external automation (n8n, Home Assistant, etc.).

**Key Interface:**
```python
class MCPPool:
    async def connect(config: MCPConfig) -> MCPConnection
    async def disconnect(name: str)
    async def call_tool(connection: str, tool: str, args: dict) -> ToolResult
    def get_registry() -> ToolRegistry
    def get_gateway_skills(connection: str) -> list[Skill]
```

### 2. Context Assembler

Builds the LLM prompt from available knowledge, skills, and preferences.

**Assembly Order:**
1. Base system prompt (Octave identity, core instructions)
2. Auto-loaded preferences (from KB `preferences/` index)
3. Auto-loaded skills/subagents (from KB `skills/` index, filtered by trigger keywords)
4. Retrieved knowledge (semantic/keyword search via `kb_read` MCPs)
5. Relevant gateway skills (based on tools likely to be used)
6. User message or event context

**Token Budget Management:**
- Hard limit on total context size
- Truncate oldest retrieved knowledge first when over budget
- Preferences and skills are never truncated (always included)

### 3. Reasoning Engine

The decision-maker. Sends assembled context to LLM, interprets response, executes actions.

**Execution Loop:**
```
Event → Assemble Context → LLM Inference → Parse Response
  → If tool calls: Execute via MCP Gateway → Get Results → Re-reason (loop)
  → If message: Deliver to user via API
  → If deferred action: Emit event for external automation
```

**Safety Constraints:**
- Max tool call depth: 10 per reasoning cycle
- Timeout: 30 seconds per reasoning cycle
- Max 3 retry attempts for LLM inference failures

### 4. Context Vault Manager

Passive indexer. Scans KB via configured MCP tools, builds the **Context Vault** (in-harness index of content to inject into LLM context), and serves it to the Context Assembler. **Does not modify external KB files.**

**Context Vault:** The in-memory index containing only content that will be injected into LLM context. Populated from KB content tagged as `preferences`, `skills`, or `prompts`. General knowledge is NOT vaulted — it is searched on-demand by the LLM via `kb_read` MCPs. The Context Vault is presented as markdown in the web UI, allowing the user to review what Octave has loaded into its context.

**Exposed MCP Tools:**
```
octavia_kb_rebuild
  Description: "Full rebuild of the Context Vault from the knowledge base"
  Params: {}

octavia_kb_partial_rebuild
  Description: "Rebuild Context Vault for specific sections or files"
  Params:
    sections: ["preferences", "skills", "prompts"]
    files: ["path/to/file.md"]
    paths: ["preferences/", "skills/cooking/"]
```

**Vault Structure (in-memory):**
```python
class ContextVault:
    prompt_injections: dict[str, str]   # preferences -> content (auto-inject system prompt)
    skills: dict[str, SkillMetadata]    # skills -> {content, trigger_keywords, tools}
    prompts: dict[str, str]             # reusable prompt templates
```

**Tagging Detection (multiple signals):**
- Directory convention: `preferences/*`, `skills/*`, `prompts/*`, `general/*`
- Frontmatter: `---\noctave:\n  role: skill\n---`
- Only content tagged as `preferences`, `skills`, or `prompts` enters the Context Vault. `general/` is searched on-demand by the LLM via `kb_read` MCPs.

**Rebuild Triggers:**
- On startup: automatic full rebuild
- External: via `octavia_kb_rebuild` or `octavia_kb_partial_rebuild` tools (called by n8n, Home Assistant, or manual trigger)

### 5. REST/WS API

Backend HTTP and WebSocket endpoints for frontend communication.

**Endpoints:**
- `WS /ws/chat` — Real-time chat with Octave
- `GET /api/integrations` — List connected MCPs
- `POST /api/integrations` — Add MCP connection
- `DELETE /api/integrations/:name` — Remove MCP connection
- `PUT /api/integrations/:name` — Update MCP config
- `GET /api/knowledge/index` — View KB index status
- `POST /api/knowledge/rebuild` — Trigger KB rebuild
- `GET /api/config` — Get current configuration
- `PUT /api/config` — Update configuration

### 6. Web UI (Frontend)

**Pages:**
1. **Chat** — Primary single interaction point. Real-time conversation. Shows tool calls being made.
2. **Integrations** — List connected MCPs. Add/remove/configure. Edit tool overrides and gateway skills.
3. **Knowledge** — Browser for KB filesystem. Edit markdown files. View index status. Trigger rebuild.
4. **Skills** — Editor for gateway skills. Create new skills with trigger keywords and tool bindings.
5. **Dashboard** — Overview of active integrations, recent actions, system health.
6. **Settings** — LLM provider config, system prompt, Octave preferences.

**Tech Stack:**
- Framework: React + Vite
- State: Zustand
- API: WebSocket for chat, REST for config
- Styling: Tailwind CSS

---

## Configuration Model

Main config file: `config/octave.yaml`

```yaml
# LLM Inference Provider
llm:
  provider: "ollama"
  url: "http://localhost:11434"
  model: "qwen3-235b-a22b"
  temperature: 0.7

# Base system identity
system_prompt: |
  You are Octave, a proactive personal assistant living in your ward's home.
  Your job is to gather knowledge and surface it at the right time...

# MCP Integrations
integrations:
  - name: "filesystem"
    transport: "stdio"
    command: ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/knowledge_base"]
    roles: ["kb_read", "kb_write"]
    tool_overrides:
      read_file:
        name: "kb_read_file"
        description: "Read a file from the knowledge base"
      write_file:
        name: "kb_write_file"
        description: "Write content to the knowledge base"
    gateway_skill: "skills/filesystem/SKILL.md"

  - name: "qdrant"
    transport: "stdio"
    command: ["python", "-m", "mcp_qdrant_server"]
    env:
      QDRANT_URL: "http://localhost:6333"
    roles: ["kb_read"]
    gateway_skill: "skills/qdrant/SKILL.md"

  - name: "n8n"
    transport: "stdio"
    command: ["npx", "-y", "@n8n/mcp-server"]
    env:
      N8N_URL: "http://localhost:5678"
      N8N_API_KEY: "${N8N_API_KEY}"
    roles: ["on_demand"]
    gateway_skill: "skills/n8n/SKILL.md"

# Knowledge Manager
knowledge_manager:
  kb_root: "/knowledge_base"
  scan_tools:
    - mcp: "filesystem"
      tool: "list_directory"
      params: { path: "{{kb_root}}" }
  read_tools:
    - mcp: "filesystem"
      tool: "read_file"
      params_template: { path: "{{kb_root}}/{{file_path}}" }
  search_tools:
    - mcp: "qdrant"
      tool: "search"
      strategy: "semantic"
    - mcp: "filesystem"
      tool: "grep"
      strategy: "keyword"
```

---

## Knowledge Base vs Context Vault

**Knowledge Base (External):** The raw data store managed by MCP servers. Could be a filesystem directory, a vector DB, or both. Octave does not own this data — it reads from it via configured MCP tools.

```
knowledge_base/           # Example: filesystem MCP pointing here
├── preferences/          # Tagged for Context Vault injection
│   ├── user_profile.md
│   └── house_layout.md
├── skills/               # Tagged for Context Vault injection
│   ├── cooking_assistant.md
│   └── fitness_tracker.md
├── prompts/              # Tagged for Context Vault injection
│   └── email_summary.md
└── general/              # NOT vaulted - searched on-demand via MCP tools
    ├── recipes/
    ├── medical/
    └── notes/
```

**Context Vault (In-Harness):** The index of content loaded into Octave for LLM context injection. Built from KB content tagged as `preferences`, `skills`, or `prompts`. Presented as markdown in the web UI.

```
Context Vault (in-memory, presented as markdown in UI)
├── prompt_injections/    # From preferences/ - injected into every system prompt
│   ├── user_profile.md
│   └── house_layout.md
├── skills/               # From skills/ - loaded when trigger keywords match
│   ├── cooking_assistant.md
│   └── fitness_tracker.md
└── prompts/              # From prompts/ - reusable template fragments
    └── email_summary.md
```

**Frontmatter convention for tagging:**
```markdown
---
octave:
  role: skill
  trigger_keywords: ["cooking", "recipe", "meal"]
  tools: ["filesystem", "calendar"]
---
# Cooking Assistant
Gateway skill content...
```

---

## Error Handling

| Failure Type | Strategy |
|---|---|
| MCP connection lost | Exponential backoff reconnect, mark tools unavailable, UI red indicator |
| LLM inference fails | Retry 3x with backoff, then return error to user |
| LLM persistent failure | Circuit breaker: pause inference 60s after N consecutive failures |
| KB rebuild fails | Keep existing index, log error, alert via UI |
| Frontmatter parse error | Skip file, log warning, continue scanning |
| Reasoning loop timeout | Cancel LLM request, return partial result or error message |

---

## Testing Strategy

| Level | Scope |
|---|---|
| Unit | Context assembler prompt assembly, KB index parsing, tool routing |
| Integration | Full reasoning cycle with mocked LLM, MCP connection lifecycle, KB rebuild |
| E2E | Chat flow end-to-end, integration config add/remove |

---

## Project Structure

```
octave/
├── backend/
│   ├── pyproject.toml
│   └── src/octavia/
│       ├── __init__.py
│       ├── main.py                 # Entry point, FastAPI app
│       ├── core/
│       │   ├── engine.py           # Reasoning engine
│       │   ├── context.py          # Context assembler
│       │   └── loop.py             # Execution loop
│       ├── mcp/
│       │   ├── pool.py             # MCP connection pool
│       │   ├── registry.py         # Tool registry
│       │   ├── gateway_skills.py   # Gateway skill loader
│       │   └── connection.py       # Single MCP connection
│       ├── knowledge/
│       │   ├── manager.py          # KB indexer
│       │   ├── index.py            # In-memory index structure
│       │   └── parser.py           # Frontmatter/tag parser
│       ├── api/
│       │   ├── chat.py             # WebSocket chat endpoint
│       │   ├── config.py           # REST config endpoints
│       │   └── tools.py            # REST tool/integration endpoints
│       └── config/
│           ├── loader.py           # Config loading
│           └── schema.py           # Pydantic config schema
├── frontend/
│   ├── package.json
│   ├── vite.config.ts
│   └── src/
│       ├── main.tsx
│       ├── App.tsx
│       ├── pages/
│       │   ├── Chat.tsx
│       │   ├── Integrations.tsx
│       │   ├── Knowledge.tsx
│       │   ├── Skills.tsx
│       │   ├── Dashboard.tsx
│       │   └── Settings.tsx
│       ├── components/
│       ├── hooks/
│       │   ├── useChat.ts
│       │   └── useConfig.ts
│       └── types/
│           └── api.ts
├── skills/                         # Gateway skills (user-editable)
├── knowledge_base/                 # User knowledge (markdown)
├── config/
│   └── octave.yaml                 # Main configuration
├── compose.yaml                    # Local dev stack
├── Dockerfile                      # Production build
└── docs/
    └── superpowers/specs/
```

---

## Out of Scope (Future Considerations)

- Multi-user support
- Cloud deployment mode
- Built-in scheduler (delegated to external MCP servers)
- Built-in file watcher (delegated to external MCP servers)
- Built-in vector DB (connected as MCP server)
- Mobile app (Web UI is responsive PWA)
