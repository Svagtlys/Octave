# Design: Inference Engine Settings Panel (Issue #57)

> Branch: `feature/inference-engine-settings-panel` · Draft PR: #166
> Date: 2026-11-27 · Status: Approved in brainstorming

## Problem

Users cannot configure the inference engine from the UI. Today the only knob is
`OCTAVE_INFERENCE_*` env vars read once at boot by
`backend/src/octave/inference/lifespan.py`. The `/settings` route renders a
placeholder. First-run onboarding is blocked: endpoint URL, API key, and model
selection are unreachable without shell access.

The `config.py` docstring already anticipates this: `AdapterConfig` is
"populated from the environment today, **from the unified DB at the composition
root later**." This work item opens that door.

## Decisions (locked in brainstorming)

1. **Persistence:** dedicated DB singleton row; env vars become first-run
   seed/fallback. Saving rebuilds the adapter immediately (hot-swap, no restart).
2. **API key security:** the key never leaves the backend. GET returns
   `api_key_set: bool` + `api_key_hint` (last 4 chars or null). PUT with
   blank/omitted `api_key` keeps the stored key; `clear_api_key: true` removes it.
3. **Model selection:** hybrid — a "Fetch models" button proxies
   `adapter.list_models()` against the **saved** config (doubling as a connection
   test), and the model field also accepts free text.
4. **Fields in scope:** `adapter` (dropdown from `default_registry.names()`),
   `base_url`, `api_key`, `default_model`. `timeout_seconds` / `max_retries`
   stay env-only.
5. **Write gate:** `require_owner` on PUT and on Fetch models (it contacts the
   endpoint with the stored key). GET readable by any authenticated user.
6. **Approach:** dedicated `inference_config` table + plane store mirroring the
   `mcp_servers` / `McpConfigStore` precedent (rejected: generic key-value
   `app_settings` — untyped, YAGNI; config file on disk — fights the
   unified-database architecture).

## Architecture

```mermaid
flowchart LR
    subgraph Frontend
        SV[SettingsView] --> ISC[lib/api/inferenceSettings.ts]
    end
    subgraph Backend
        IR[routes/settings_inference.py] --> ICS[InferenceConfigStore]
        IR -->|hot-swap on save| AS[app.state.inference_adapter]
        ICS --> T[(inference_config)]
        LSP[inference_lifespan] --> ICS
        LSP -->|no row: fallback| ENV[InferenceSettings env]
    end
    ISC -->|GET PUT /api/settings/inference| IR
    ISC -->|GET models adapters| IR
    WS[websocket + summaries] -->|per-request read| AS
```

Consumers (`websocket/connection.py`, `routes/summaries.py`) already read
`app.state.inference_adapter` per-request, so re-publishing the adapter takes
effect for all new turns and connections without restart plumbing.

## Data Layer

New ORM model `InferenceConfig` in `backend/src/octave/db/models/inference.py`,
registered in `octave.db.models` like the other model modules:

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | Fixed singleton id `"default"` — the row's existence means "saved" |
| `adapter` | TEXT NOT NULL | Registry name or import string |
| `base_url` | TEXT NOT NULL | |
| `api_key` | TEXT NOT NULL DEFAULT `''` | Plaintext at rest, matching `mcp_servers` env/headers precedent (local-first; never returned by any route; never logged) |
| `default_model` | TEXT NULL | |
| `updated_at` | TIMESTAMP | server-managed, mirrors existing models |

New Alembic migration `a1b2c3d4e5f6_inference_config.py` with
`down_revision = 'f2a6c8d0e4b7'` (chain head at design time). Creates the table;
`upgrade()` inserts no rows — first save writes the row (absence distinguishes
"never configured" from "configured", keeping env fallback honest).

## Inference Plane: `InferenceConfigStore`

New `backend/src/octave/inference/config_store.py`, mirroring
`octave/mcp/config_store.py`:

- `InferenceConfigEntry` — frozen dataclass: `adapter`, `base_url`, `api_key`,
  `default_model`. Method `to_adapter_config() -> AdapterConfig` (the single
  projection point; `timeout_seconds`/`max_retries` keep their
  `AdapterConfig` defaults).
