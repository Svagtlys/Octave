# Architectural Decision Records

## Format

Each decision follows this structure:

```markdown
### [Date] — Decision Title

**Context:** What situation led to this decision?
**Options Considered:** What alternatives were evaluated?
**Decision:** What was chosen?
**Rationale:** Why was this chosen?
**Consequences:** What are the downstream effects?
```

---

## Decisions

### 2026-06-27 — MCP as Universal Integration Abstraction

**Context:** Octave needs to support multiple integrations (filesystem, vector DB, automation engine) without hard-coding any specific implementation.

**Options Considered:**
1. Custom plugin system with Octave-specific SDK
2. MCP (Model Context Protocol) as the universal interface
3. Hybrid approach with native support for core components

**Decision:** Use MCP exclusively as the integration abstraction.

**Rationale:**
- MCP is becoming the standard for AI tool integration
- No vendor lock-in to any specific tool or service
- Pluggable and swappable via configuration alone
- Reduces Octave's codebase to pure orchestration logic

**Consequences:**
- All components must have MCP server implementations
- Depends on MCP ecosystem maturity
- Cannot optimize internal paths that cross MCP boundaries

### 2026-06-27 — Local-First Data Architecture

**Context:** User privacy and data ownership are core requirements.

**Options Considered:**
1. Cloud-hosted with local caching
2. Fully local with optional cloud sync
3. Strictly local-first

**Decision:** Strictly local-first. All data stays on-prem.

**Rationale:**
- User owns their knowledge base completely
- No external API calls required for core functionality
- Works offline
- Minimizes attack surface

**Consequences:**
- No built-in multi-user sync
- Backup responsibility falls on the user
- Must run local infrastructure (LLM, vector DB, etc.)

**Amendment (2026-10-05):** Multi-user *login* is compatible with this ADR — accounts live in the instance's own database and all data remains on-prem; no external identity provider is required (issue #122, spec `2026-10-04-multi-user-auth-design.md`). Multi-user *sync* across instances remains out of scope.

### 2026-06-27 — Context Vault Separation from Knowledge Base

**Context:** The KB contains all user knowledge, but not all of it should be injected into LLM context.

**Options Considered:**
1. Flat KB with everything in context
2. Separate context directory outside KB
3. Tagged content within KB, indexed into Context Vault

**Decision:** Tagged content within KB, indexed into Context Vault.

**Rationale:**
- User manages one KB directory
- Clear distinction between injectable content (preferences, skills, prompts) and searchable content (general knowledge)
- Context Vault is a derived index, not a separate data store

**Consequences:**
- Requires tagging convention (directory names, database metadata, or frontmatter)
- Rebuild process needed when KB changes
- Context Vault is read-only (edits go to KB source)

**Amendment (2026-09-20):** Superseded on one point — the shipped schema treats `vault_items.content` as canonical for injectable context; the vault is not a purely derived, read-only index. Externally-owned (KB/MCP-populated) items, if they arrive with the Context Manager's vault-builder work item, will carry their own provenance semantics. See the 2026-09-20 Context Vault Data Model ADR below.

### 2026-09-13 — Adapter-Style Database Engine Seam

**Context:** The architecture names both SQLite+vec0 and PostgreSQL+pgvector. We need one supported engine now without locking the schema to it, and the inference package already has a proven adapter pattern.

**Options Considered:**
1. SQLite only, hard-coded — simplest, abandons the stated dual-engine plan
2. Both engines now, with a dialect abstraction and dual CI — doubles migration and test surface before either is proven
3. Adapter seam (ABC + registry) mirroring `octave.inference`, one adapter registered — matches an established project pattern

**Decision:** Option 3. `DbAdapter` owns engine/session lifecycle, vector-store DDL, and similarity search; ORM models and the Alembic chain stay adapter-neutral; `sqlite_vec` is quarantined to `sqlite_adapter.py`/`_bootstrap.py`.

**Rationale:** The inference adapter is "thick per-verb, narrow in surface" — four complete operations, nothing else. Replicating that keeps the two pluggable subsystems recognisably identical. Per-table CRUD is NOT wrapped in repositories: SQLAlchemy already abstracts it, and wrapping it would re-abstract an abstraction.

**Consequences:** A pgvector adapter is additive (register a class, no schema change). Vector-index DDL cannot live in Alembic (it is engine-specific), so the index is adapter-managed and un-migrated — schema equivalence is enforced by a migration-vs-model test instead.

