# Design: MCP Global Settings Panel (Issue #58)

> Branch: `feature/mcp-global-settings` · Draft PR: #179
> Date: 2026-12-02 · Status: Approved in brainstorming
> Depends on: #6 (app shell), #21 (MCP config persistence); mirrors the #57 inference-panel precedent

## Problem

MCP global defaults live only in `OCTAVE_MCP_*` env vars, read once by
`McpSettings()` construction (per-client defaults in `octave/mcp/client.py`,
`octave/mcp/manager.py`, `octave/mcp/probe.py`). Users cannot tune timeouts or
the restart/retry backoff policy without shell access. `McpServerForm.tsx`
also hardcodes `transport: 'stdio'` as the new-server pre-selection. The
`config.py` docstring already anticipates DB-sourced config "at the
composition root later" — this work item opens that door for the MCP plane,
exactly as #57 did for inference.

## Decisions (locked in brainstorming)

1. **Field scope — curated six:** `default_transport` (new),
   `request_timeout_seconds`, `initialize_timeout_seconds`, and the retry
   trio `restart_base_delay_seconds` / `restart_max_delay_seconds` /
   `restart_max_attempts`. `list_tools_max_pages`, `probe_timeout_seconds`,
   `stabilization_seconds` stay env-only advanced internals.
2. **Apply semantics — lazy, not forced:** saving updates the manager's
   settings in place. New servers (`add()`) and boot-built clients use the
   new values; live connections adopt them at their next reconnect
   (auto-restart or manual restart push the manager's current settings into
   the client before reconnecting). No forced fleet restarts. UI copy:
   "Applies to new connections — restart a server to apply immediately."
3. **Default transport is UI guidance only:** persisted in the row, read by
   `McpServerForm` to pre-select stdio/http on *new* servers; the backend
   still requires an explicit `transport` per server. No backend behavior
   change.
4. **Persistence:** dedicated singleton row `mcp_global_config` +
   `McpGlobalConfigStore`, mirroring `inference_config` /
   `InferenceConfigStore` (rejected: generic key-value `app_settings` —
   untyped, YAGNI, same reasoning as #57; config file on disk — fights the
   unified-database architecture).
5. **Write gate:** `require_owner` on PUT (instance-wide infrastructure,
   same posture as inference settings). GET readable by any authenticated
   user.
6. **No secrets in scope:** unlike inference `api_key`, every field here is
   non-sensitive; no redaction or keep/clear semantics needed.

## Architecture

```mermaid
flowchart LR
    subgraph Frontend
        SV[SettingsView second Card] --> MGS[lib/api/mcpSettings.ts]
        MGS --> MRF[McpServerForm transport preselect]
    end
    subgraph Backend
        MR[routes/settings_mcp.py] --> MGCS[McpGlobalConfigStore]
        MGCS --> T[(mcp_global_config)]
        MR -->|update_settings after commit| MM[McpServerManager]
        ML[mcp_lifespan] --> MGCS
        ML -->|no row fallback| ENV[McpSettings env]
        MM -->|settings snapshot per client| MC[McpClient instances]
    end
    MGS -->|GET PUT /api/settings/mcp| MR
```

## Data Layer

New ORM model `McpGlobalConfig` in
`backend/src/octave/db/models/mcp.py` (same module as `McpServer`, exported
via `octave.db.models`), fixed singleton PK `"default"` — mirroring
`InferenceConfig`:

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | `"default"` — row existence means "saved" |
| `default_transport` | TEXT NOT NULL | CHECK `stdio` \| `http` |
| `request_timeout_seconds` | REAL NOT NULL | |
| `initialize_timeout_seconds` | REAL NOT NULL | |
| `restart_base_delay_seconds` | REAL NOT NULL | |
| `restart_max_delay_seconds` | REAL NOT NULL | CHECK `>= restart_base_delay_seconds` |
| `restart_max_attempts` | INTEGER NOT NULL | |
| `created_at` / `updated_at` | TIMESTAMP | server-managed, mirrors existing models |

New Alembic migration `b4d7e2f9a1c3_mcp_global_config.py` with
`down_revision = 'e3f7a1b9c4d6'` (chain head at design time). `upgrade()`
inserts no rows — first save writes the row, so absence distinguishes "never
configured" from "configured", keeping env fallback honest.

