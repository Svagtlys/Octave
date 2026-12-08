# Agent Management & Chat Selection — Design

**Status:** Approved (user decisions 2026-12-05)
**Supersedes:** the UI shape of #184 (`2026-12-04-agent-assignments-api-design.md`). The #184 branch is reverted to the work-item scaffold and re-implemented on `feature/agent-assignments-api` (PR #186) with this design.
**Builds on:** #182/ADR 0003 (tool availability), #180 (model tagging), #112 (summaries), #26/#121 (registry/sessions).

## Problem

The #184 implementation put agent editing in a chat-header gear modal and auto-spawned a single built-in `octave-default` agent into every session. The user rejected this shape: agents are **managed objects** — the user creates and configures them on a dedicated Agents page, then **picks which agent a chat talks to** before the first message. The sidebar's current "Agents" page (#112) is a session-summaries viewer and collides with this.

## Decisions (settled in interview)

- **D1 — `/agents` becomes agent management.** The #112 summaries viewer is dropped from the sidebar nav (`NAV_ITEMS` in `Sidebar.tsx`). Its backend endpoints (`/api/summaries`) stay untouched; reviving the viewer under Sessions is a future ticket. `AgentsView.tsx` is rewritten as the management page.
- **D2 — Roster locks after the first message.** The agent picker is active only while the session has no spawned instances. Lock condition (server-enforced): **any `agent_instance` row exists for the session** — faithful to the roster doctrine in `composition.py` ("a session that already has any agent instance owns its own roster"). This is the future-decider-compatible shape: routing happens among locked roster members. The chat header shows a **read-only chip** naming the serving agent (no gear, no modal).
- **D3 — Per-agent model binding = capability tag.** Created agents store `TagModelBinding(kind="tag", tag=…)` resolved at turn start by the existing `ModelTagStore.resolve_model` (already the production `tag_lookup` in `build_message_router`). The picker's tag choices come from a **new read-only route** `GET /api/settings/inference/tags` (the #180 tagging system is currently store-only — no HTTP surface; grep confirms no tag routes exist). Binding value validated against `ModelTagStore.get_tag_def` on create/update; unknown tag → 422.
- **D4 — `octave-default` survives as fallback infrastructure.** `ensure_default_agent` keeps creating/syncing the built-in definition (explicit binding follows engine settings) and still spawns it into a session **only when `sessions.agent_id IS NULL` and no instance exists**. It is protected from deletion (409). Existing sessions keep working unchanged.
- **D5 — Ownership posture mirrors #184's reasoning.** Agent definitions are instance-wide infrastructure: create/edit/delete are **owner-only**; list/read is any authenticated user (members see the picker and the roster). Sessions: the existing owner/participant gates govern `PATCH /sessions/{id}/agent` (owner only — the agent choice is a session-level structural decision, same gate as DELETE).
- **D6 — Editing applies from the next turn** (unchanged from #184 D12/#182): no locking, last-write-wins.

## Data model

Migration `sessions.agent_id`:

```
sessions.agent_id  TEXT NULL  REFERENCES agents(id) ON DELETE SET NULL
index ix_sessions_agent
```

`SET NULL`: deleting an agent never destroys sessions; a locked session keeps its instance (instances FK to agents is `RESTRICT`, so deletion is separately gated — see API).

## API

### Agent definitions (`routes/agents.py`)

| Route | Auth | Behavior |
|---|---|---|
| `GET /api/agents` | any user | List all definitions: `id, name, status, model_binding, assignments` (lenient parse per D9 of #184 — corrupt JSON → defaults) |
| `GET /api/agents/{id}` | any user | Single definition (as #184) |
| `POST /api/agents` | owner | Body `{name, model_tag, assignments?}`. Name required, 1–64 chars. `model_tag` validated against `ModelTagStore.get_tag_def` → 422 unknown. Creates `Agent(id=uuid4hex, model_binding=TagModelBinding(kind="tag", tag=…))`. 201. |
| `PATCH /api/agents/{id}` | owner | Partial update: assignments keys (as #184 — merge, explicit null clears, corrupt self-heal) **plus** `name` and `model_tag`. Same 422 rules (tag regex from `octave.mcp.tagging.TAG_NAME_PATTERN` for capability tags; model_tag existence check for binding). |
| `DELETE /api/agents/{id}` | owner | 409 if any `agent_instance` references it ("agent is serving sessions"). 409 for `octave-default`. 204 otherwise. Participants cascade via existing FK. |

Store layer: `AgentDefinitionStore` (db plane, never commits) regains `create`, `delete`, `list_all` alongside `get`/`update_assignments`. The `model_tag` write path maps to `model_binding` — the store validates the merged row shape (assignments via `TypeAdapter[AgentAssignments]`, binding via `TypeAdapter[ModelBinding]`). Plane guard: routes import `ModelTagStore` (inference plane) — allowed; `octave.db` imports neither.

### Session binding (`routes/sessions.py`)

| Route | Auth | Behavior |
|---|---|---|
| `PATCH /api/sessions/{id}/agent` | session owner | Body `{agent_id}`. 404 unknown session; 403 non-owner; 422 unknown agent id; **409 once any instance exists** (roster lock, D2). Sets `sessions.agent_id`. |
| `GET /api/sessions/{id}/agents` | member | Roster endpoint as #184 (delegates to `AgentRegistry.list_instances`). |
| `SessionResponse` | — | gains `agent_id: str | None`. |

### Model tags (`routes/settings_inference.py`)

| Route | Auth | Behavior |
|---|---|---|
| `GET /api/settings/inference/tags` | any user | `[{name, description}]` from `ModelTagStore.list_tag_defs()`. Read-only; management of tag defs is out of scope (Settings follow-up). |

## WebSocket spawn path (`websocket/connection.py`)

On the current `ensure_default_agent(db, …)` call site:

```
if session_row.agent_id is not None:
    spawn that agent (AgentInstanceManager.spawn) if no instance exists yet;
    respect paused → loud turn error via spawn's existing gates
else:
    ensure_default_agent(...) exactly as today (fallback, D4)
```

Idempotent: the "no instance exists yet" guard already exists in `ensure_default_agent`; extract it to the join handler. A paused chosen agent surfaces the existing `AgentPausedError` path — the picker should not offer paused agents (list filters `status == "active"` client-side; server still gates).

## Frontend

### Agents page (`views/AgentsView.tsx` — rewritten)

Master–detail: left list (name, model tag badge, status, "built-in" marker for `octave-default`), right editor panel. Fields: **name**, **model tag** (dropdown from `GET /api/settings/inference/tags`), **capability tags** (chip input — the #184 component pattern moves here), **hide untagged tools** (checkbox), **token budget** (number, blank = default), **system prompt** (textarea). Buttons: New agent / Save / Delete (delete disabled + tooltip for `octave-default` and serving agents). Owner-only: the whole editor renders read-only for members. The summaries-viewer code is removed from this file (hook/endpoints untouched).

### Chat (`views/SessionChatView.tsx`)

- **Empty transcript, no instance:** agent picker above the composer — a `Select` listing active agents (from `GET /api/agents`), prefilled from `session.agent_id` when set. Choosing calls `PATCH /sessions/{id}/agent`.
- **Instance exists (locked):** read-only chip in a slim header — the serving agent's name (first roster item). **No gear, no modal.** The #184 `AgentSettingsModal` component and its test are deleted; the roster-fetch race is moot because the picker state comes from `session.agent_id`, and the chip appears only when the roster is non-empty (refetch on first WS frame to settle the join-spawn race).
- `lib/api/agents.ts` regains `listAgents`, `createAgent`, `deleteAgent`, `setSessionAgent(sessionId, agentId)` alongside the #184 pair.

## Out of scope

- Summaries-viewer relocation (future Sessions-tab ticket).
- Model-tag definition management UI.
- Multi-agent sessions / decider routing (the lock keeps this door open).
- `skills` / `preference_tags` / `preference_names` editors (API accepts them; no UI).

## Testing

- Backend: migration up/down; store CRUD incl. corrupt-row self-heal and binding validation; route contracts (401/403/404/409/422 matrix per table above); WS spawn honors `agent_id` (fallback preserved; paused gate).
- Frontend: agents page (create/edit/delete flows, member read-only), picker (prefill, PATCH call, lock behavior), chip rendering; client URL/body contracts.
- Full `pytest` + `ruff` + `mypy` and `vitest` + `eslint` + `tsc` green before handoff.