### 2026-09-13 — Sessions/Events/Participants Transcript Vocabulary

**Context:** The issue named `conversations` and `messages`. But not every LLM run is a conversation (automations, agent runs), not every transcript entry is a message (tool calls, results, context injection), and both users and agents must be able to author entries — including future A2A between agents.

**Options Considered:**
1. `conversations` + `messages` as specified — cheapest, forces a rename migration the first time an automation stores a transcript
2. `sessions` + `messages` — fixes the container; `messages` is defensible via LLM-API content-block semantics but invents a non-API kind for context injection
3. `sessions` + `events` + a `participants` identity supertype over `users`/`agents`

**Decision:** Option 3. `events.kind` is TEXT with app-level enum validation. `sessions.created_by_user_id` is the single owner; participation is N via `session_participants`.

**Rationale:** A `CHECK` on `kind` would force a table rebuild per new kind on SQLite. Ownership and participation are different axes — conflating them breaks the moment a session has two humans.

**Consequences:** Multi-party/A2A/autonomous sessions are *reachable* without re-modeling, but no orchestration behavior ships: no `mode`, `driver_participant_id`, or `turn_policy` column (deferred, with rationale, to the multi-agent work item). Multi-human sessions raise an unresolved vault-visibility question, tracked as a follow-up issue.

### 2026-09-20 — Context Vault Data Model: Thin Envelope, Five Kinds, Two-Tier Run Archival

**Context:** Issue #31 asks for vault item schemas (skills, prompts, preferences, agent state) plus relationships and foreign keys. The `vault_items` table already shipped (PR #84) with `content` as source of truth and a `metadata` JSON column; the 2026-09-13 design deferred link tables to consumer work items. The `agent_state` name was rejected in review: the kind is an archived, searchable record of a completed agent run, not live state.

**Options Considered:**
1. Structured JSON in `content` for machine kinds — breaks the invariant that `content` is what gets embedded and injected
2. Markdown + frontmatter in `content` — echoes this ADR's 2026-06-27 KB-files convention but conflicts with the shipped `metadata` column and pollutes embeddings unless stripped
3. Thin envelope — `content` is 100% injectable prose; all structure lives in `metadata` as documented conventions

**Decision:** Option 3. `VaultKind` (in `octave.db.types`) ships as the app-level validator for `vault_items.kind`: `skill | prompt | preference | run_summary | run_record` — `agent_state` renamed before any enum existed in code. Relationships are named references in `metadata` (`tags`, `links`, skill `params`, run provenance `session_id`/`agent_id`/`seq_range`); link tables (`skill_links`, `vault_tags`, `model_tags`, `injection_rules`) stay deferred to their consumer work items with trigger conditions recorded. Run archival is two-tier: one `run_summary` item per run (headline prose; Tier-1 "which run?" search) plus N `run_record` items (verbatim transcript chunks; Tier-2 search scoped by `metadata.session_id`).

**Rationale:** `content` is simultaneously the embedded text, the injected prompt text, and the re-embedding source of truth — non-prose structure inside it degrades embeddings and injection alike. Summaries alone lose crucial steps; one vector over a whole run retrieves badly. Tiering keeps the Tier-1 corpus small and precise while Tier 2 surfaces verbatim text. `kind` is an indexed column (`ix_vault_items_user_kind`), so tier filtering is cheap; `metadata` is a JSON blob — hence a fifth kind rather than a `meta.role` flag.

**Consequences:** The vault is canonical for injectable context (amends the 2026-06-27 decision above). Per-kind Pydantic validation models, chunking policy, archival triggers/dedup, and scoped vector search in `DbAdapter.search_similar` are explicitly deferred to the Context Manager storage/lifecycle work items — this decision records the requirements they must serve. Extra `metadata` keys are allowed, so future consumers extend conventions without coordination; the storage layer validates with `extra="allow"`.

**Amendment (2026-09-29):** Kinds renamed before any row was written —
`run_summary` → `session_summary`, `run_record` → `transcript_chunk`; the
summary is session-scoped (whole session, all agents), the record is the
`events` table itself. See the 2026-09-29 ADR.

### 2026-09-21 — Vector Mirror Behind the Adapter Seam; Aux-Column Filters; Caller-Supplied Embeddings

