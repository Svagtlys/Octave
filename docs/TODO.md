# Octave — Development Todo List

> **Start here:** [HANDOFF.md](HANDOFF.md) — live operational state, deploy
> recipe, infra gotchas (Lemonade/Qdrant/pi-homes), and pending actions as of
> this session. TODO.md below is the durable roadmap.

> **Partly historical (2026-12-18):** several sections here predate the pi
> runtime swap ([ADR 0004](adr/0004-agent-runtime-delegation-to-pi.md)) —
> items they deleted (agent loop, message routing, multi-agent workflows,
> the in-house inference adapter) are marked done-by-replacement in the
> ADR, not here. The living roadmap is the **Roadmap** section of
> [README.md](../README.md).

## Project Foundation

- [ ] 1. Initialize Python backend project structure (virtual env, dependencies, FastAPI/Flask server)
- [ ] 2. Initialize React frontend project structure (Vite/Create React App, routing setup)
- [ ] 3. Establish backend-frontend communication layer (REST API + WebSocket for real-time chat)
- [x] 4. Set up vector-capable database schema and ORM (SQLite with vec0 extension; pgvector deferred to a pluggable adapter; Alembic for migrations) — PR #84

---

## UI — Core Layout

- [ ] 1. Build main application shell (navigation, sidebar, content area)
- [ ] 2. Create responsive layout components and shared UI component library

---

## UI — Chat Interface

- [ ] 1. Build chat message display component (user/agent messages, timestamps)
- [ ] 2. Implement chat input component (text area, send button, attachment support)
  - [x] image attachments: 📎 button + paste + drag-drop → pi ImageContent
        (needs pi-local-models labels patch for vision — shipped 2026-12-31)
  - [ ] image HISTORY: pi stores image bytes in the session file; ingest
        currently replays text only, so reopened pages show no thumbnails.
        Thread image blocks through pi_bridge/ingest + the transcript
        endpoint (or serve a per-message image URL).
- [ ] 3. Create real-time message streaming (SSE/WebSocket integration for agent responses)
- [ ] 4. Add conversation history management (list, switch, delete conversations)

---

## UI — MCP Connector View

- [x] 1. Build MCP server list view (connected servers, status indicators) — PR #171
- [ ] 2. Create MCP server add/edit/remove UI (configuration form, connection testing)
- [ ] 3. Build MCP tool explorer (browse available tools per server, view tool schemas)
- [ ] 4. Add MCP tool invocation interface (manual tool testing/debugging UI)

---

## UI — Context Manager View

- [ ] 1. Build context vault browser (skills, prompts, preferences categories)
- [ ] 2. Create context item editor (CRUD for skills, prompts, preferences)
- [ ] 3. Build agent context viewer (current running context, injected items)

---

## UI — Agent Manager View

- [ ] 1. Build agent status dashboard (list running agents, states, progress indicators)
- [ ] 2. Add agent panel to chat interface (show active agent context alongside conversation)
- [ ] 3. Create agent result viewer (browse outputs from completed agent runs)

---

## UI — Settings

- [ ] 1. Create inference engine settings panel (endpoint URL, API key, model selection)
- [ ] 2. Build MCP global settings (default transport, timeout, retry policy)
- [ ] 3. Create user preferences panel (theme, language, default models)

---

## Inference Engine Connector

- [ ] 1. Design pluggable inference engine interface (abstract base class for engine adapters)
- [ ] 2. Implement generic REST-based inference adapter (OpenAI-compatible API format)
- [ ] 3. Add streaming response support for real-time token output
- [ ] 4. Build prompt assembly pipeline (receives assembled context from Context Manager, constructs final prompt for inference)
- [ ] 5. Add engine health check and fallback mechanism
- [ ] 6. Add embedding model support (generate vector embeddings for context indexing and semantic search)
- [ ] 7. Implement model tagging system (label models with capability tags, e.g., "thinking", "coding", "quick")

---

## MCP Connector

