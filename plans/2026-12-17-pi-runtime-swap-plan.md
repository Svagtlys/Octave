# Octave → pi runtime swap — plan

**Status: COMPLETE 2026-12-18 — Phases 0–5 shipped on `pi-runtime`.**
Phase 5: summaries rebuilt on pi transcripts (live-verified), model catalog
served by pi (throwaway RPC, ~350 ms), `octave/inference/` deleted, docs
rewritten. Remaining parked items (multi-PC WsTransport integration pass,
runners settings UI, charts) are in the README roadmap.
Original approval: APPROVED 2026-12-17 — Phase 0 spike passed, ADR 0004 recorded.**
History fallback: tag `pre-pi` + branch `archive/pre-pi` (`origin/develop` @
221f842); conversion runs on branch `pi-runtime` (worktree `../Octave-pi`).

---

## 1. What changes, in one paragraph

Octave stops being an agent harness and becomes a **product shell around pi**: a
single-user-by-training multi-account FastAPI service that owns auth, session index,
curated standing context, skill *files*, MCP fleet configuration, and the web UI; while
one `pi --mode rpc` subprocess per active session (MIT-licensed, pinned version) owns
the agent loop, provider/model management, MCP client behavior, skills discovery,
compaction, and transcript persistence. Octave's own vector store survives as a
**recall MCP server**, not as context management.

## 2. Target architecture

```
React frontend ── REST ──► FastAPI shell (kept: auth, session index, vault-config,
     ▲                     skills projection, mcp.json renderer, WS hub v2)
     │ WebSocket                │
     │ pi events + tool cards   │ spawns & supervises (stdio JSONL, RPC mode)
     │                          ▼
     │                   pi --mode rpc   (one per active session)
     │                    ├─ extensions: octave-context, octave-tools (rich UI tools),
     │                    │               octave-gate (permission/sandbox)
     │                    ├─ skills/: SKILL.md dirs projected from the vault DB
     │                    ├─ mcp.json: rendered per-session from Octave fleet config
     │                    └─ session JSONL (pi-owned transcript, --session-dir)
     │
     └─► recall MCP server (Octave, Python/FastMCP over the existing vec0 vault)
             ▲
             └─ ingest: JSONL watcher → chunk + embed new turns (small OpenAI-dialect
                embeddings client, NOT the old inference package)
```

Key inversions of current design:

- **Transcript source of truth moves to pi session JSONL.** Octave's `events`
  transcript becomes a read-mostly index (or is dropped; session list can be derived
  from JSONL). `EventStore` seq machinery stops being load-bearing for chat.
- **Context management = config resolution + skill files + pull-based recall.**
  Standing context (preferences, named assignments) is resolved by FastAPI at spawn
  into a per-session context file; a pi extension injects it once at session start.
  Skills ride pi's native progressive disclosure. Everything else is a tool the model
  calls (`recall_memory`).
- **Multi-agent rosters are descoped for the swap.** One pi process = one agent per
  session. Inter-agent work returns post-1.0 via subagent tooling, not the router.

## 3. Package inventory: delete / keep / repurpose

### Backend (`backend/src/octave/`)