**Context:** Issue #32 ships the vault storage layer. vec0 is a virtual table that owns its data — unlike pgvector there is no index-on-a-column, so ANN search requires a second store (`vec_vault_items_<N>`) written through the `sqlite_vec` serializer, which is quarantined to `sqlite_adapter.py`. The 2026-09-20 data model requires Tier-2 search scoped by kind/session_id; vec0 applies filters pre-`k` only via auxiliary columns, and vec0 cannot `ALTER ADD COLUMN` — a one-way door that must be opened while the table is still disposable.

**Options Considered:** 1) consumers pair ORM writes with raw vec SQL (distributes the dual-write invariant across callers; breaks the quarantine); 2) repository emits vec SQL directly (breaks the quarantine); 3) `store_vector`/`remove_vector` on `DbAdapter` with no-op defaults, pairing owned by one `VaultStore`, aux columns added to the DDL now, embeddings caller-supplied.

**Decision:** Option 3. `VaultStore` (in `octave.db.vault_store`) owns the transaction pairing, the staleness rule (new content without a new vector NULLs the cache and drops the vec row), and `VaultKind`/`meta` validation; it never commits. `search_similar` gains keyword-only `kind`/`user_id`/`session_id` filters applied pre-`k` via aux columns (`session_id` denormalized from `meta.session_id`). Embeddings are caller-supplied — `octave.db` never imports `octave.inference`; the Context Manager service layer composes `embed → upsert` and owns the model-selection policy.

**Rationale:** The mirror is a SQLite-ism (pgvector's column *is* the index host), so the adapter methods default to no-ops and the conformance suite pins only the observable contract: store→findable, remove→gone, filters visible. The DDL change is free now and a full re-embed later; doing it later would strand filtered search in #11 behind a data migration.

**Consequences:** Writes must go through `VaultStore`, never raw ORM mutations of `vault_items` (bypasses desync the index). `upsert` is full replacement, not patch — read-modify-write to preserve an embedding. Dim-change repair = `upsert` with fresh vectors; no auto-re-embed ships (detection columns + idempotent upsert are the primitives). Reopened if tag-filtered search arrives: tags live in `meta` JSON with no `vault_tags` table, so that item repeats this one-way-door analysis.

### 2026-09-29 — Session-Scoped Summaries; Vault Kind Renames

**Context:** Issue #28 (Agent Manager #4, result collection). The transcript
(`events`, shipped via #27) already persists every reply; `run_summary` /
`run_record` (2026-09-20) were named before any writer existed. Brainstorming
settled the product shape: the user-side deliverable is one LLM-written
summary per session (what was done + end result) serving both the result
viewer and CM #5's Tier-1 archival. The "run" prefix collided with
whole-session intuition; with zero rows written, renaming is an enum change,
not a migration.

**Options Considered:** 1) per-turn summaries (N LLM calls per exchange,
fragmented narrative); 2) deterministic compilation (rejected by product
owner); 3) session-scoped LLM summary, cached as a vault item, refreshed
when `covered_seq < seq_max`.

**Decision:** Option 3. `SessionSummarizer` (`octave.agent.summaries`)
generates out-of-band — never inside `MessageRouter.deliver()`. The
`covered_seq < seq_max` freshness rule drives regeneration; cached reads
go through `peek`. Summary generation writes a `VaultKind.SESSION_SUMMARY`
item under the deterministic id `session_summary:<session_id>` via
`VaultStore` (never commits; LLM call precedes any DB write). The
model-facing material renders through a `TranscriptDigest` protocol
(`HeadTailDigest` default). Renamed `RUN_SUMMARY → SESSION_SUMMARY`,
`RUN_RECORD → TRANSCRIPT_CHUNK`.

**Rationale:** events = canonical recording (replay, turn input); vault =
derived search index (embeddable prose). Chunking stays CM #5's policy call —
never one vault row per event. The rename door closes the moment #28 writes
items, per the 2026-09-21 one-way-door precedent.

**Consequences:** The vault gains its first writer from the agent plane.
`TurnRecord` remains CM #5's verbatim-chunking seam, unchanged. Summary
staleness is computed on read; no invalidation machinery. Follow-up issues:
search-augmented digest, map-reduce digest, result-viewer UI wiring.

### 2026-09-30 — Pull-Only Context Archival via Reconstructed Turn Brackets

**Context:** Issue #35 (CM #5): capture completed agent runs, embed into
the vector DB for future linked runs to query. #28 shipped session
summaries with NULL embeddings (embed deferred here); the 2026-09-20 ADR
defined `transcript_chunk` but no writer existed. `TurnRecord` is
ephemeral — returned in `RouteOutcome.turns`, never persisted.