- [ ] 1. Implement MCP client core (JSON-RPC 2.0 transport layer)
- [x] 2. Add MCP stdio transport support (spawn subprocess servers) — PR #81 (transport behind `open_transport`) + PR #91 (subprocess exit capture, manual restart); config persistence + Settings UI wiring deferred to #7/UI
- [ ] 3. Add MCP HTTP/SSE transport support (remote server connections) — reduced by PR #81 to config persistence + Settings UI wiring; Streamable HTTP exists behind `open_transport` (legacy SSE deliberately not wrapped)
- [x] 4. Build server lifecycle manager (start, stop, restart, health monitoring) — PR #93 (per-server supervisors, backoff + crash-loop, probe-on-timeout; REST surface deferred to MCP Connector UI)
- [x] 5. Implement tool discovery and caching (fetch tools, schemas, descriptions) — PR #98 (ToolRegistry inventory; event-driven invalidation; cursor pagination deferred to follow-up issue)
- [x] 6. Create tool execution engine (invoke tools, handle responses/errors, timeouts) — PR #98 ((server_id, tool_name) surface over McpClient.call_tool)
- [x] 7. Add MCP server configuration persistence (store server configs in the unified database) — PR #144 (`McpConfigStore` + headers column + DB-backed `mcp_lifespan` boot)
- [ ] 8. Implement MCP tool tagging system (label tools for internal Octave use, e.g., context retrieval, file operations)
- [ ] 9. Add tool re-naming support (map custom names to underlying MCP tool names for agent-facing clarity)
- [ ] 10. Add tool re-describing support (override tool descriptions for agents while preserving original MCP mapping)

---

## Context Manager