| Path | Disposition | Notes |
|---|---|---|
| `auth/*` | **KEEP** verbatim | pi has nothing here; it's the shell's crown jewel |
| `websocket/hub.py` | **KEEP**, repurpose | v2 protocol = mapped pi events (see §6) |
| `websocket/connection.py` | **MODIFY** | command surface changes (prompt/steer/abort/model/fork) |
| `db/` (core) | **KEEP** | adapter seam, `_bootstrap`, migrations infra, auth models |
| `db/models/sessions.py`, `event_store.py` | **INDEX-ONLY / LIKELY DELETE** | decision D1 (§9): keep a thin `sessions` index (owner, name, agent, `pi_session_path`); retire per-event transcript writes |
| `db/models/vault.py`, `vault_store.py` | **KEEP** | becomes vault-*config* + recall store (skills rows become projections, not runtime reads) |
| `db/models/mcp.py`, mcp config/tag stores | **KEEP** config, **DELETE** tagging | fleet config stays DB-owned; tool tagging was for vault population — gone with the archiver |
| `db/models/inference.py`, `inference/*` | **DELETE** | pi owns providers/models/streaming; settings UI renders pi's `models.json` instead (§5.3). Embedding call for ingest = ~50-line httpx client, lives in the recall server |
| `db/models/instances.py`, `agent/instances.py`, `agent/registry.py` | **KEEP as config** | `agents` table = definition + assignments only; `agent_instances` (per-session live rows) deleted — liveness is now "does the RPC subprocess exist" (supervisor state, not DB) |
| `agent/loop.py`, `executor.py`, `mcp_executor.py`, `turn_runner.py`, `composition.py`, `streaming.py`, `meta_tools.py` | **DELETE** | replaced by pi's loop |
| `agent/router.py`, `agent/decider.py` | **DELETE** (descoped) | single agent per session for v1 of the swap |
| `agent/summaries.py` | **REPURPOSE** | keep the prompt/covered-seq logic; source transcript from JSONL ingest, generate via a plain completion call (or a `pi --print` one-shot) |
| `mcp/*` (client, transport, manager, registry, sync, probe, secrets) | **DELETE** | pi's MCP client replaces all of it (and adds exposure/deferred/codemode). Config persistence stays (§5.2) |
| `context/injection.py` | **REPURPOSE** | selection logic (owner scope, `global` tag ∩ agent tags ∪ named assignments) stays as a FastAPI resolver emitting the context file; delivery via extension |
| `context/archiver.py`, `brackets.py`, `chunks.py`, `budget.py`, `tool_availability.py` | **DELETE / MIGRATE** | chunking migrates into JSONL ingest worker; bracket logic dies with the events transcript |
| `tools/translate.py` | **DELETE** | |
| `routes/*` | keep auth/sessions/vault/agents (slim); `mcp_servers.py` → config + "rendered/last-synced" state; `summaries.py` → ingest-driven; `settings_inference.py` → renders pi models.json; **DELETE** `mcp_tags.py` |
| `middleware.py`, `app.py`, `errors` | KEEP | |

Net: of ~38k lines, roughly the `inference/` (≈3k LOC) + `mcp/` (≈4.5k) +
agent-loop/router (≈4k) + archiver (≈1.5k) + `tools/translate` + tags ≈ **13–15k LOC
deleted**, replaced by ≈ **1.5–2k LOC Python supervisor/ingest/renderer** + a TS
extension pack (§5.4). Auth, db infra, vault config CRUD, and the frontend mostly survive.

### Frontend (`frontend/src/`)

- **KEEP:** shell, auth views, SessionsHub, McpServersView + form (retargeted to
  fleet-config semantics), AgentsView (definitions/assignments), VaultBrowserView
  (becomes skills/preferences editor — skills edit → SKILL.md projection preview).
- **REWRITE:** `SessionChatView` + `useSessionSocket` → v2 protocol (§6): render
  thinking/text/toolcall streams, tool cards, steering/queue UI, model switcher
  (pi gives this for free), fork/branch controls (free).
- **NEW:** `toolRenderers/` registry: `toolName → React component`, reads
  `ToolResult.details` / tool args. Catalog in §5.5.
- **DELETE:** ModelTagsCard, ToolTagEditor/Registry views, tag editors riding
  `mcp_tags`, model tag plumbing (`modelTags.ts`).

## 4. Hard constraints (bake in from day one)

1. **Pin pi exactly** (`pi-coding-agent@1.10.0` in the Docker image; upgrade = explicit
   PR with RPC conformance run). The JSONL protocol is documented but pre-1.0 stability
   is not our assumption. Vendored in `docker-compose`.
2. **Framing:** split pi stdout on LF only (never Node `readline`-style Unicode
   separators). Docs' Python binary-pipe example is the seed, not the answer — wrap it
   with correlation ids, deadlines, stderr capture (stderr ≠ protocol).
3. **One pi process per active session**, idle-reaped after TTL (session resume = respawn
   against `--session-dir` + stored pi session path). RAM is fine (Node ~tens of MB each);
   inference is remote (Lemonade), so N processes don't serialize.
