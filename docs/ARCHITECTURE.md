# Octave — System Architecture

**Current as of 2026-12-18 (branch `pi-runtime`, Phase 5 complete).** The
agent runtime is [pi](https://github.com/badlogic/pi-mono)
(`@earendil-works/pi-coding-agent`, version-pinned); Octave is the product
shell around it. See [ADR 0004](adr/0004-agent-runtime-delegation-to-pi.md)
for the decision + reversal map and
[ADR 0005](adr/0005-split-runtime-transport-seam.md) for the split-runtime
transport. The pre-pi architecture is preserved on `origin/archive/pre-pi`.

> **The thesis.** Coding harnesses optimize for *repo context*. Octave
> optimizes for *life context*: identity injection, curated object memory,
> and personal data sources. The scissors test — "where did I put the
> scissors?" — needs (a) who I am, (b) a curated memory that survives
> sessions, (c) my data on the wire. None of those are repo problems.

## Overview

```
 React frontend ── REST + WebSocket ── Octave shell (FastAPI)
                                          │
                     ┌────────────────────┼─────────────────────┐
                     │                    │                     │
              per-session pi         octave_recall         Lemonade
        (one `pi --mode rpc`     (stdio MCP server:      (embeddings for
         subprocess per active    remember/recall/        recall server)
         session, own pi home)    list_memories)
```

Octave owns: auth, the session index, standing-context configuration, the
skills projection, MCP fleet config, the recall server, transcript ingest,
and the web UI. pi owns: the agent loop, provider/model management, the MCP
client, skills discovery, compaction, and transcript persistence (JSONL).

**Trust model:** single trust domain (household/homelab). Auth scopes
*view*, not *isolation*. The `octave-gate` extension is a guardrail against
the model misbehaving, not a sandbox against user #2.

---

## Components

### Frontend (React + Vite)

| View | Purpose |
|------|---------|
| **Chat** | Streaming transcript of the pi session: thinking blocks (per-user visibility pref), tool cards with collapsed args/output (always on the wire), tables for array-of-objects tool output, `show_form` dialogs, stop button left of the input |
| **Vault browser** | Skills / prompts / preferences / notes — the standing context and the recall store |
| **MCP Servers** | Fleet config persisted by Octave, rendered into each pi home's `mcp.json` at spawn |
| **Session summaries** | Refresh button + peek over the summarize service (below) |
| **Settings** | Inference engine config (feeds pi's `local-models.json` + the summarize endpoint), model tags, user preferences |

All views speak REST + one WebSocket per session
(`/ws`, cookie-authenticated handshake, close codes `4401`/`4403`).

### Backend (Python / FastAPI)

| Package | Role |
|---|---|
| `octave.auth` | argon2id hashing, hashed opaque session tokens, bootstrap/login/logout, FastAPI deps, WS pre-accept auth |
| `octave.db` | SQLAlchemy models + Alembic; stores: `sessions` (thin index over pi JSONL), `vault_items`, `ingest_cursors`, `pi_runners`, `mcp_servers`, `inference_config` (singleton), `model_tag_defs`, users/participants |
| `octave.pi_bridge` | **The runtime.** Composition root `runtime.py` glues: `pihome` (per-user pi home renderer: models/settings/mcp.json/skills/context, traversal-guarded), `supervisor` (spawn/idle-reap/crash-revive, one pi per active session), `client` (JSONL RPC framing), `translation` (pi events → UI `pi_event` frames; the ONLY place pi's per-method `extension_ui_request/response` shapes are known), `spawn_plan`, `mcp_render`, `context_render`, `model_catalog` (throwaway-pi model listing), `host` + `ws_transport` (ADR 0005 split runtime) |
| `octave.recall` | stdio MCP server (`octave.recall.server`): `remember` / `recall_memory` / `list_memories` over vault `note` items; embedded-vector search via Lemonade (`Qwen3-Embedding-4B`, 2560-dim); plus `set_focus_mode` (UI), and owner-gated agent tools `create_agent` / `list_agents` / `list_model_tags` that write through the same `AgentDefinitionStore` as the Agents page; registered as a built-in in every rendered `mcp.json`; the recall trio + agent tools are also forwarded to devices via `POST /api/devices/recall` |
| `octave.ingest` | Crash-safe transcript ingest: parses finished pi session JSONL (user+assistant text only), writes `transcript_chunk` vault items, tracks `ingest_cursors` (sha1(file)+seq chunk ids dedupe); sweeps at spawn (budgeted), advisory-only — never blocks chat |
| `octave.summarize` | Session summaries: reads the pi transcript (same parser), one chat-completion to the configured endpoint (small model by default), stores the `session_summary` vault item; lenient JSON parsing with honest fallbacks |
| `octave.mcp` | Fleet config types + `mcp.json` rendering (the client itself is pi's) |
| `octave.routes` | REST surface: sessions, vault, mcp_servers, runners, summaries, settings/inference, agents (definitions only) |
| `octave.websocket` | Per-session socket: forwards UI command frames to `PiRuntime`, fans out `pi_event`/`pi_status` broadcasts |

**Extensions shipped into every pi home** (`runtime/extensions/`, symlinked):

- `octave-gate.ts` — tool-call policy from `octave-gate.json` (model guardrail)
- `octave-context.ts` — injects the standing identity/preferences/prompts section, diffed
- `octave-ui-tools.ts` — `show_form`: form spec travels inside `ui.input`'s
  placeholder as a `{"__octave_form__": spec}` envelope; non-Octave hosts see
  an honest JSON blob, Octave renders real inputs

### Model & engine configuration

Settings → Inference writes the `inference_config` row
(`base_url`, `api_key`, `default_model`). Effects:

1. At every spawn the row's `base_url` renders `<pi home>/local-models.json`
   (`/v1` stripped; `OCTAVE_PI_LOCAL_MODELS_URL` overrides) — **pi follows
   Settings on the next session**.
2. `GET /settings/inference/models` spawns a throwaway pi (template + the
   projection, never a live user home), asks `get_available_models`, and
   terminates (~350 ms). The list is exactly what the runtime can run.
3. Capability tags derive from pi's `ModelInfo` first-class fields
   (`reasoning` → `thinking`, `input[image]` → `vision`) plus the raw
   provider-metadata heuristics (Lemonade `labels` etc.).
4. Session summaries call the row's endpoint directly (plain httpx,
   OpenAI-compatible); model pinned via `OCTAVE_INFERENCE_SUMMARY_MODEL`.

Octave no longer speaks inference APIs for chat — pi does.

---

## Request lifecycle (a chat turn)

1. Browser sends `user_message` over the session WebSocket.
2. `octave.websocket` → `PiRuntime.prompt(session_id, text)`:
   budgeted transcript **ingest sweep** (cheap, advisory), render/refresh
   the user's pi home (settings, `mcp.json` from the fleet table + built-in
   recall, `octave-context.json`, skills tree, `local-models.json`),
   spawn-or-revive the session's pi (`--mode rpc --session-id <octave id>`,
   `PI_CODING_AGENT_DIR` isolating the home).
3. Prompt frame → pi. The loop runs *inside pi*: providers, MCP tools
   (including `octave_recall`), compaction, extension gates.
4. pi events stream back over JSONL → `translation` → `pi_event` frames →
   joined sockets. Tool args/output always cross the wire (collapsed in
   the UI). Extension dialogs (`confirm`/`select`/`input`/form) ride
   `extension_ui_request` → the UI → `respond_ui` answers with the
   per-method field shape applied in exactly one hub function.
5. Turn ends (`settled`). pi persists the transcript JSONL itself; Octave
   keeps only the thin `sessions` row. Future turns of *other* sessions
   ingest this transcript.

**Crash posture:** `CRASHED` revives transparently on next prompt (pi's
JSONL resumes); `FAILED` stays sticky until the user acts.

## Data layer

SQLite (vec0) behind `octave.db`, engine posture **DEFERRED** `BEGIN` for
request handlers (an engine-wide `BEGIN IMMEDIATE` self-deadlocks
two-session requests — see the 2026-12-18 postmortem in `db/locking.py`;
IMMEDIATE is reserved for the recall server's dedicated writer flow and
`commit_writes` retry handles the rare cross-process races).

Key tables:

- `sessions` — thin index: title, owner, `pi_session_path`, timestamps.
  The transcript's source of truth is pi's JSONL, not the DB.
- `vault_items` (kind: `note | skill | prompt | preference |
  session_summary | transcript_chunk`, embedding cache, meta JSON) +
  dim-suffixed `vec_vault_items_<N>` virtual table
- `ingest_cursors` — per-file (sha1) resume state
- `mcp_servers` — fleet rows rendered to `mcp.json` (a user row named
  `octave_recall` shadows the built-in; user wins)
- `pi_runners` — which runner (this host or a remote PiHost over WsTransport)
  spawns which user's pi (ADR 0005)
- `inference_config` (singleton) + `model_tag_defs` + tag map JSON

## Rich-UI transport contract

- Tool call args + output **always** travel to the client; rendered
  collapsed; output preview capped at 8000 chars with `outputTruncated`.
- Thinking blocks always emitted; visibility is a client preference.
- `show_form` round-trips one JSON value; cancel is an honest tool result
  ("user cancelled — do not assume values").

## Design principles

- **Local-first** — all data on-prem; the only external calls are the
  user-configured inference/embedding endpoints.
- **Delegation over reimplementation** — commodity agent-runtime problems
  (loop, MCP client, compaction, provider matrix) go to pi, version-pinned
  with a conformance suite; Octave spends its hours on life context.
- **Config as the interface** — Octave and pi communicate through rendered
  files (`models.json`, `mcp.json`, skills, context, gate policy) plus a
  documented RPC protocol, not bespoke patches.
- **Honest failure** — loud errors over silent guesses: unconfigured
  inference 503s, cancelled forms say "cancelled", malformed config degrades
  to untagged with a warning, ingest failures never block chat.
- **Single trust domain** — auth scopes views; the gate is a guardrail.

## Further reading

- [ADR 0004 — delegation to pi](adr/0004-agent-runtime-delegation-to-pi.md) (shipped)
- [ADR 0005 — split runtime / transport seam](adr/0005-split-runtime-transport-seam.md)
- [API reference](API.md) · [Development guide](DEVELOPMENT.md)
- Swap plan + phase logs: [`plans/2026-12-17-pi-runtime-swap-plan.md`](../plans/2026-12-17-pi-runtime-swap-plan.md)

> ⚠️ `docs/diagrams/` predates the pi swap; each file carries a stale banner.
