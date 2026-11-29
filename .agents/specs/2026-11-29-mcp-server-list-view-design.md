# Design — MCP Server List View (Issue #47)

> Branch: `feature/mcp-server-list-view` · Draft PR: #171
> Date: 2026-11-29 · Status: Approved
> Builds on the app shell (#6, PR #156) and MCP server config persistence (#21, PR #144); consumes the runtime fleet reconciliation endpoint from #172 (PR #173, ADR 0002).

## Problem

Users have no visibility into which MCP servers are connected. The fleet state
lives in `McpServerManager` (`status()` → `ServerStatus` snapshots) and the
persisted config in `McpConfigStore` rows, but neither has an HTTP read path —
the only MCP surface is `POST /api/mcp/servers/sync` (#172). The `/mcp` route
in the frontend renders a `PlaceholderView`.

## Goal

A list view at `/mcp` showing every persisted MCP server with a live status
indicator (connected / starting / restarting / crashed / stopped / disabled),
transport badge, and last-error text for crashed servers — plus manual
Refresh and owner-only "Apply changes" (sync) affordances.

## Scope

**In:** `GET /api/mcp/servers` read endpoint (persisted rows + live status
merged, secrets never serialized); `McpServersView` replacing the `/mcp`
placeholder; `src/lib/api/mcpServers.ts` client module; tests.

**Out (explicit):** add/edit/remove server CRUD and enable/disable toggles
(#48); tool explorer / tool invocation UI (MCP Connector View #3/#4); push
status channels (WebSocket extension); auto-sync triggers (ADR 0002 keeps
reconciliation explicit).

## Decisions (from brainstorming)

1. **Read endpoint ships with #47.** The list view has nothing to fetch
   otherwise. Read-only, merged view; CRUD stays in #48.
2. **Refresh model:** fetch on mount + manual Refresh + manual "Apply
   changes" calling `POST /api/mcp/servers/sync`. No polling, no push —
   matches the explicit-reconciliation posture of ADR 0002.
3. **Lean card:** name, transport badge, status pill, last-error text on
   crash. Rows for every persisted server, including disabled. No
   restart_count / consecutive_failures / timestamps telemetry.
4. **Auth:** any authenticated user can read (the inference-settings GET
   precedent — members get visibility); sync stays `require_owner` (#172,
   unchanged).
5. **Backend shape (Approach A):** route-level composition in
   `routes/mcp_servers.py` — the route composes `McpConfigStore.list_rows()` +
   `manager.status()` and merges via a module-level pure function. Rejected:
   `FleetSynchronizer.describe()` (read-side view model in a mutation-named
   service; the HTTP shape is route knowledge, cf. `settings_inference.py`).
6. **Frontend shape (Approach A):** dedicated `McpServersView` + `mcpServers.ts`
   API module, fetch/sync state inline in the view. Rejected: a `useMcpServers`
   hook — speculative abstraction for a small, single-consumer read-only list
   (the fleet is single-digit servers; no pagination).

## Design

### 1. Backend — `GET /api/mcp/servers`

In `octave/routes/mcp_servers.py` (router prefix `/mcp`, mounted under `/api`):

```python
class McpServerView(BaseModel):
    id: str
    name: str
    transport: Literal["stdio", "http"]
    enabled: bool
    state: Literal["disabled", "stopped", "starting", "connected", "restarting", "crashed"]
    last_error: str | None

class McpServerListResponse(BaseModel):
    servers: list[McpServerView]
```

- **Deps:** `get_current_user` (read = visibility), `get_db_session`
  (read-only, no commit), `get_mcp_manager` (503 posture when absent, same as
  the sync route).
- **Inputs:** `McpConfigStore.list_rows()` — all rows, store order, tolerant
  raw-row read (we never call `to_server_config`, so a corrupt row cannot
  break the endpoint) — and `{s.id: s for s in manager.status()}`.
- **Pure merge** `_merge_server_views(rows, statuses) -> list[McpServerView]`,
  unit-testable without HTTP. Derivation rules, first match wins:

  | Condition | `state` | `last_error` |
  |---|---|---|
  | `enabled is False` | `"disabled"` | from fleet entry if present, else `None` |
  | enabled, no fleet entry | `"stopped"` (not yet synced) | `None` |
  | enabled + fleet entry | manager `state` passthrough | `ServerStatus.last_error` |

  `transport` comes from the row (config is truth); `name` from the row (the
  fleet's rename path keeps them in sync; drift self-heals on next sync).
- **Secrets:** the explicit `McpServerView` model is the redaction boundary —
  `env`/`headers`/`command`/`url` are structurally incapable of leaking (ADR
  0002). `ServerStatus.last_error` is already redacted (Octave exception
  messages).

```mermaid
flowchart TD
    R[GET /api/mcp/servers - any authed user] --> L[McpConfigStore.list_rows - read-only]
    R --> S[manager.status - keyed by id]
    L --> M[_merge_server_views - pure function]
    S --> M
    M --> P[McpServerListResponse - explicit model - no secrets]
```

### 2. Frontend — `McpServersView`

**`src/lib/api/mcpServers.ts`** (mirrors the backend contract, the
`inferenceSettings.ts` pattern):

```ts
export type McpServerState =
  | 'disabled' | 'stopped' | 'starting' | 'connected' | 'restarting' | 'crashed';

export interface McpServerView {
  id: string; name: string;
  transport: 'stdio' | 'http';
  enabled: boolean;
  state: McpServerState;
  last_error: string | null;
}

export interface McpSyncReport {
  started: string[]; stopped: string[]; replaced: string[];
  renamed: string[]; unchanged: string[]; skipped: string[]; failed: string[];
}

export async function fetchMcpServers(): Promise<McpServerView[]>; // GET /api/mcp/servers
export async function syncMcpServers(): Promise<McpSyncReport>;    // POST /api/mcp/servers/sync
```

**`src/views/McpServersView.tsx`** (+ `McpServersView.module.css`) replaces the
`PlaceholderView` at the `/mcp` route in `router.tsx`. State inline:
`loading | ready | error`; `syncing: boolean`; `syncReport: McpSyncReport | null`;
`syncError: string | null`. Follows the `SettingsView` structure (header +
actions + content, inline fetch state, `describeListError`-style messages).

- **Card per server:** name; transport `Badge` (neutral tone); status `Badge`
  with tone map — `connected`=`ok`, `starting`/`restarting`=`warn`,
  `crashed`=`err`, `stopped`/`disabled`=`neutral`; labels Connected / Starting /
  Restarting / Crashed / Stopped / Disabled. When `crashed` and `last_error`
  is non-null, render the error text on a secondary line.
- **Header action row (no title — the TopBar renders the `h1` from route
  `staticData.title`, keeping `shell.spec.ts` green):** Refresh button (re-fetch). "Apply changes" button
  rendered only when `useAuth().user?.role === 'owner'`; disabled while
  `syncing`. On success: store the report, show a dismissible summary strip
  listing non-empty buckets (`Started 2 · Stopped 1 · Failed 1` style), then
  re-fetch the list. On failure: inline error under the header; list
  unchanged.
- **Empty state:** "No MCP servers configured. Server management lands in a
  future update." (add/edit is #48).
- **Error state:** banner with retry button (reuses the fetch).

### 3. Error handling

| Failure | Behavior |
|---|---|
| GET fails (offline / 5xx / 503) | Error banner + Retry; list cleared |
| Sync fails (403 race, 502/503) | Inline error under header; list unchanged |
| Member sees the view | No sync button (role-gated render); read-only |
| Row changed but fleet stale | Status reflects fleet truth; "Apply changes" is the affordance |
| Empty fleet | Empty-state message |

### 4. Testing

- **`backend/tests/routes/test_mcp_servers_routes.py`** (extends the existing
  #172 file): member and owner both GET 200 (parity with inference-settings
  GET posture); each merge rule — disabled → `disabled`; enabled absent from
  fleet → `stopped`; enabled + fleet entry → passthrough of each manager
  state; `last_error` passthrough on crashed; payload key-set assertion (no
  `env`/`headers`/`command`/`url` keys anywhere); 503 when
  `app.state.mcp_manager` absent.
- **`frontend/src/lib/api/mcpServers.test.ts`:** fetch-mock contract tests for
  both functions (method, path, parsed shape).
- **`frontend/tests/views/McpServersView.test.tsx`:** loading → ready render;
  one row per server with correct pill tone/label per state; crashed shows
  `last_error`; empty state copy; error state + Retry re-fetches; owner sees
  "Apply changes", member does not; sync success renders summary strip with
  non-empty buckets then refetches; sync failure shows inline error.
- **`frontend/tests/e2e/shell.spec.ts`:** check/update any assertion pinning
  the `/mcp` placeholder text.

## Consequences

- The MCP plane now has two HTTP verbs: read (this issue) and sync (#172).
  #48 adds CRUD on top of the same store/manager composition.
- `McpServerView` is the display vocabulary; `ServerStatus` remains the
  plane-internal snapshot. The view model drops telemetry fields
  (restart_count etc.) — adding them later is additive, non-breaking.
- Disabled-but-running drift (sync not yet applied) displays `disabled` per
  config truth; the summary strip after "Apply changes" surfaces the
  reconciliation. #48's CRUD will call sync itself, making this rarer.
- The `/mcp` placeholder note ("...land in the MCP Connector UI issues")
  stays true for tool explorer/invocation; only the list half resolves here.