## MCP Plane: `McpGlobalConfigStore`

New `backend/src/octave/mcp/global_config_store.py`, mirroring
`octave/inference/config_store.py`:

- `McpGlobalConfigEntry` — frozen dataclass: `default_transport`,
  `request_timeout_seconds`, `initialize_timeout_seconds`,
  `restart_base_delay_seconds`, `restart_max_delay_seconds`,
  `restart_max_attempts`. Method `to_mcp_settings() -> McpSettings` — the
  single projection point; the three env-only knobs
  (`list_tools_max_pages`, `probe_timeout_seconds`, `stabilization_seconds`)
  keep their `McpSettings` defaults.
- `McpGlobalConfigStore(session)` — one `AsyncSession` per instance, **never
  commits** (routes own transaction boundaries).
  - `get() -> McpGlobalConfigEntry | None`
  - `upsert(**fields) -> McpGlobalConfigEntry` — inserts or updates the
    `"default"` row (full replace; every field is always provided).

## HTTP Surface

New `backend/src/octave/routes/settings_mcp.py`,
`APIRouter(prefix="/settings/mcp", tags=["settings"])`, mounted in `app.py`
under `/api` beside `settings_inference_router`. Auth: `get_current_user` on
GET; `require_owner` on PUT.

### `GET ""` — read current global config

No row → project the env `McpSettings()` (shape-identical, `source: "env"`).
Row → `source: "db"`.

```json
{
  "source": "db",
  "default_transport": "stdio",
  "request_timeout_seconds": 30.0,
  "initialize_timeout_seconds": 30.0,
  "restart_base_delay_seconds": 1.0,
  "restart_max_delay_seconds": 60.0,
  "restart_max_attempts": 5
}
```

### `PUT ""` — save (owner-only)

Body carries all six fields. Validation (Pydantic):

- `default_transport: Literal["stdio", "http"]`.
- All timeout/delay fields `float` with `gt=0`;
  `restart_max_attempts: int` with `ge=1`.
- Model validator: `restart_max_delay_seconds >= restart_base_delay_seconds`
  → 422 otherwise.

On success: `upsert` → `commit` → `manager.update_settings(entry.to_mcp_settings())`
→ return the GET response shape (`source: "db"`). If the manager is absent
on `app.state` (degraded boot), skip the update silently — the row is still
saved and the next boot reconciles.

## Manager & Client Change (Lazy Apply Mechanics)