4. **Per-user pi home** (`PI_CODING_AGENT_DIR` + cwd sandbox per user): user-scoped
   `mcp.json`, `skills/`, context file, session dir. **Security honesty:** all pi
   processes share one OS user, so this is one trust domain — fine for the family/homelab
   instance (local-first), and the UI must not pretend otherwise. `octave-gate`
   extension is a guardrail (default: deny `bash` and writes outside cwd), not a sandbox.
   Record this in the ADR.
5. `--no-session` is NOT used; we use pi's session persistence (`--session-dir`), since
   transcript-as-JSONL is the new source of truth.

## 5. New / changed components

### 5.1 `pi_bridge/` (Python, new, ~600–800 LOC)

`PiSupervisor`: spawn/reap `pi --mode rpc` per session; correlation-id request queue;
event pump → WS hub v2 (translates pi event vocabulary → Octave event names, attaches
session/user ids); command surface (`prompt`/`steer`/`follow_up`/`abort`/`set_model`/
`new_session`/`switch_session`/`fork`) from WS; crash detection + respawn +
`get_messages` re-sync on WS reconnect (use `agent_settled` for turn-complete).

### 5.2 MCP fleet config renderer

DB rows (kept) → per-user `mcp.json` written atomically at login/spawn/UI-save;
pi's `/reload` equivalent isn't reachable headlessly per-change — document that fleet
edits take effect on next respawn, or restart the session's pi process. Exposure
policies (`direct|codemode|deferred|hidden`, `toolExposure`) become first-class columns
in `mcp_servers` (replaces tool-tagging's intent: *scale control*, not vault routing).

### 5.3 Settings → pi config renderers

Inference settings UI keeps DB as editor, renders pi `models.json` (custom provider for
Lemonade; model tags live there as pi model IDs per the rig recipe table). DB tables
`inference_config`/`model_tags` drop in the cleanup phase.

### 5.4 Extension pack `runtime/extensions/` (TypeScript, new, ~500–800 LOC)

- `octave-context.ts` — reads per-session `context.json` (rendered by FastAPI: resolved
  preferences/prompt blocks); injects once at session start as a durable entry so
  transcripts replay deterministically.
- `octave-tools.ts` — registers the rich-UI tool family (§5.5) + `recall_memory`
  pointing at the Octave MCP server (via `mcp.json` instead, probably — extension only
  if we want the tool hidden from direct MCP naming).
- `octave-gate.ts` — `tool_call` interceptor: deny `bash` (or allowlist read-only),
  path-guard writes to the user's cwd; approval round-trip via RPC `confirm` dialog
  surfaced in the web UI.

### 5.5 Structured response catalog (the non-text response types)

Contract: each tool ships `details` (structured, never sent to model) + a stable
`octave.ui/v1` shape; frontend maps tool name → renderer.
v1 catalog: `show_card` (title/body/meta), `show_table`, `show_chart` (spec passthrough),
`show_form` (**interactive**: extension blocks until the web UI POSTs a response via the
WS hub; extension resolves as tool result — this is how confirm/select/editor RPC *and*
richer widgets work), `render_markdown` is the text fallback. Unknown tool → generic
collapsible card (always render something from `content`).

### 5.6 Skills projection

Vault DB `skills` items stay the editor source of truth (ownership, CRUD UI, API); a
projector materializes `skills/<name>/SKILL.md` into each user's pi dir on change
(frontmatter: name = id, description = routing text; body = current item content;
linked tools/prompts rendered as instructions text — templating migrates to plain
references). Pi's native skill discovery handles injection → `context_injection`
runtime path only covers preferences/prompts after this lands.

### 5.7 Recall MCP server + ingest (Python, new, ~800–1000 LOC)

FastMCP server over the existing vec0 vault: `recall_memory(query, kinds?, k?)`
(prefs/prompts/session_summary/transcript_chunk), optionally `remember(note)` writing
a vault item (user-curated queue). Ingest worker: watch `--session-dir` JSONL, tail
per-session, chunk turns (existing `chunks.py` logic migrates), embed via a thin
OpenAI-dialect embeddings client, deterministic ids from pi entry ids → idempotent.
Summaries regenerate per existing freshness rule (covered-entry vs latest).

## 6. WebSocket protocol v2 (frontend contract)

Commands (client→server): `prompt`, `steer`, `follow_up`, `abort`, `set_model`,
`new_session`, `fork`, `ui_response` (form/approval postback).
Events (server→client): `chat_delta{text,thinking,toolcall}`, `tool_start`,
`tool_update`, `tool_end{details}` , `turn_settled`, `queue_state`, `compaction`,
`retry`, `pi_process_state`, `extension_ui_request` (select/confirm/input → web
dialogs). Translation table lives in `pi_bridge` — one module, golden-file tested
against recorded pi event fixtures.

## 7. Phases

**Phase 0 — Spike (≈2 days). ✅ DONE 2026-12-17** (`~/pi-octave-spike/`, see its
README findings): all kill criteria clear — 0.7s spawn→ready, 14s
prompt→settled on the resident big model, `details` intact over JSONL,
`confirm` round-trips both ways. Note: `extension_ui_response` is shaped
per-method (`confirm`→`confirmed`, `select/input`→`value`; wrong shape resolves
falsy *silently*). Python RPC client against `pi --mode rpc` inside
FastAPI; one session end-to-end: WS prompt → streamed deltas in existing chat view
(minimal renderer) → one `octave-tools` `show_card` rendered as a card. Kill criteria:
framing pain, latency, or extension loading in RPC mode blocks us → stop, revisit.

**Phase 1 — Parity (≈1–1.5 weeks).** Supervisor with idle-reap + crash respawn +
resync; WS v2 for chat (prompt/steer/abort/model switch); session index maps
Octave session ↔ pi session path; per-user pi home. **Feature-frozen gate:** chat at
parity = current chat UX. Only *then* delete `agent/loop|executor|turn_runner|
streaming`, `mcp/*`, `tools/translate`, `inference/*` (each deletion = its own PR + ADR).

**Phase 2 — Fleet & gates (≈3–4 days).** `mcp.json` renderer + exposure columns;
`octave-gate`; MCP ServersView retargeted; delete `mcp_tags` route/views.
STATUS: `mcp.json` renderer ✅ (P2-1), `octave-gate` extension + policy
projection ✅ (P2-2, live-verified: bash attempt blocked, reason surfaced),
MCP ServersView retargeted to config CRUD + restart hint ✅, `mcp_tags`
deleted ✅ (with deletion PR 2), `pi_runners` registry (table, store,
owner-only CRUD w/ token redaction, runtime→WsTransport routing, loud
unknown/disabled failures) ✅. P3-1/2 pulled forward: standing-context
projection (`octave-context.json` from identity+preference+prompt vault
rows, injected via `octave-context` extension as a diffed prompt section —
live-verified: seeded preference answered verbatim) and skills projection
(vault skills → `skills/<slug>/SKILL.md`, DB-owned dir, traversal-guarded
render_tree) ✅. P3-3 recall MCP server ✅: stdio server (recall_memory/
remember/list_memories) registered as a BUILT-IN in every rendered
mcp.json (user row may shadow the name; user wins), embeddings via
Lemonade `Qwen3-Embedding-4B-GGUF-F16` (2560-dim — set
OCTAVE_DB_EMBEDDING_DIM=2560), `note` VaultKind added. **SCISSORS TEST
PASSED live** (2026-12-18): remember-in-A → cold recall in B answered
verbatim, tool cards observed on the wire. Side-quest fixed: two-writer
processes made deferred-BEGIN read→write upgrades die instantly — all
sqlite engines now BEGIN IMMEDIATE (regression test in db/test_bootstrap;
live: 5s lock wait resolved instead of 500). POSTMORTEM SAME DAY: that
BEGIN IMMEDIATE was itself a regression — with reads also taking the
write lock, any request overlapping two sessions (identity + sliding
touch) self-deadlocked: 5s busy_timeout chained across requests = the
30s-frozen-UI report. Final posture: backend engines DEFERRED (guarded
by an overlap regression test), the recall MCP server runs its own
IMMEDIATE engine (DbConfig.write_immediate — single-flow process, safe),
and commit_writes (db/locking.py) retries the rare deferred read->write
upgrade BUSY on the two proven endpoints (session create, login). Live:
zero concurrent-GET stalls during a turn; scissors PASS unchanged. P3-4 JSONL ingest ✅: pure parser (pi JSONL v3; user+assistant text
only, thinking/tool noise dropped), ingest_cursors table (byte-offset,
crash-safe — vault+cursor commit as ONE txn; sha1(file)+seq chunk ids
dedupe), sweeps at SPAWN budgeted (OCTAVE_PI_INGEST_ENABLED,
_MAX_CHUNKS=80), advisory-only. EXIT GATE PASSED live (2026-12-18):
'attic AC capacitor, March' chatted without asking to remember ->
fresh session recalled it: 'the transcript chunks are the only
record'. Backend 803. Phase 3 CLOSED. Remaining: exposure columns (pi
`exposure`/`toolExposure` per server, if we want per-agent scoping —
evaluate after recall MCP ships), SettingsView runners UI (v1 configures
runtime_host out-of-band).