**Options Considered:** 1) push — callers pass `RouteOutcome.turns` to
the archiver (exact claim points, but every consumer must hold and
forward them); 2) pull — `archive(session_id)` reconstructs brackets from
the transcript (bracket = `(max(prev_agent_reply_seq,
last_non_agent_event_seq), reply_seq]`; failed turns close nothing, so
orphan events produce no bracket — same outcome as push); 3) persist
`TurnRecord`s in a new table (schema change to store what the transcript
already encodes).

**Decision:** Option 2, and both tiers ship. New package
`octave/context/` (CM's first service module): pure `brackets.py` +
`chunks.py`, one `ContextArchiver.archive(session_id)` orchestrator.
Chunk-per-bracket, verbatim (distinct from digest rendering),
deterministic id `transcript_chunk:<session_id>:<seq_start>-<seq_end>`
(+`:part` for the `max_chars` safety split at whitespace). Embedding via
a dedicated `ModelBinding` + `adapter_for` seam; re-embed iff
`embedding IS NULL` or `embedding_model != resolved model`. The archiver
embeds only — never generates prose; summary-absent skips Tier-1.
`octave.context` never imports `octave.agent`: binding resolution is
duplicated (~15 lines) rather than imported; CM-local
`SessionNotFound`/`ModelBindingNotResolved` mirror agent error names with
independent types. `max_chars` derives from the embedding model's INPUT
context window (chars ≈ tokens × 3–4, conservative default 6000) — not
`embedding_dim`; boundaries freeze at first archival.

**Rationale:** Reconstruction provably equals router claim points on
committed transcripts (equivalence test pinned against the shipped
router). Deterministic ids + immutable events make idempotence fall out
— no watermark table, no invalidation machinery. One entry point serves
post-deliver(), backfill, and future scheduling (AM #6) identically.

**Consequences:** The vault's Tier-2 corpus gains its first writer; the
"future linked runs can query it" promise is discharged through the
shipped filtered `VaultStore.search` (proven end-to-end), not a new
query surface (CM #11). `max_chars` changes never re-split archived
brackets. CM #10 (conversation indexing) overlap recorded as an open
question. Resolver duplication is debt: extract on a third consumer.

### 2026-10-01 — Context Injection: Dual-Tag Selection + Session-Start Durability

**Context:** CM #4 (issue #34): select standing vault context (prompt /
preferences / skills) per agent and inject it durably, without a migration
and without model calls. Selection needed a rule that composes with both
the shipped tag registry and the per-agent `assignments` JSON column.

**Options Considered:**
1. Vector relevance scoring at selection time (CM #6/#11 territory).
2. Pure explicit assignment (every item named per agent).
3. Dual tagging (reserved `global` tag + agent tag intersection) additively
   unioned with explicit by-name assignments.

**Decision:** Option 3, injected once per (session, agent) as a
`context_injection` transcript event (session-start cadence). `EventKind`
grows one member; `AgentAssignments` gains `tags` / `preference_names` +
computed `effective_tags`; two pydantic payload models register in
`EventStore._PAYLOAD_MODELS` (append-only validation). Selection is a
direct SELECT over the vault (owner-scoped, kind-partitioned: prompts are
assignment-only, preferences/skills dual-tagged); corruption (malformed
`meta.tags`, bad `assignments` JSON) degrades to untagged/empty with a
warning. `ensure_injected` is idempotent per (session, agent participant).
`octave.context` never imports `octave.agent` or `octave.inference`.

**Rationale:** Tags carry zero-migration metadata in JSON columns; the
reserved `global` tag and `effective_tags` give owners one lever per item
and per agent without a join table. Durability through the shipped
EventStore reuses seq ordering, payload validation, and rollback
semantics for free — the injection snapshot survives crash-mid-turn, and
the router skips the new kind so chat history and the decider are
untouched. Session-start snapshot semantics keep selection deterministic
mid-session; `every_turn` is the reserved post-1.0.0 fix.

**Consequences:** Mid-session vault edits take effect next session. The
router/archiver regressions are pinned (injection events are anchors,
never chat history). `vault_tags` promotion trigger unchanged.
`preference_tags` removal remains a one-line delete once no writer sets
it. Corrupt-JSON tolerance is deliberate (registry precedent) — loud
selection would let one bad row poison every session. Membership in the
target session is required to inject (join through `session_participants`
turns the composite-FK IntegrityError into `ParticipantNotFound`).
`ensure_injected` is check-then-write (not concurrency-safe); fine under
single-writer SQLite — a partial unique index or conditional insert is the
fix if the composition root ever goes multi-process.

### 2026-10-03 — UI Styling: Inline Styles with a Pseudo-Class CSS Exception

**Context:** The app-shell spec (#6) success criterion says "no CSS files
added" — component styling is inline `style` objects from `src/theme.ts`
constants. But accessibility features (`:focus-visible` outline, skip-link
show-on-focus) cannot be expressed via inline styles, which support no
pseudo-classes.

**Options Considered:**
1. Strict no-CSS-file rule — drop the pseudo-class a11y features.
2. Keep the small `src/index.css` additions scoped to pseudo-class rules only.
3. Adopt a CSS-in-JS library for full styling flexibility.

**Decision:** Option 2 — components keep inline styles; `src/index.css` may
contain only rules that inline styles cannot express (pseudo-classes,
`@keyframes`, global resets).

**Rationale:** Accessibility (WCAG 2.4.1 bypass, focus visibility) is
non-negotiable and technically impossible inline; a CSS-in-JS dependency is
overkill while the styling surface is this small.

**Consequences:** The "no CSS files" criterion is read as "no CSS files for
layout/component styling". Future UI work puts pseudo-class/global rules in
`index.css` and everything else inline. If the stylesheet outgrows a dozen
rules, revisit CSS-in-JS or CSS modules.

### 2026-11-20 — Session Lifecycle API: membership-scoped listing, transcript-derived activity

**Context:** Issue #121 ships the first user-facing session surface (POST create + GET list). Two axes needed decisions: the listing visibility axis (ownership vs membership) and the activity/preview source (transcript-derived vs denormalized column).

**Options Considered:** 1) ownership-scoped listing (`created_by_user_id`) + denormalized `last_activity` column; 2) membership-scoped listing (`session_participants`, `left_at IS NULL`) + transcript-derived activity/preview via correlated scalar subqueries; 3) LEFT JOIN/GROUP BY listing with a batch preview query.

**Decision:** Option 2. `SessionStore` (never-commits, plane-owned store contract) lists via the membership join; `last_activity = COALESCE(MAX(events.created_at), sessions.created_at)`; preview = content of the latest `user_message`/`assistant_message` event (140-char truncation at the route boundary). A missing owner Participant fails loud: `OwnerParticipantMissingError(DbError)` → new middleware `DbError` → 500 handler; never self-healed.

**Rationale:** Membership is the future-proof visibility axis — sharing a session later adds membership rows with zero query change. The transcript is the activity source of truth; a denormalized clock would drift and duplicate the events table's authority. Correlated subqueries avoid `GROUP BY` (no column enumeration) and ride the unique `(session_id, seq)` index; cost is per-row subquery execution, irrelevant at local-first single-instance scale. Self-healing the Participant invariant would paper over a backfill bug.

**Consequences:** The chat UI (UI Chat Interface #4) and Integration #1 get a stable session-list contract pinned by store tests. `DbError` → 500 is the second plane-level middleware mapping; future db-plane invariant errors ride the same handler. Listing sessions created by others but joined becomes possible the moment a sharing work item writes membership rows. `total` in the envelope assumes membership counts are small (personal scale); cursor pagination is reserved for if that ever breaks.

### 2026-11-20 — Context Token Budget: Fail-Loud Enforcement

**Context:** CM #6 (issue #36): standing-context injection (#34) had no size
limit; an aggressive tagger can starve the chat window. The issue proposed
truncation by precedence; brainstorming rejected it — silently (or even
loudly) discarding user-named context is a quality cliff discovered only as
worse agent behavior.

**Options Considered:** 1) truncate by precedence, fail only at the floor;
2) drop + transcript event; 3) fail loud, no truncation, precedence survives
only as the error's drop-hint.