Today `McpServerManager.__init__` bakes `McpSettings()` into a client factory
closure, and each `McpClient` captures its settings object at construction;
clients persist across restarts (`get_client` — "same instance across
restarts"). Three small seams:

1. **`McpServerManager.__init__`:** the default client factory becomes a
   bound closure reading `self._settings` at call time instead of capturing
   the constructor value. An explicitly injected `client_factory` (tests)
   stays untouched.
2. **`McpServerManager.update_settings(settings: McpSettings) -> None`:**
   swaps `self._settings`. Future `add()` calls build clients with the new
   values automatically via the closure. Also expose a read-only
   `settings` property.
3. **Reconnect push:** at the start of each restart cycle (auto-restart and
   manual `restart()`), the supervisor calls
   `rec.client.update_settings(self._settings)` before reconnecting — live
   connections adopt saved values at their next reconnect, which is exactly
   the approved lazy semantics. `McpClient.update_settings()` swaps its
   held `_settings` reference; the implementation must first verify no
   individual values are captured at construction (all reads are
   per-operation from `self._settings`).

`probe_server(config, settings=...)` already accepts settings; the
test-connection path in `routes/mcp_servers.py` passes
`manager.settings` so Test Connection respects saved timeouts.

## Lifespan Change

`mcp_lifespan` gains DB precedence (`db_lifespan` composes first):

1. Read the `"default"` row via `McpGlobalConfigStore` using
   `app.state.db_session_factory`.
2. Row present → `entry.to_mcp_settings()`; pass to
   `McpServerManager(settings=...)`.
3. No row (or no factory) → `McpSettings()` (today's behavior).
4. Corrupt row → WARNING + env fallback (the #57 boot posture: Octave must
   not brick itself on a bad saved row; NOT NULL/CHECK columns make this
   near-unreachable, but SQLite engines without CHECKs get tolerance).

## Frontend

### API client — `frontend/src/lib/api/mcpSettings.ts`

Typed wrappers over `client.ts` following the `inferenceSettings.ts` pattern:
`fetchMcpSettings()`, `updateMcpSettings(input)`, plus exported
`McpGlobalConfig` / `UpdateMcpGlobalConfigInput` interfaces mirroring the
routes.

### View — second Card in `frontend/src/views/SettingsView.tsx`

The Settings page gains a second Card titled "MCP Global Settings" below the
existing Inference Engine card (same view, same page-level load/save
patterns; extract shared dirty-tracking only if it stays trivial —
otherwise duplicate the small pattern):

- **Default transport** — `Select` (stdio / http).
- **Request timeout** / **Initialize timeout** — numeric `Input` (seconds).
- **Retry policy** — three numeric inputs: base delay, max delay, max
  attempts, grouped under a `Field`-level hint ("Exponential backoff: base ×
  2^attempt, capped at max delay; crashed after max attempts").
- **Save** — primary `Button`, disabled until dirty; PUT on click; inline
  success ("Saved — applies to new connections; restart a server to apply
  immediately") / error via the `describeError` pattern. On 403 (member),
  show "Owner privileges required" and disable Save.
- Server-form preselect: `McpServerForm` fetches `fetchMcpSettings()` when
  creating a **new** server and seeds `transport`; editing an existing
  server keeps its own transport (server value always wins).

State: local form state hydrated from GET on mount; no global store.

## Error Handling Summary

| Case | Behavior |
|---|---|
| `restart_max_delay < restart_base_delay` | 422 (model validator), form-level error |
| Non-positive timeout / attempts < 1 | 422 (Pydantic bounds) |
| Bad `default_transport` | 422 (Literal) |
| Member attempts save | 403 → disabled Save + message |
| Corrupt saved row at boot | WARNING + env fallback |
| Manager absent on PUT | Row saved; state update skipped; next boot reconciles |

## Testing

**Backend** (pytest, existing fakes-on-`app.state` precedent):

- `tests/mcp/test_global_config_store.py` — get/upsert: insert vs update,
  full-replace semantics, `to_mcp_settings()` projection keeps the three
  env-only knobs at defaults.
- `tests/db/test_migrations.py` addition — `mcp_global_config` table shape
  matches the model, CHECK constraints reject bad transport / inverted delays.
- `tests/routes/test_mcp_settings_routes.py` — GET env-vs-db `source`, PUT
  persists + calls `manager.update_settings` (fake manager on state),
  validation matrix (422s), owner gate (member → 403), PUT without manager
  still persists.
- `tests/mcp/test_manager.py` additions — `update_settings` swaps; default
  factory builds clients from current settings at call time; custom injected
  factory untouched; restart cycle pushes settings into the client.
- `tests/mcp/test_client.py` addition — `update_settings` affects subsequent
  operations (timeout read from the swapped object).
- `tests/mcp/test_lifespan.py` additions — DB row wins over env; no row →
  env; corrupt row → warning + env fallback.

**Frontend** (vitest + testing-library, precedent `SettingsView` tests):

- `lib/api/mcpSettings.test.ts` — fetch mocked, URL/payload/parse assertions.
- `SettingsView` test additions — MCP card hydration, dirty gating, retry
  trio validation feedback, 403 handling.
- `McpServerForm` test addition — new-server transport preselect from
  settings; edit keeps server transport.

## Out of Scope

- `list_tools_max_pages` / `probe_timeout_seconds` / `stabilization_seconds`
  UI (env-only advanced internals).
- Reset-to-defaults affordance (delete-row escape hatch is a future item).
- Per-server timeout/override columns (`mcp_servers` rows unchanged).
- User preferences panel (#59), light mode, responsive shell (#119).
- Forced fleet restart on save (explicitly rejected in favor of lazy apply).

## Success Criteria

1. Owner opens `/settings`, tunes the six MCP fields, saves — new MCP
   servers connect with the new timeouts/backoff without a backend restart;
   existing connections adopt values at their next reconnect.
2. `McpServerForm` pre-selects the saved default transport for new servers.
3. Restart after saving: DB row wins over env; deleting the row restores env
   fallback.
4. GET never requires ownership; only owners can save (member → 403).
5. Full backend + frontend test suites green.