- [ ] 1. Design context vault data model (skills, prompts, preferences, agent state schemas)
- [x] 2. Implement vector-capable storage layer for context vault (CRUD operations, queries, vector indexing) — PR #97
- [ ] 3. Build context vault using tagged MCP tools (discover and invoke tagged tools to populate skills, prompts, and preferences into the vault) [Depends on: MCP Connector #8–10]
- [x] 4. Create context injection engine (select relevant context items based on rules/triggers) — PR #117 (dual-tag + additive-assignment selection; session-start durability via `context_injection` transcript event; `every_turn` and found-context deferred)
- [x] 5. Implement agent context lifecycle (receive full context from completed agent runs via Agent Manager, embed into vector DB for future linked agent runs to query) — PR #114 (pull-only `ContextArchiver` over reconstructed turn brackets; verbatim `transcript_chunk` writer; Tier-1 `session_summary` embedding via read-modify-write; new `octave.context` plane)
- [x] 6. Add context relevance scoring or filtering (token budget management, priority ranking) — PR #148 (fail-loud token budget: min(model window × 0.25, per-agent); char-estimate counting; truncation rejected; relevance ranking deferred to CM #11)
- [ ] 7. Build external database adapter interface (optional MCP-provided database override)
- [ ] 8. Implement skill-to-tool/prompt linking (associate skills with specific tools or prompts)
- [ ] 9. Add skill parameter templating (auto-replace placeholder parameters in skills with linked tool/prompt names)
- [ ] 10. Add conversation-to-vector indexing (convert conversation messages into embeddings stored in the vector DB for semantic search)
- [ ] 11. Build vector search query interface (allow agents and context manager to perform semantic similarity search across conversations and vault items)
- [ ] 12. Add skill-to-model linking via tags (attach required model tags to skills; resolve to matching models at runtime)

---

## Agent Manager

- [x] 1. Design agent lifecycle model (definition active/paused gate; instance spawn → idle ⇄ active → destroy) — PR #105 (lifecycle vocabulary, `agent_instances` table, `AgentInstanceManager`; router/registry/scheduling remain #2–6)
- [x] 2. Build agent registry (track running agents, their IDs, status, and assigned context) — PR #106 (read-only `AgentRegistry` over `agent_instances ⋈ agents`; no new table)
- [x] 3. Implement agent message routing (deliver messages to correct agent, broadcast when needed) — PR #107 (session-level `MessageRouter` driver, `TurnDecider`/`TurnRunner` ports, `EventStore` transcript write path; LLM decider default, decision-model decider deferred to follow-up)
- [x] 4. Create agent result collection (capture agent outputs and make them queryable) — PR #108 (session-scoped `SessionSummarizer`: LLM-written `session_summary` vault items cached over the transcript, `TranscriptDigest` seam; vault kinds renamed `session_summary`/`transcript_chunk`)
- [ ] 5. Build inter-agent result sharing (allow agents to request and receive results from other agents)
- [ ] 6. Add agent priority and scheduling (queue management, resource constraints)

---

## Integration & Testing

- [ ] 1. Wire end-to-end flow: User message → Context assembly → Inference → MCP tool calls → Response
- [ ] 2. Create integration tests for inference connector
- [ ] 3. Create integration tests for MCP connector (mock servers)
- [ ] 4. Create integration tests for context injection pipeline
- [ ] 5. Build basic smoke tests for UI components
- [ ] 6. Create integration tests for agent manager (multi-agent workflows)

---

## Summary

| Area | Items |
|------|-------|
| Project Foundation | 4 |
| UI — Core Layout | 2 |
| UI — Chat Interface | 4 |
| UI — MCP Connector View | 4 |
| UI — Context Manager View | 3 |
| UI — Settings | 3 |
| UI — Agent Manager View | 3 |
| Inference Engine Connector | 7 |
| MCP Connector | 10 |
| Context Manager | 12 |
| Agent Manager | 6 |
| Integration & Testing | 6 |
| **Total** | **64** |

## UI — Desktop layout (added 2027-01-01)

The Notebook UI (E³) is phone-first and reads great there; on desktop
it wastes width. Desktop-catered pass WITHOUT losing the paper skin or
the mobile layout:

- [ ] ≥1024px: ToC as a persistent left column (narrow, notebook
      heads only) beside the current page — navigation stays the book,
      just laid out for width
- [ ] Chat transcript: two-column friendly (generous measure, readable
      line length), composer not pinned to a phone-width column
- [ ] Hover affordances (the ⋯/✎ controls currently rely on touch
      targets): reveal-on-hover, keyboard shortcuts (n = new page,
      / = focus composer, ⌘K = ToC)
- [ ] Ribbon rail (pinned pages) — use the right edge properly at
      desktop widths instead of the mobile fold
- [ ] Breakpoint audit: Settings/Appendix tables on wide screens
      (they currently stack like phone cards)

## Artifacts, Ink & LLM Control (added 2026-12-21)

A cluster: the model gets hands on Octave's surfaces, and Octave gets a
drawing layer. Anything the user can point at, the model should be able
to touch — with the user always holding veto.

- [ ] **LLM web-page artifacts** — assistant emits self-contained HTML/CSS/JS
      artifacts (dashboards, mockups, one-page tools) rendered in an
      Octave artifact pane (sandboxed iframe), versioned per turn,
      openable as notebook pages. Start: artifact fence convention in the
      transcript (` ```artifact `) → store → viewer route.
- [ ] **LLM can change Octave settings** — expose a narrow, allowlisted
      settings tool (MCP or built-in) over the settings the model
      legitimately steers (default model, focus mode on/off, inference
      params). Every write surfaces a settings-change card in the
      transcript with before→after and a one-click undo. Never exposes
      secrets/vault.
- [x] **Focus mode for chat, model-triggerable** — chrome-free read: ToC,
      spine, rail and stickies fold away; transcript + composer only.
      Manual toggle (key + masthead) AND a model tool (`set_focus_mode`)
      for "let's go deep" moments; user can always exit, model cannot
      lock the user in.
  - Verified present 2026-12-24: manual `f` / masthead `focusChip`
    (AppShell), persisted (ShellChrome), `set_focus_mode` tool handled in
    SessionChatView; ~500ms fold, not a jump.
- [x] **LLM can create agents** — model drafts agent definitions
      (name, system prompt, model, skill bindings) via a tool; creation
      goes through the same review/edit flow as the Agents appendix page
      (propose → diff card → user approves). Same seam later powers
      "clone this agent with X changed".
  - Implemented 2026-12-27 (`feature/llm-create-agent`, off `pi-runtime`): owner-gated
    recall-channel tools `create_agent(name, model_tags, prompt?)`, `list_agents`,
    `list_model_tags` in `octave.recall.server` (in-app via MCP + devices via the
    `/api/devices/recall` dispatch + bridge schemas), reusing `AgentDefinitionStore`
    / `ModelTagStore` — same store the Agents page writes, so new agents appear in
    the chat picker from the next session. Owner-only (member gets a refusal,
    verified in tests); tag names validated against Settings; 7 new tests + full
    suite green (933 passed). Direct-create v1: the propose→diff-card approval
    refinement is still open (see TODO "settings change cards").
- [x] **View context-ledger items in Octave** — PDFs and images attached
      to sessions render inline (page thumbnails, image previews) from
      the ledger/session view instead of only being referenced as text;
      click → lightbox/reader.
  - Verified present 2026-12-24: `LedgerStrip` (image/PDF thumbnails) +
    `FileLightbox` (image fit + native PDF `<iframe>`) live on
    chat.rhythmichome.xyz.

### Ledger expansion (added 2026-12-24)

The ledger is file-centric today: `SessionFile` (backend
`db/models/files.py`, `source` ∈ {chat, upload}) + `GET
/sessions/{id}/files` + `LedgerStrip`. These two grow it from "what the
user attached" into "what this page is made of."

- [x] **Tool calls in the ledger** (v1, 2026-12-24) — `GET
      /sessions/{id}/ledger` merges `SessionFile` + `tool_call` events
      (`session_store.list_ledger_events`); `LedgerStrip` shows both.
      - [x] View modes: **Sections (Files / Activity) — default** ↔
            **Timeline**, toggle in the strip, persisted (`octave.ledgerMode`).
      - [x] **Provenance jump (v1):** every row has a jump control →
            `requestJump(seq)` scrolls + highlights the transcript entry it
            came from (tool call → its own `seq`; file → the message that
            introduced it).
      - [ ] **Full backlinks (v2):** "which responses later referenced this
            file" — scan assistant content for file refs → multiple seqs per
            row. (Follow-up.)
      - [ ] Tool-call **status** (ok/error) badge — needs pairing tool_call ↔
            tool_result `is_error`.
- [x] **Show created & touched files in the ledger** (v1, 2026-12-24) —
      files the agent wrote/edited surface as `touched` rows (derived from
      write/edit/patch/multiedit tool_call arguments — no ingestion or byte
      capture). Listed under Files and Timeline, jump → the edit; de-duped
      by path to latest.
      - [ ] v2: **snapshot/view content** of created/touched files — clicking
            still only jumps. Needs a **sandboxed** fs read (realpath-
            containment inside the session's pi-home, viewable-mime + size
            caps), NOT a raw read-from-args endpoint. Deliberately deferred.
      - [x] v2: **deleted paths** surfaced (🗑 struck-through) + a create→edit
            chain collapses to **one row with a ×N count** (jump = latest).
      - [x] v2: **backlinks** — attachment files record every message seq
            that introduced them; jump badge shows ↳N.
- [ ] **Draw on context-ledger items** — annotation layer over ledger
      viewers: freehand ink, arrows, rectangles; strokes persist as
      first-class ledger annotations (not flattened pixels) and flow
      back into the model's context as an image + the annotation set.
- [ ] **Draw on web-page artifacts (or screenshot + draw)** — same ink
      layer on artifact renders. Two routes; pick after prototyping:
      (a) overlay ink over the live iframe with pointer-events
      coordination, (b) one-click screenshot of the artifact → becomes a
      drawable ledger image. (b) is simpler and survives re-renders.
- [ ] **Create a drawing in Octave, submit via chat** — a blank-canvas
      composer attachment (sketch pad sheet): draw, optionally
      hand/lasso-edit, attach to the next prompt as an image part. The
      full-circle item: drawings the model makes come back drawable, and
      drawings the user makes go out as first-class input.

## Voice I/O (added 2026-12-21)

- [x] **Speech-to-text user input** (2026-12-21) — 🎙 key on the composer;
      browser records 16k mono WAV (Web Audio — Lemonade's whisper backend
      can't demux webm/opus and the container has no ffmpeg), `POST
      /api/speech/transcribe` proxies to the engine, text lands editable.
      Engine probe: Lemonade has the WHOLE whisper family + Moonshine +
      Kokoro/moss TTS registered (`models?show_all=true`) — no sidecar
      needed. Default `Whisper-Small`, `OCTAVE_SPEECH_MODEL` to change.
- [ ] **Text-to-speech output** (core shipped 2026-12-23) — `🔊 read aloud`
      per assistant message (⏹ while speaking, one clip at a time) + auto-read
      toggle (Off / last message) + voice picker, all persisted (localStorage
      for now). `POST /api/speech/synthesize` proxies the engine's
      `/audio/speech` (OpenAI-compat) → mp3 blob; `GET /api/speech/voices`
      feeds the picker. **Verified kokoro-v1 (`mikkoph/kokoro-onnx`) loads in
      its own Lemonade slot beside a resident 262k big model and speaks —
      evicts nothing**; live-confirmed on prod (78 KB 24 kHz mp3). Remaining:
      sentence-chunk streaming (voice starts before the reply finishes);
      "all" auto-read mode; per-user voice pref on the user row (vs browser
      localStorage) so it follows the account across devices.

## Remote providers (Anthropic / OpenAI)

- [ ] **Claude Pro/Max/Ultra via `pi-claude-pro`** (pi.dev registry) — sends
      every request with the Claude Code identity (UA, `x-app`, session +
      billing headers, pinned CC version w/ retry-on-named-version), no
      Claude Code install, no API key, usage footers; keeps API-key traffic
      untouched. Unofficial/ToS-gray + server-contract-fragile → ship as an
      **experimental, off-by-default** provider toggle. Integration sketch +
      alternatives (`pi-claude-oauth`, `@gotgenes/pi-anthropic-auth`,
      `@justjoshn/pi-anthropic-oauth-v2`) in `plans/subscription-providers.md`.
- [ ] ChatGPT/Codex/Copilot subscriptions — pi-native `/login` flows (see the
      plan's support matrix); same Appendix login-paste surface as above.
- [ ] Seamless switching — already real (`pi_set_model`); virtual-model
      router (`router/auto`) remains the phase-3 option for policy routing.

**Ordering (2026-12-21):** the numbered build order for everything above
lives in the README Roadmap — provider first, focus mode second, then the
viewer→ink→sketchpad staircase.

Ordering thought: ledger-viewer → ink-on-ledger → sketch composer is one
progressive staircase (same viewer/ink code); artifacts + the two
model-control tools are independent and can interleave.

---

## Gorim's requests (added 2026-12-22)

Four asks, triaged by how much is *already* an MCP config vs. needs
Octave code. The MCP connector (transports, per-server supervisors, tool
registry + tagging, DB-backed config) is production-solid, so three of
these are mostly "add a server + tags," not "build a subsystem." The one
that isn't (LLM-as-target automations) is called out honestly below.

### A. Browser driving / web control  — *MCP-shaped*
- [ ] Add a **Chrome/Playwright MCP** server as a first-class Appendix
      option. Candidates: `@playwright/mcp` (Microsoft, maintained,
      a11y-tree based) or `chrome-devtools-mcp`. Stdio transport → the
      existing MCP Connector path already runs these today; the work is
      packaging + a curated tool-tag set, not new runtime.
  - [ ] Decide the profile story: shared headless Chromium container
        (`--isolated`, no user logins) vs. per-user persistent profile
        (real cookies/logins — powerful, needs isolation + a consent
        story). Default to isolated headless; document the opt-in.
  - [ ] Tag the browser tools (`browser.*`) so agents get them by policy
        and the UI can group/throttle them (see #8–10 tool tagging).
- [ ] Sandbox note: browser automation + web content is untrusted-input
      → prompt-injection surface. Needs the same "external content is
      data" boundary the recall bridge uses; worth a short ADR before
      enabling per-user by default.

### B. Gmail MCP, multiple accounts at once  — *MCP-shaped, one new bit*
- [ ] Add a Gmail MCP server (`@mcpjs/gmail` / `gmail-mcp-server`
      family). Reads/sends/search across labels.
- [x] **Multiple accounts:** resolved by inspection — `mcp_servers.name` is
      already UNIQUE and the registry keys by server row, so `gmail-work`
      and `gmail-personal` are just two rows. No backend task needed.
- [ ] OAuth token custody: tokens go in the requesting user's pi home
      (0600), mirroring the subscription-credential isolation that already
      exists — never global. Re-use the Appendix credential surface.
- [ ] Scope default: read + search on; **send requires an explicit
      per-account toggle** (an LLM that can mail from your account on a
      loop is a loud mistake waiting to happen).

### C. Automations — n8n / Node-RED as MCP  — *half MCP, half new*
Two directions here; don't conflate them.
- [ ] **C1 — LLM drives the automation tool (MCP, easy):** expose an
      n8n or Node-RED instance to the agent as an MCP server so the LLM
      can *trigger/list/inspect* existing workflows. Node-RED has MCP
      community nodes; n8n exposes webhooks → an HTTP-transport MCP shim
      or a thin `n8n-mcp`. Either lands on the existing connector.
- [ ] **C2 — Automations trigger an LLM session (NOT MCP — new):** MCP is
      LLM→tool (outbound). "A cron/webhook should *wake an agent with a
      prompt*" is inbound and needs a real Octave endpoint:
  - [x] Headless run API: `POST /api/automations/:id/run` (202 +
        background), turn-settled waiters on PiRuntime (also rejected on
        process death — crashes can't strand waiters).
  - [x] Model: `automations` + `automation_runs` (migration
        f038edca7354). A run IS a page: real Session row on the owner's
        shelf, transcript in pi JSONL, reopenable in the ToC — no
        parallel transcript store.
  - [x] Guardrails v1: per-automation `max_wall_seconds` (abort +
        `timeout`), partial unique index = one live run per automation
        (a scheduler can never stack), dead-man: every failure lands on
        the run row (status/error), runner never raises.
  - [ ] Notify-on-complete (sticky/bark into the notebook) — runs land as
        pages today; proactive notification is the next layer.
  - [ ] Sources: the run API is authenticated (owner session) — Node-RED/
        n8n can call it with a device token today; Octave-native cron is
        the follow-up so scheduling works without a separate automation
        server. Trigger values (`schedule`/`webhook`) are recorded from
        day one.

### D. "Just keep going" on coding projects  — *policy, not MCP*
The itch: kick off a coding task, and since Gorim can't judge the code
anyway, let the agent *run to completion on its own recommendations*
instead of stopping for each "want me to do X?" This is an agent-control
policy, and the riskiest item here — it's one bad auto-`rm -rf` from a
bad day. Design for it explicitly rather than removing all the brakes.
- [x] **Calibration first (shipped 2026-12-22):** user redirected: start
      with a per-session *profile* the agent aims at ("ask me like I'm…")
      instead of an auto-accept engine. Landed: 6 areas × 4 levels
      (just-do-it / working / teach-me / expert) + notes, stored on the
      session, injected via `--append-system-prompt` at spawn — the
      just-do-it level already delivers most of the felt need ("stop
      asking me code questions I can't answer") with zero new runtime
      machinery. The engine below remains the follow-up for full
      unattended runs.
  - [ ] **Budget as the primary brake:** max turns / tokens / wall-clock /
        $ per run; hitting any cap pauses and surfaces to the user. This
        is the thing that makes "keep going" safe enough to turn on.
  - [ ] **Danger allow-list:** auto-accept only *non-destructive* actions;
        file deletion, git push/force, network egress, package installs
        that run post-scripts stay gated behind an explicit yes. Reuse the
        permission model the browser tools need.
  - [ ] **Checkpoint cadence:** every N steps, commit to a scratch branch
        / snapshot the workspace so a runaway run is a rewind, not a loss.
  - [ ] **Steer-anytime invariant:** user input mid-run interrupts cleanly
        (the focus-mode steer path already exists); "keep going" must
        never mean "uninterruptible."
  - [ ] Surface run state in the context dock (steps done, budget spent,
        next-action preview) so it stays legible while unattended.

### F. Clock context — date & time in every message (added 2026-12-22, user request)

The model currently has no idea what day it is — answers about "today",
schedules, or recency are guesses. Inject the current date & time into
every message sent to the LLM, gated by a per-agent checkbox.

- [ ] **Agent setting:** `inject_datetime` boolean on the `agents` table
      (migration + API + checkbox in the agent editor, Appendix →
      Agents). Default OFF — existing agents keep current behavior.
- [ ] **Injection point:** `PiRuntime.prompt` (covers normal sends AND
      mid-run steers; headless automation runs too). Prepend a compact
      ISO prefix to the user text as Octave forwards it to pi, e.g.
      `[ctx: 2026-12-22 Mon 15:04 UTC] <user text>` — the durable
      transcript keeps the user's raw text (store clean, wire stamped);
      if pi echoes the stamped text back on reload, strip the prefix
      on read or record before stamping.
- [ ] **Timezone:** user preference (Appendix profile), fall back to
      server-local; label the zone explicitly — an unmarked local time
      is a fresh ambiguity, not an answer.
- [ ] **Edge:** compaction/summary turns and the collab system-prompt
      section don't need stamps; only user-role prompts get them.
- [ ] Test: two agents (on/off) → assert argv/prompt stream shows the
      stamp only for the opted-in agent, and transcript content stays
      clean.

### G. Delete pages (added 2026-12-22, user request)

A page (session) should be disposable from the notebook, not only via
the API. Backend + hook are already real: `DELETE /api/sessions/{id}`
(204, owner-only hard delete, refuses live-pi sessions — issue #160)
and `deleteSession()` in `lib/api/useConversations`. What's missing is
the *surface* and the danger handling:

- [x] **ToC + notebook row affordance (shipped 2027-01-06):** the row's ⋯
      menu gains "🗑 delete" (ToC) and a hover 🗑 (notebook rows,
      role=button spans); notebook ToC too.
- [ ] Confirmation UX: this is a HARD delete (transcript, margin
      notes, ledger references) — a typed-name confirm is too heavy
      for routine tidying, so: inline "Delete? yes / no" swap on the
      row (not a modal), with an undo snackbar (~8s) that re-creates?
      decide: a true undo needs soft-delete (status='deleted' +
      purge job) — RECOMMEND soft-delete first, hard purge on a
      sweep, so undo is honest instead of fake.
- [ ] Cascade decisions: pins → drop from ribbon; stickies referencing
      the page → orphan text kept?; margin notes → delete with page
      (they're session-scoped — FK cascade probably already does it,
      verify); cross-page messages already delivered stay in the
      target's transcript (data is data).
- [ ] Live session guard: deleting the page you're *in* → land on the
      parent notebook ToC (or contents); deleting a running session →
      the route's 409 needs a friendly "stop it first" affordance
      (offer abort-then-delete).
- [ ] Bulk tidy (later): multi-select in notebook view for "delete
      these 12 old pages".
- [ ] Tests: owner-only stays; soft-delete hides from list/endpoints;
      undo restores within window; cascade + live-guard cases.

**Suggested ordering:** A and B ship almost immediately on the current MCP
stack (small tagging/instance work + a sandbox decision). C1 rides along.
Then C2 (inbound run API) — it's the unlock that makes D and scheduled
automations real. Do D last, and only with the budget + allow-list brakes
built in from the first commit.

### E. Cross-page conversations — @pagename (added 2026-12-22, user request)

Chat pages should be able to talk to each other: type `@News chat` in a
message and this session tells that page's session something — the book
as a workspace of colleagues, not isolated threads.

- [ ] Comms substrate first: an internal `page_message` concept — a
      delivery to another session's hub that injects a turn-shaped event
      AND persists to the target's transcript (pi JSONL as an
      `external` user-role message, or an injected context block —
      decide; must survive reload in the transcript, not live-only).
- [ ] Agent-facing tool (`octave-pages`): `list`, `read`, `say <page>
      <text>` so the LLM — not just the user — can carry messages;
      the user's `@page` mentions address the tool for them.
- [ ] `@` autocomplete in ChatInput (page titles, owner-resolvable
      pages only) mirroring the existing slash-command affordance.
- [ ] Scoping & safety: same-owner pages by default (participant
      pages later, opt-in); a cross-page message arriving is
      *untrusted content from another context* — same prompt-injection
      posture as recall (source label + "data, not instructions").
- [ ] UI: incoming page messages render distinctly (source chip
      linking back to the originating page, like margin pins);
      a per-session inbox counter in the This-page card (pairs with
      the run-state display).
- [ ] Guardrails: per-hop rate limit + depth cap (no A→B→A→B loops);
      sessions must be *reachable* — a sleeping target gets woken
      headlessly (reuses the C2 runner's spawn-and-settle machinery).

### H. Photo metadata for agents (added 2026-12-22, user request)

Give attached photos a voice: EXIF (taken-at time, GPS, camera, orientation)
extracted server-side so the agent can compare against real time (F) and
place — "this photo is from 3 days ago, taken in Berlin, you're in Munich now".

- [ ] Extract on attach: EXIF parse during `_mirror_chat_images` (needs
      pillow-heif for iPhone HEIC — plain PIL won't crack it); store as
      JSON metadata beside the ledger image row (files table has a meta
      column? verify; else add).
- [ ] Wire to the agent: when a message with images is delivered, append a
      compact `[photo: taken 2026-12-21 18:03 CEST, 52.52°N 13.40°E, iPhone 17]`
      line per image (vision-bridge-adjacent — text-only AND vision models
      get the metadata line; vision models additionally get the pixels).
      EXIF time is naive — resolve zone via GPS or EXIF OffsetTime; label it.
- [ ] Optional reverse geocode (GPS → city name): Nominatim polite pool
      (1 req/s, cache aggressively) — nice-to-have, degrade to raw coords.
- [ ] User location for the "real time and location" comparison: browser
      Geolocation API behind an explicit permission prompt (mirrors the mic
      pattern), stashed per-session; agents get user location only when the
      session grants it.
- [ ] Privacy gate: GPS coordinates are sensitive — opt-out per session
      (strip GPS by default? decide: OFF with a per-page "include location"
      toggle is the safe default for a home product with shared notebooks).

### I. Agents may edit agent details — on user command only (added 2026-12-22, user request)

Sibling of "LLM can create agents" in the Artifacts/Ink/LLM-Control cluster,
for EDITING existing agents: system prompt, model tags/binding, assignments,
token budget, inject_datetime. Same review-card posture, stricter reason:
a prompt edit changes how an agent behaves forever, and a model_tags edit
changes what it costs.

- [ ] Tool surface (`octave-agents`, MCP or built-in): `get(agent)`,
      `patch(agent, field, value)` — reads free, writes PROPOSED only.
- [ ] Propose → diff card → user approves (reuse the settings-tool seam,
      roadmap item 9/10): before→after rendered, one-click apply/reject,
      undo after apply. **No silent writes** — a patch without an approved
      card must fail loud in the tool result.
- [ ] "On command of user" enforcement is the card itself: the approval IS
      the command record. Phrasing heuristics ("the user asked me to") are
      untrusted; the transcript of the asking is not evidence — only the
      card click is.
- [ ] Guardrails: only agents the requester's owner can manage (never
      cross-owner); self-edit lockout warning (an agent editing its own
      system prompt shows the diff in its OWN context next turn — note it);
      model_tags patch must hit the tag-def registry (existing 422 path).

## Gorim's requests (added 2026-12-23)

- [ ] **Full voice mode** — talk *at* Octave, it talks back. The full loop:
      mic in → STT → **page router** (find the fitting page or create one)
      → **contract pass** (LLM refines the utterance into a prompt against
      that page's context, asking one clarifying question out loud when
      confidence is low — max ~2 rounds, then commit) → send into the
      session → await settled → **speak the reply**. Mood tagging lives on
      the HUMAN INPUT, not the LLM output: the STT pass also reads the
      caller's emotional tone (from the audio, or the transcript's phrasing
      as a fallback) and tags their message `[mood: calm|happy|frustrated|
      urgent|sad|excited]`. That tag is injected as CONTEXT on the user row
      so the agent can meet the moment (a frustrated user gets a tighter,
      no-preamble answer), and it can steer the read-aloud prosody (mood →
      rate/pitch presets). The tag is metadata: never shown as raw text in
      the transcript.
  - STT: reuse the composer's 16k WAV → `/api/speech/transcribe` seam;
    needs a *continuous* capture mode (VAD or hold-to-talk v1) instead of
    click-per-utterance.
  - TTS: **unblocked 2026-12-23** — the read-aloud rung shipped and kokoro-v1
    is verified to coexist with a resident big model (no eviction). The
    synthesis endpoint + player are reusable as the voice-out half here.
  - Router v1: title/summary embedding match (recall infra exists) + LLM
    pick-or-create fallback; every routed answer names its page ("sent to
    'P45 paperwork'") so misroutes are audible and fixable.
  - UI: floating mic orb, states listening/thinking/speaking, barge-in
    (speech during TTS pauses playback). v1 is push-to-talk, not wake-word.
- [ ] **Dark mode, with a toggle** — theming exists as CSS custom props
      (`--color-panel`, `--color-border`, …) but the palettes are hard
      light values scattered in module files (`#f6efe1`, `#24201c`,
      rgba literals in the ink/lightbox/mic styles are the holdouts).
      Plan: define a `[data-theme=dark]` token block, sweep module CSS to
      tokens, toggle in Settings + persisted user pref (user row, like
      voice prefs), respect `prefers-color-scheme` on first load. Watch:
      ledger thumbnails and PDF frames sit on dark already — tokenizing
      must not flip those twice.
  - [x] **Foundation (2026-12-24)**: `[data-theme=dark]` palette override in
        `index.css` (light stays default — zero risk until toggled); theme
        controller `src/lib/theme.ts` (light/dark/auto, `localStorage`
        'octave.theme', `prefers-color-scheme` in auto + OS-change listener);
        no-FOUC pre-paint script in `index.html`; `main.tsx` boots `initTheme`;
        `SettingsView` shows an **Appearance** card (`ThemeCard.tsx`) with the
        Light/Dark/Auto `Select`. `tsc -b` clean; live on the running vite dev
        server via HMR.
  - [x] **Inline-style sweep (2026-12-24)**: changed `src/theme.ts` `colors`
        values from literal hex to `var(--color-*)`, so all ~29 inline
        consumers (HealthStatus, SetupView, PlaceholderView, LoginView) follow
        the theme and re-resolve live on toggle. `ribbonRed/Blue/Green` kept
        as hex (no tokens yet). `tsc -b` clean.
  - [x] **Discoverability (2026-12-24)**: `/settings` had no nav entry at all
        (reachable only via Appendix). Added a **Settings** link + a compact
        sun/moon **ThemeToggle** (Auto→Light→Dark, `ThemeToggle.tsx`) to the
        always-mounted SpineNav rail, so the theme is changeable from any page.
        Toggle icons use `currentColor` (theme-agnostic). Settings card stays
        as the explicit Light/Dark/Auto control.
  - [ ] Persist the mode on the **user row** (like voice prefs) rather than
        only `localStorage`, so it follows the user across devices.
  - [ ] Verify ledger thumbnails + PDF frames (already-dark surfaces) don't
        double-flip under `[data-theme=dark]`; add `--color-ribbon-*` tokens
        and tokenize `RibbonRail` module CSS.

## Mobile UX (open)
- [ ] **Page delete rework (general)** — current inline "delete …? / keep"
      row is cramped + unintuitive, esp. mobile. Needs a redesign *across*
      surfaces (ToC + chat), not a spot-fix. (User: rework in general.)
- [ ] **Mobile "this chat" settings modal** — consolidate the crowded chat
      header (persona / style / pin, and arguably focus-mode) behind one
      gear/⋯ on small screens, so persona never overflows and the focus
      affordance has a home that doesn't fight the composer. (User floated
      this; proper fix beyond the current wrap/raise stopgaps.)
- [ ] Follow-up on stopgaps just shipped: verify on a phone that (a) header
      persona wraps cleanly, (b) focus chip clears Send even while the
      composer grows (may still need the modal above).