**Decision:** Option 3. Effective budget = `min(floor(model_context_window ×
0.25), assignments.token_budget)`; the per-agent value only ever tightens.
Window from `ModelInfo.context_window` (new optional field; OpenAI adapter
extracts dialect extension keys via `model_extra`), falling back to a
constructor default (8192) on any miss — the guard never silently off.
Counting: char estimate `ceil(chars/4)` (archiver precedent) — deterministic,
zero deps, over-estimation visible because over-budget raises. Enforcement
inside `ensure_injected` after the idempotence short-circuit: `select()`
stays pure; over-budget raises `ContextBudgetExceededError` (budget,
estimate, precedence-ordered drop-hint) with nothing written. Extracted the
duplicated binding resolvers to `octave/db/binding.py` (the 2026-09-30
ADR's third-consumer trigger).

**Rationale:** Explicit selections are user intent — the engine must not
discard them; a failed session start with an actionable trim list beats a
silently mangled context. Char-estimate fits a guardrail, not a billing
system. Window via the agent's own binding because that is the model the
injection competes with.

**Consequences:** `ensure_injected` may now raise on first injection —
Integration #1 maps it to a user-facing error. Idempotence means a session
that injected once never re-checks (mid-session vault edits can't break a
running session). `octave.context` now resolves inference adapters for
window lookup only (never completions). Fraction/default are constructor
args — retuning is composition-root wiring. A `token_budget` UI surface
waits on the agent editor.

### 2026-12-17 — Agent runtime delegation to pi (ADR 0004)

**Context:** Octave grew a complete in-house harness (inference adapters #8,
MCP client/lifecycle/registry, tool loop #79, router #27). A product clarity
check: the harness was never the point — open-source harnesses are tuned for
repo context, not life context (identity, object memory, personal data plane).
Phase-0 spike (`~/pi-octave-spike/`, 2026-12-17) validated pi RPC mode
end-to-end: 0.7 s spawn→ready, 14 s prompt→settled, structured tool `details`
intact over JSONL, `confirm` round-trips; no kill criteria tripped.

**Options Considered:** 1) continue in-house; 2) adopt a full open-source
assistant; 3) embed pinned `pi --mode rpc` per session, Octave owns the
product shell (auth, standing context config, skills projection, fleet config,
recall MCP, web UI).