**Phase 3 — Context & skills (≈1 week).** Context-file renderer + `octave-context`
extension (preferences/prompts); skills projection; recall MCP server + JSONL ingest;
retire `context/archiver|brackets` and events-transcript writes (ADR; keep tables
read-only one release, then migration to drop).

**Phase 4 — Rich UI (≈3–5 days).** ✅ (2026-12-18):
`show_form` round-trip (spec-in-placeholder `__octave_form__` envelope;
translation upgrades the input dialog to method 'form'; web UI renders
text/textarea/select/checkbox with required validation; one JSON value
back through the recorded raw 'input' contract). Live gate passed:
select+checkbox submitted, model used the values. Table renderer for
array-of-objects tool output (row-capped 25, raw-JSON fallback +
"+N more"). Unknown-tool fallback: card always renders name+status+
collapsible args/output — verified.

**Phase 5 — Consolidation. ✅ SHIPPED 2026-12-18.** Summaries rebuilt on the
pi transcript + direct chat endpoint (old summarizer shim and the whole
`octave/agent/` package deleted); Settings→Inference renders each pi home's
`local-models.json`, model listing + capability probe answered by pi
(`pi_bridge/model_catalog`); `octave/inference/` deleted end to end; smoke
scripts for the dead stack removed; ARCHITECTURE.md + README + DEVELOPMENT.md
rewritten, ADR-0004 → shipped, diagrams bannered.