- `InferenceConfigStore(session)` — one `AsyncSession` per instance, **never
  commits** (routes own transaction boundaries). Never logs values; the entry's
  `__repr__` redacts `api_key` to `***`.
  - `get() -> InferenceConfigEntry | None`
  - `upsert(*, adapter: str, base_url: str, default_model: str | None, api_key: str | None, clear_api_key: bool = False) -> InferenceConfigEntry`
    — inserts or updates the `"default"` row. `api_key=None` leaves the stored
    key untouched; `clear_api_key=True` sets it to `''`. Both flags in one call:
    clear wins.

## HTTP Surface

New `backend/src/octave/routes/settings_inference.py`, `APIRouter(prefix="/settings/inference", tags=["settings"])`,
mounted in `app.py` under `/api`. Auth: `get_current_user` on all routes;
`require_owner` additionally on PUT and GET /models.

### `GET ""` — read current config

No row → project the env `InferenceSettings` (shape-identical response;
`source: "env"`). Row → `source: "db"`.

```json
{
  "source": "db",
  "adapter": "openai",
  "base_url": "http://localhost:11434/v1",
  "default_model": "llama3.1",
  "api_key_set": true,
  "api_key_hint": "1234"
}
```

`api_key_hint` = last 4 chars of the stored key, `null` when unset/empty. The
key itself is never serialized.

### `PUT ""` — save (owner-only)

Body: `adapter`, `base_url`, `default_model` (nullable — omitting or null
sets it to null), `api_key`, `clear_api_key: bool = false`. Key semantics:
**only `clear_api_key: true` removes the stored key**; a missing or empty
`api_key` (with or without the flag) keeps it. `clear_api_key` wins over
any provided `api_key` value.

Validation:
- `base_url: HttpUrl` → 422 via Pydantic on malformed input.
- `adapter` must resolve in `default_registry` — `resolve()` raises
  `UnknownAdapterError`/`AdapterLoadError` → 400 with the known-names detail.
  Resolution happens *before* the DB write, so a bad adapter never persists.

On success: `upsert` → `commit` → hot-swap → return the GET response shape.

### `GET "/models"` — fetch served models (owner-only)

Calls `list_models()` on the adapter currently on `app.state.inference_adapter`
(the saved config — unsaved edits are not consulted; the UI guards this).

- 200 `{"models": [{"id": "...", "owned_by": ...}]}` (`ModelInfo` fields
  passthrough)
- `AdapterError` (unreachable engine) → 502 with a short detail
- No adapter on state → 503 (precedent: `routes/summaries.py` refresh gate)

Doubles as the connection test; latency bounded by the adapter's own timeout.

### `GET "/adapters"` — adapter dropdown options

`{"adapters": default_registry.names()}`. Any authenticated user (read-only,
no secrets).

## Hot-Swap Mechanics

On a successful PUT:

1. Build the new adapter: `default_registry.create(entry.to_adapter_config())`.
   (Creation is lazy-cheap — the OpenAI adapter only constructs an httpx client;
   no network call at create time.)
2. Publish: `app.state.inference_adapter = new`, `app.state.inference_adapter_name = entry.adapter`.
3. Retire: append the previous adapter to `app.state.inference_adapter_retired`
   (list, created on first swap). **Do not close the old adapter** — in-flight
   turns/sockets hold it and must finish on their engine.
4. `inference_lifespan` shutdown closes the current adapter **and** every
   retired one. Manual saves are rare, so retirement is bounded in practice.

Failure during step 1 (registry error after validation race): 500, DB row still
saved, state untouched — next boot reconciles from the row.

## Lifespan Change

`inference_lifespan` gains DB precedence (`db_lifespan` is already ordered first
in `compose_lifespans`):

1. Open a session from `app.state.db_session_factory`; read the `"default"` row
   via `InferenceConfigStore`.