**Decision:** 3. Full reversal map in `docs/adr/0004-agent-runtime-delegation-to-pi.md`;
execution plan `plans/2026-12-17-pi-runtime-swap-plan.md` (D1-b thin session
index, D3 multi-agent descoped, single trust domain with per-user isolation on
the books). History fallback: tag `pre-pi` / branch `archive/pre-pi`.

**Rationale:** pi already answers context-scale (deferred tool exposure,
progressive-disclosure skills, compaction) that we'd spend quarters rebuilding;
our differentiation lives entirely above the loop. MIT in AGPL is compatible;
protocol risk mitigated by version pin + golden-fixture conformance harness.

**Consequences:** ~13–15k LOC of harness code deleted across four post-parity
PRs; transcript source-of-truth moves to pi session JSONL; `extension_ui_response`
per-method shaping (`confirm`→`confirmed`) lives in one hub module; multi-agent
sessions leave the product until a subagent-extension design lands.

### 2026-12-17 — Split runtime: pi in-container or on the user's PC (ADR 0005)

**Context:** Deployment requirement: Octave shell on a server (reachable
web UI), pi harness either sandboxed in the Octave container or on the
user's personal PC, where it reaches personal files/tools/data. pi's RPC
mode is stdio-only — no network server — so remote mode needs our own hop.

**Options Considered:** 1) all-PC deployment (no always-on reach);
2) all-server + LAN-MCP bridges (local tools never fit the MCP shape);
3) transport seam with two implementations, subprocess and
WebSocket-to-daemon (chosen).

**Decision:** `PiTransport` protocol in `octave/pi_bridge`:
`SubprocessTransport` (sandbox mode) and `WsTransport` ⇄
`octave/pi_bridge/host.py` (pi-host daemon: localhost-bound, bearer
token, one pi child per connection, `_host_ready/_host_stderr/_host_exit`
control frames, EOF→TERM→KILL child cleanup). Supervisor injects
`transport_factory`; everything above the seam is transport-agnostic.
Recommended link: outbound reverse SSH tunnel from the PC — no public
ports, no NAT holes.

**Rationale:** Matches the product thesis (life-context data plane lives
with the user; web layer lives where it's reachable). Failure semantics
unify for free: PC sleeps / tunnel dies -> on_exit(None) -> sticky
CRASHED with the host named in describe(); no auto-respawn (a waking PC
must not silently resurrect a turn) — the hub respawns on the next user
message, making harness location a visible, resumable fact.

**Consequences:** Supervisor tests run against in-memory fake transports
(deterministic, no processes); subprocess and ws transports carry their
own loopback integration tests. Idle reaping applies to both modes. The
single-trust-domain caveat now spans two machines; the token is reach
protection, not a sandbox. `sessions.runtime_host` lands with P1-5; a
multi-runner registry is deferred to Phase 2; remote pi-home sync
deliberately deferred (fixed daemon config in v1).