Total: **~4–5 weeks of focused effort**, with a working app at every phase boundary
(old path deleted only after new path passes its gate).

### Phase 1 issue breakdown (PR-sized units, start here)

1. **`octave/pi_bridge/client.py`** — port spike `pi_client.py` (framing,
   correlation, ui_response pass-through, EOF handling) + unit tests over a fake
   subprocess (slow-line, huge-line, interleaved ids, EOF-mid-request).
2. **Golden conformance fixtures** — translate spike `out/events.jsonl` into
   recorded-fixture harness; record a fresh set per pinned-pi upgrade PR.
3. **`pi_bridge/supervisor.py`** — per-session spawn/reap (idle TTL),
   respawn-on-crash, `get_messages` re-sync; supervisor state is liveness
   (replaces `agent_instances` reads).
4. ✅ **pihome renderer** (`pi_bridge/pihome.py`, landed with P1-5) —
   per-user `PI_CODING_AGENT_DIR` from a deployer template dir; atomic
   idempotent writes, 0700 homes / 0600 secrets, path-shaped ids fail
   loud, shared npm/extensions symlinks, `render_json()` seam for the
   Phase-3 context writer & Phase-5 models.json renderers.
5. ✅ **Session mapping** (`pi_bridge/spawn_plan.py` + migration
   `e7b1c4d8a3f6`) — `sessions.pi_session_id` + `runtime_host`; spawn
   pre-nominates the Octave id via `--session-id` (create-or-resume in
   one flag; pi re-IDs from fork/new_session recorded via
   `SessionStore.set_pi_session`). Thin-index derived columns still land
   with the Phase-3 ingest hook.