2. Row present → `entry.to_adapter_config()`.
3. No row → `InferenceSettings().to_adapter_config()` (today's behavior).
4. Row present but adapter unresolvable (`UnknownAdapterError`/`AdapterLoadError`)
   → log warning, fall back to env — MCP skip-corrupt-row boot posture: Octave
   must not brick itself on a bad saved adapter.
5. Shutdown: close current + retired adapters.

## Frontend

### API client — `frontend/src/lib/api/inferenceSettings.ts`

Typed wrappers over `client.ts` following the `sessions.ts` pattern:
`fetchInferenceSettings()`, `updateInferenceSettings(input)`,
`fetchInferenceModels()`, `fetchInferenceAdapters()`, plus exported response
interfaces mirroring the routes.

### View — `frontend/src/views/SettingsView.tsx` + `SettingsView.module.css`

Replaces the `/settings` placeholder in `router.tsx` (route + `staticData.title`
unchanged). Built exclusively from `components/ui` primitives per ADR-0001
(CSS Modules, design tokens, no new dependencies). One Card titled "Inference
Engine":

- **Adapter** — `Select` populated from `/adapters`.
- **Endpoint URL** — `Input type="url"`.
- **API Key** — `Input type="password"`, `Field`-wrapped. When `api_key_set`:
  placeholder "Saved (••••1234) — leave blank to keep" plus a "Remove key"
  affordance that sets `clear_api_key`.
- **Model** — free-text `Input` (always editable) + `Select` populated by
  **Fetch models**; choosing from the select writes into the text input.
  Status line under the field: "Connected — N models found" (success) or the
  error (502/503 detail). Fetch disabled while the form is dirty, Tooltip:
  "Save first — fetch uses the saved config."
- **Save** — primary `Button`, disabled until dirty; PUT on click; inline
  success ("Saved — active immediately") / error feedback using the
  `describeError` pattern from `AgentsView.tsx`. On 403 (member), show
  "Owner privileges required" and disable Save.

State: local form state hydrated from GET on mount; no global store, no
query-cache library (single consumer).

## Error Handling Summary

| Case | Behavior |
|---|---|
| Malformed `base_url` | 422 (Pydantic), form-level error |
| Unknown adapter name | 400 + known names; nothing written |
| Engine unreachable on Fetch models | 502 → status line; form stays usable |
| No adapter on state | 503 → status line |
| Member attempts save/fetch | 403 → disabled Save + message |
| Corrupt saved adapter at boot | Warning log + env fallback |
| Adapter create fails mid-PUT | 500; row saved; state untouched |

## Testing

**Backend** (pytest, existing fakes-on-`app.state` precedent):
- `tests/inference/test_config_store.py` — get/upsert matrix: insert vs update,
  key-keep on `None`, clear flag, clear-wins, repr redaction, `to_adapter_config`.
- `tests/db/test_migrations.py` addition or model test — table shape matches model.
- `tests/routes/test_inference_settings_routes.py` — GET env-vs-db source, hint
  last-4, PUT keep/clear/unknown-adapter-400/bad-url-422, owner gate (member →
  403), hot-swap assertions (`app.state.inference_adapter` swapped, old adapter
  in retired list), GET /models 200/502/503, GET /adapters.
- `tests/inference/test_lifespan.py` additions — DB row wins over env; no row →
  env; corrupt adapter row → warning + env fallback; shutdown closes retired.

**Frontend** (vitest + testing-library, precedent `ConversationList.test.tsx`):
- `lib/api/inferenceSettings.test.ts` — fetch mocked, URL/payload/parse assertions.
- `views/SettingsView.test.tsx` — hydration from GET, dirty-state Save gating,
  key-placeholder/hint rendering, blank-key-meeps-kept payload, Fetch models
  disabled-while-dirty, error status line.

## Out of Scope

- `timeout_seconds` / `max_retries` UI (env-only for now).
- MCP global settings (#58), user preferences (#59).
- Encryption at rest for `api_key` (consistent with `mcp_servers` posture;
  a future hardening item if ever needed).
- Multiple inference profiles / per-agent adapters (model binding already
  covers per-agent model choice against the single configured adapter).
- Light mode, responsive shell (#119).

## Success Criteria

1. Owner opens `/settings`, sets endpoint + key + model, saves — new chat turns
   hit the new endpoint without backend restart.
2. GET never exposes the API key in any form (response, logs, DOM hint is
   last-4 only).
3. Fetch models lists engine models and visibly reports connection failures.
4. Restart after saving: DB row wins over env; deleting the row restores env
   fallback.
5. Full backend + frontend test suites green.
