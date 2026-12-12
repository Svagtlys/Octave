# Availability Tier View — Agent Tools Page — Design (Issue #185)

> Branch: `feature/availability-tier-view-tool-explorer` · Draft PR: [#192](https://github.com/Svagtlys/Octave/pull/192)
> Approved: 2026-12-09 (brainstorming session, maintainer sign-off per section)
> Settled model: [ADR 0003](../../docs/adr/0003-derived-tool-availability-model.md) — rejected options are not re-litigated here.
> Depends on: [#182 availability policy](2026-12-04-injected-vs-searchable-tool-availability-design.md) (the classifier + flag),
> [#187 agent management](2026-12-05-agent-management-and-selection-design.md) (the Agents page + API),
> [#49 tool explorer](2026-12-01-mcp-tool-explorer-design.md) (the per-server schema page this view links into).

## Problem & Scope

ADR 0003's tiers (*injected* vs *searchable*) are computed per agent per turn inside
`DefaultTurnRunner`, but nothing surfaces them: a maintainer tuning an agent's capability
tags or the `tools_default_searchable` flag cannot see which fleet tools that agent will
actually receive. This ticket adds that observability — a per-agent availability view:

- **Backend:** `GET /api/agents/{agent_id}/tool-availability` — agent × fleet inventory →
  tier per tool, computed by the shipped `octave.context.compute_tool_availability`.
- **Frontend:** a new Agent Tools page reached from the Agents management page
  (select an agent → "View tools"): a compact tier grid grouped by server with tier
  badges, tag chips, and counts; schema inspection links into the existing per-server
  explorer.

**Out of scope:** editing anything (assignments stay edited on the Agents page / chat
modal), fleet-overview dashboards, semantic search, native meta-tools in the grid
(see §1 note).

## Decisions

| # | Decision | Choice |
|---|----------|--------|
| D1 | Endpoint shape | **Agent-scoped, fleet-wide**: `GET /api/agents/{agent_id}/tool-availability` returns *every* fleet tool with its tier for that agent. Matches the issue wording ("agent_id × fleet inventory → tier per tool") and is reusable for a future fleet overview. Rejected: server-scoped `?agent_id=` variants (the UI entry is agent-side, not server-side). |
| D2 | Composition (Approach A) | **Route-plane join** in `routes/agents.py`: `ToolTagFilter.tagged_inventory()` × `compute_tool_availability()` × `McpConfigStore.list_rows()`. No new primitives; the `tool_tags` dict-join is the same four lines as `turn_runner.run_turn`. Rejected: a shared join helper in `octave.context` (violates `tests/context/test_package.py` — context must not import `octave.mcp`/`octave.agent`) and reusing the turn runner (drags orchestration into a read-only query). The route calls the *same* pure classifier the turn runner calls, so tier drift would require forking the join itself. |
| D3 | Auth | **Any authenticated user** (`get_current_user`) — reading is visibility, matching `GET /agents/{id}` (#187) and `GET /mcp/servers/{id}/tools` (#49). Tiers are derived, not secret. |
| D4 | Errors | `404` unknown agent id · `503` registry-not-configured via the existing `get_tool_registry` dep · corrupt stored `assignments` → `AgentAssignments` defaults + warn via the existing `_assignments_of` lenient read (#187 D9). |
| D5 | Response | See §1. Per-server grouping mirrors `ServerTaggedInventory` order (registration); tools alphabetical within server, tags sorted. No `input_schema` in the payload — schemas stay in the #49 explorer (redaction posture: no config material ever leaves this route). |
| D6 | Disconnected servers | Footnote only: enabled `McpConfigStore.list_rows()` rows whose ids are absent from `tagged_inventory()` → `disconnected_servers: [name]`. Disabled rows excluded (the explorer's state badges cover them). No tiers invented for undiscovered tools. |
| D7 | UI entry | New param route `/agents/$agentId/tools` → `AgentToolAvailabilityView`. Entry: a **"View tools"** link in the `AgentsView` detail panel, visible to all authenticated users (read surface). No agent dropdown — the agent list *is* the selector. |
| D8 | Page density | **Compact tier grid**: fleet tools grouped by server; each row = name, one-line description, tag chips, tier badge. Tool rows link to `/mcp/servers/$serverId` for schemas. No schema duplication; the page answers "what does this agent see" at a glance. |
| D9 | API client | `fetchAgentToolAvailability(agentId)` in `lib/api/agents.ts` (the endpoint lives on the agents router; sibling surface). Mirrored TS interfaces. |

## §1 Endpoint — `GET /api/agents/{agent_id}/tool-availability`

Added to the existing `/agents` router (`routes/agents.py`). Composition (no new
plane-crossing — routes already import `mcp`, `context`, `db`):

```python
row = await AgentDefinitionStore(session).get(agent_id)      # 404 gate
assignments = _assignments_of(row.assignments)               # lenient (D4)
tagged = await ToolTagFilter(registry=registry,
                             store=ToolTagStore(session)).tagged_inventory()
tool_tags = {(t.server_id, t.tool.name): t.tags
             for srv in tagged for t in srv.tools}
plan = compute_tool_availability(
    agent_tags=frozenset(assignments.effective_tags),
    default_searchable=assignments.tools_default_searchable,
    tool_tags=tool_tags,
)
```

```python
class AvailabilityToolView(BaseModel):
    name: str
    description: str | None
    tags: list[str]                                # sorted — the chips
    tier: Literal["injected", "searchable"]

class ServerAvailabilityView(BaseModel):
    server_id: str
    server_name: str
    state: Literal["disabled", "stopped", "starting", "connected",
                   "restarting", "crashed"]        # passthrough from inventory
    tools: list[AvailabilityToolView]              # alphabetical by name

class ToolAvailabilityResponse(BaseModel):
    agent_id: str
    agent_name: str
    agent_tags: list[str]                          # effective_tags — explains the tiers
    tools_default_searchable: bool                 # the flip knob, surfaced
    counts: dict[str, int]                         # {"injected": n, "searchable": m}
    servers: list[ServerAvailabilityView]          # registration order
    disconnected_servers: list[str]                # enabled rows absent from the fleet (D6)
```

Tier lookup per tool: `"injected" if key in plan.injected else "searchable"`.
`counts` from the plan's set sizes. Server `state` is the registry inventory's value
(all listed servers are registered; the unregistered case is the footnote, not a row).

**Native-tool note:** `search_tools` / `call_tool` are not fleet inventory — the ADR 0003
native-tool exemption keeps them always-injected. They structurally cannot appear in this
payload (the classifier governs the MCP fleet only); do not "fix" their absence.

## §2 Frontend

- **Route** (`router.tsx`): `/agents/$agentId/tools`, `staticData.title = 'Agent Tools'`,
  following the `mcpServerToolsRoute` pattern.
- **Entry** (`AgentsView.tsx`): "View tools" secondary `Button`-styled `Link` in the
  detail panel header (next to the agent name), all authenticated users.
- **`lib/api/agents.ts`**: `fetchAgentToolAvailability(agentId): Promise<ToolAvailability>`
  + `ToolAvailability` / `ServerAvailability` / `AvailabilityTool` interfaces (snake_case
  passthrough of §1).
- **`views/AgentToolAvailabilityView.tsx`** + `.module.css` (single `Card`, no h1 — the
  TopBar renders the route title):
  - **Header:** `← Agents` back link; agent name; `agent_tags` chips; badge when
    `tools_default_searchable` ("untagged tools hidden by default"); counts summary
    (`42 injected · 17 searchable`).
  - **Grid:** one section per server — server name + state badge via
    `MCP_STATUS_META`; tool rows: name, one-line description, tag chips (`Badge`), tier
    `Badge` (Injected → positive tone, Searchable → neutral). Each row is a `Link` to
    `/mcp/servers/$serverId` (schema inspection).
  - **Footnote:** `disconnected_servers.length > 0` → "N servers not connected — their
    tools appear once running."
  - **States:** loading / error + Retry (`describeError` pattern; `503` renders
    "MCP fleet is not configured" copy) / fleet-empty ("No MCP tools discovered yet").

## §3 Error handling

| Failure | Surface |
|---|---|
| Unknown agent id | `404` (same as `GET /agents/{id}`) |
| Registry not configured | `503` via `get_tool_registry` dep; frontend copy per §2 |
| Corrupt stored assignments | 200 with defaults (flag off → everything untagged-injected) + warn log |
| Server row enabled but unregistered | Excluded from `servers[]`, named in `disconnected_servers` |
| Frontend fetch failure | `describeError` → "Couldn't load agent tools (status)." + Retry |

## §4 Testing

Backend (`tests/routes/test_agent_routes.py`, extend):

- 404 unknown agent; member reads OK (auth posture); 503 unconfigured registry.
- Tier math: tagged tool matching an agent tag → injected; tagged non-matching →
  searchable; untagged + flag off → injected; untagged + flag on → searchable — the
  same scenario table as the #182 policy tests, proving the route join preserves it.
- `agent_tags` / `tools_default_searchable` echo the assignments (lenient read:
  corrupt JSON → flag off).
- `counts` consistency; `disconnected_servers` derivation (enabled-unregistered listed,
  disabled excluded); response body carries no config material.

Frontend:

- `tests/agentsApi.test.ts` (extend) — URL, verb, response shape for the new fetcher.
- `tests/views/AgentToolAvailabilityView.test.tsx` (new) — tier badges render per tool;
  server grouping + state badges; counts line; footnote with disconnected count; tool row
  links to the explorer; loading / error+Retry / fleet-empty states.
- `tests/views/AgentsView.test.tsx` (extend) — "View tools" link targets the selected
  agent's route.

## Consequences

- Pure read surface: no storage, no plane violations, no changes to the turn path — the
  endpoint *observes* the policy, it does not become a second mechanism.
- The Agents page gains its first cross-resource drill-down; future per-agent views
  (token-budget usage, activity) can reuse the `/agents/$agentId/...` route family.
- A future fleet-overview (issue-adjacent) can consume the same endpoint without change.