6. **Event translation module** — pi → WS v2, single dispatch point (incl.
   per-method `extension_ui_response` shaping gotcha); golden-tested on (2).
7. ✅ **WS v2 command surface** (`pi_bridge/config.py|runtime.py|
   lifespan.py` + `connection.py` routing, landed as P1-7) —
   `OCTAVE_PI_RUNTIME=1` env switch; user_message routes to
   `PiRuntime.prompt`, plus `pi_steer/pi_follow_up/pi_abort/pi_set_model/
   pi_ui_response` frames; frames out: `pi_event` (P1-6 envelope) +
   `pi_status` (liveness incl. crash_info). Dialog method recorded
   server-side from the request stream — the client can never name pi's
   response field shape. CRASHED sessions resume on next command;
   FAILED stays sticky. Legacy path untouched when flag off.
8. **Frontend parity** — `useSessionSocket` v2 + streamed render (delta /
   thinking-block / tool lines); Playwright parity test vs old chat UX.

**Transport seam (ADR 0005, landed with P1-3):** `PiTransport` protocol —
`SubprocessTransport` (sandboxed, in-container) and `WsTransport` →
`octave/pi_bridge/host.py` daemon (personal-PC mode; localhost-bound,
bearer token, control frames for pid/stderr/exit; recommended link =
outbound reverse SSH tunnel). Supervisor injects `transport_factory`.
Follow-on units: **P1-5** gains `sessions.runtime_host` (local | runner);
Phase 2 gains the `pi_runners` registry table; remote pi-home config sync
deliberately deferred (v1 daemon uses fixed local config).
9–12. **Deletion PRs (after parity gate, each refs ADR 0004):** 9) drop
   `agent/{loop,executor,mcp_executor,turn_runner,composition,streaming,
   meta_tools,router,decider}` ✅ (`7dbe097`, also excised the legacy WS chat
   path — no runtime configured now answers prompts with a config error);
   10) drop `octave/mcp/` runtime + `tools/translate` ✅ (`a5d49a2`, kept the
   config plane — `config*`, `secrets`, `global_config_store` — which the
   Phase-2 mcp.json renderer projects; routes slimmed to row CRUD);
   11) ~~drop `octave/inference/`~~ **deferred to Phase 5**: the summarizer
   (live feature) and the inference settings UI still consume it; deleting it
   now would force the Phase-5 models.json renderer to ship early. Scope
   change recorded here per ADR 0004's "human reviews architectural changes";
   12) drop `agent_instances` runtime rows + `context/{archiver,brackets}`
   ✅ (`a359b7b`, widened to the whole orphaned `octave/context/` package +
   registry/roster endpoints + migration `f3b9a2c6d4e8` dropping the table;
   transcript writes are off — pi owns the JSONL, D1-b satisfied).

   **Phase 1 gate: PASSED 2026-12-17** — backend 764 · frontend 230 · lint/
   typecheck clean · live E2E (real app + real pi + Lemonade, browser-shaped
   WS handshake, streamed thinking/delta/settled) green after all deletions.

Phase 2–5 units get their own breakdowns when their gate approaches.

## 8. Test strategy

- **RPC conformance harness:** recorded pi event fixtures (streaming, tool loop,
  error, compaction, retry) → translation golden tests; rerun against pinned pi on
  upgrade PRs.
- Keep: auth/store/vault tests (they survive untouched).
- Port the MCP *client* conformance suite's intent: our surface becomes "pi does
  MCP"; drop the suite rather than translating it.
- E2E: Playwright — login → new session → prompt (stubbed local echo model in CI,
  Lemonade in nightly) → card render → form postback.

## 9. Decisions (resolved 2026-12-17)

| # | Question | Resolution |
|---|---|---|
| D1 | `events` transcript fate | **(b) thin index**: `sessions` row (id, owner, name, agent, `pi_session_path`) + derived `last_activity`/preview refreshed by the ingest tailer; `octave reindex` rebuild command; no per-event rows after cutover |
| D2 | Supervisor language | **Python subprocess** (confirm at Phase 1 start) |
| D3 | Multi-agent sessions | **DELETE** router/decider with the swap; design spec retained as seed for a future subagent-tool extension |
| D4 | Interactive widgets | RPC `select/confirm/input/editor` first (free), custom `show_form` tool second (richer) |
| D5 | Where recall embeddings run | Lemonade embedding model (recommended, keep it in `.env`) vs local `sentence-transformers` in the server container |
| D6 | License posture | MIT pi inside AGPL Octave is compatible; add pi to NOTICE + version pin doc |
| D7 | Session identity | Octave keeps its own session ids and stores `pi_session_path` (recommended) vs exposing pi session files as the product unit |
| Sec | Multi-user isolation | **Single trust domain** (family/homelab): auth scopes *view*, not *isolation*; `octave-gate` is a guardrail vs the model, not vs user #2; README + ADR must say so. **Per-user OS-user/container isolation is on the books** — revisit when a concrete use case (e.g., sharing the instance outside the household) materializes. |

## 9.5 Product thesis — the scissors test

Octave exists because current open-source harnesses are tuned for **repo context**
(files, git, diffs), not **life context** (who I am, what my things are, where they
live, what my documents say). North-star acceptance scenario, to be wired as an E2E
test once Phase 3 lands:

> "Where did I put the scissors?" succeeds end-to-end via three legs:
> **(a) identity** — standing config (owner profile injected at session start);
> **(b) object memory** — curated/remembered items (`red Fiskars, left kitchen drawer`)
> reachable through `recall_memory`, with a capture path that makes saving one cheap;
> **(c) personal data plane** — MCP servers over the user's own stores (paperless-ngx
> already exists on this network; Immich/Home Assistant are the obvious next probes),
> defaulted to `deferred` exposure.

This sharpens two things the plan otherwise under-weights: the recall server's
**write path** (`remember` stops being optional; active capture and passive transcript
ingest are distinct sources to keep provenance on) and the **memory item schema**
(must tolerate attachments/images for "what it looks like" even though text-first
ships first). Recall quality and capture UX outrank rich-UI polish.

## 10. What this does *not* buy us

Proactivity (schedules/watchers were never built — it stays an MCP-server-on-rails
roadmap item); pgvector (unchanged plan); the Agent Manager dashboard beyond
definitions/assignments; and honest multi-user *isolation* (§4.4, resolved: single
trust domain for now). Per §9.5, the harness was never the point — this plan trades
harness-building for product velocity deliberately.

---

## Addendum — Phase 6a: device pairing & dial-in hosts (2026-12-19)

A paired PC/laptop runs `@octave/pi-host` (Node ≥18, no Python, no admin,
Windows-first): it dials OUT to Octave, redeems a one-time pairing code, and
hosts pi processes on demand. Sessions of the assigned user route to their
machine automatically.

**Parity contract** (verified live 2026-12-19 — a device session called
`mcp__octave_recall__remember`, the memory landed server-side, the answer
streamed back): the home bundle (13–14 files) is byte-identical to what a
local spawn renders — models.json, settings.json, local-models.json (also
at `.pi/agent/`, the path the pi-local-models extension actually reads),
mcp.json (recall via the bundled stdio bridge → `POST /api/devices/recall`,
device-token auth), extensions, skills, standing context. Device tokens are
reach-protection inside the single trust domain, never sandboxing.

Gotchas discovered (each cost a day; recorded so the next Windows pass
doesn't): pi's MCP exposure defaults to *codemode* — tools invisible to the
model unless `exposure: "direct"`; pi resolves relative stdio args against
somewhere that isn't cwd — the host rewrites `__OCTAVE_HOME__` post-unzip;
set_model must retry across extension-registration latency (background task,
first prompt joins); a request touching two SQLite engines must commit its
read txn first; small models (≤4B) loop on direct tool-calls via Lemonade —
default-model choice is a deployment decision, not a platform guarantee.

Remaining Phase 6 polish (parked): verify the real Windows laptop end-to-end,
`--pi-version` pin flag, transcript upload-back so vault ingest covers device
sessions (transcripts currently live only on the device).
