# HANDOFF — operational state snapshot (2026-12-25)

> Read this FIRST on a fresh session, then `ARCHITECTURE.md`, `DEPLOY.md`,
> `DEVELOPMENT.md`, and the roadmap in `TODO.md` / README. This captures
> **live operational state + infra gotchas + pending actions** that aren't
> obvious from the code. It's a point-in-time snapshot — trust the code and
> running system over this if they disagree, and update it as you go.

Working branch: **`pi-runtime`** (everything below is committed + pushed
there). Commit author: `git -c user.name='Octave Dev' -c user.email='dev@octave.local'`.

---

## Deploy recipe (what worked all session)
```
# from the repo root, on the dev box
rsync -aR <changed/paths> thought:/home/octavia/octave/
ssh thought 'cd ~/octave && docker compose up -d --build octave'
# add `pi-host` to that command WHENEVER files under runtime/extensions/ change
```
- **Backend Python + frontend**: `--build octave` rebuilds the image (which
  compiles the Vite SPA into `static` and bakes `runtime/extensions/`).
- **DB migrations run automatically on backend start** (Alembic, in-app
  lifespan — logs "migrations applied"). No manual step.
- **Frontend build check locally**: `cd frontend && npx tsc -b && npm run build`.
- **Backend py check**: `backend/.venv/bin/python -m py_compile <files>`;
  Alembic chain must have a **single head** (`backend/.venv/bin/python` +
  parse `db/migrations/versions/*` for revision/down_revision).

## Infra facts (the stuff not in the repo)
- **Prod runs on `thought`** (ssh as user `octavia`, uid 1000). Stack at
  `~/octave` (compose). Containers: `octave-octave-1` (backend+SPA),
  `octave-pi-host-1` (spawns pi), shared image. Health: `:3080/api/health`.
- **Lemonade** inference = `llama-server` processes on thought behind
  `https://lemonade.internal` (Caddy), api on `:13305`. Self-signed → `curl -sk`.
  - **Config dir**: `/srv/llm-management/rhythm-of-thought/data/lemonade/config/`
    (`config.json`, `recipe_options.json`). Owned by **uid 10001**; `octavia`
    **cannot write** them → needs elevated access (ask the operator; the
    password is deliberately NOT recorded here). Edit with a JSON round-trip
    + backup; changes read at Lemonade **startup**.
  - **RAM reality**: 122.7 GiB unified. The big recipe at
    `--ctx-size 262144` holds ~**70 GB in GTT** (GPU Translation Table —
    `mem_info_gtt_used`, invisible to process RSS) + ~40 GB RSS → `free`
    shows ~113 GB used, **~9.5 GB available**. A second model (the 4B) runs
    as its own `llama-server` (port 8002, ctx 49152) beside the big one.
    **Multiple 27B/35B models won't fit** unless the big recipe's context is
    shrunk — that's the lever, there is no global "capacity" knob beyond
    `max_loaded_models`.
  - **`global_timeout: 1200`** — idle models unload. This is why pinning
    the 4B matters (it was unloading).
- **pi homes**: `/data/pihomes/<user_id>/` — **per-USER, not per-session**;
  agent workspace files live there mixed with config (`auth.json`,
  `sessions/`) → any code that reads a touched path must **contain to the
  home AND deny-list** secrets/sessions/dotfiles (see deferred snapshot task).
- **pi extension pack** = repo `runtime/extensions/` → baked to
  `/app/extensions` (in BOTH containers), symlinked into each home by
  `OCTAVE_PI_EXTENSIONS_DIR`. **pi reads extensions at process start** —
  change one → rebuild `pi-host` (respawns drop active sessions).
- **Qdrant** runs on thought `:6333` (docker, healthy) but **Octave does NOT
  use it** — Octave's vectors are **sqlite-vec** (`db/sqlite_adapter.py`,
  `_bootstrap.py`) in the app DB, for the **memory vault**. Qdrant is used by
  other LMM apps (`TextEmbedding`, `gorim_bridge`, `ws-*`).
- **Lemonade embeddings**: `Qwen3-Embedding-4B-GGUF-F16` = **2560-d**, via
  `/api/v1/embeddings`; client already exists: `octave/recall/lemonade.py:embed`.

## ⚠ Pending actions (need the human / a fresh look)
1. **Restart the lemonade container to activate config edits** — this session
   set `max_loaded_models: 2 → 4` and `builtin.Qwen3-4B-Instruct-2507-GGUF
   pinned: true` in `config.json`/`recipe_options.json` (backups written,
   JSON valid), but they're only read at Lemonade **startup**. Restarting the
   lemonade container **unloads the big model** (briefly drops anything
   mid-inference) — so the operator times it when idle. **Until restarted,
   cap is still 2 and the 4B pin is not active.**
2. **Phone QA of today's mobile fixes** (can't render a phone from here):
   no sideways scroll; rename/delete ✎🗑 visible + tappable without catching
   open; persona picker wraps to its own line; **focus chip clears the Send
   button** — the raise is a stopgap and may clip when the composer grows
   tall (→ then do the "this chat" settings modal).
3. **Verify auto-naming fires** on a real Octave session (couldn't drive an
   authed chat here): first user msg → title (`title_source=auto1`), first
   model reply → re-name (`auto`); a user-set name is never overwritten.
4. **Decide deferred threads** (below) before building more.

## What shipped this session (commits on `pi-runtime`)
- **Ledger** (`2a2d970`, `6dd94d1`): v1 merged files+tool-call activity,
  Sections/Timeline modes, provenance jump; v2 "touched/created files"
  (from write/edit tool args), **×N edit counts, 🗑 deleted markers, ↳N
  backlinks**. **Deferred (do NOT build blind):** snapshot/view touched-file
  content = needs a **sandboxed** fs read (realpath-contain in the pi-home,
  deny auth.json/sessions/dotfiles, mime+size caps), never a raw read-from-
  args endpoint. Also host-aware: a *desktop/remote* pi-host's files aren't
  on the server — open must proxy to the owning device (badge origin).
- **Dark mode** (`79619b7`…`61bc959`): `[data-theme=dark]` tokens, theme
  controller, Settings card + SpineNav toggle. (TODO has remaining sub-items:
  persist on user row, ribbon tokens, verify no double-flip.)
- **4B compaction for Octave's pi** (`976485d`): ported
  `small-model-compaction.ts` into `runtime/extensions/` → spawned pi now
  summarizes old context with the 4B (map-reduce, falls back to default if
  the 4B is missing). Kept in sync with `~/.pi/agent/extensions/` (this rig's
  coding pi). **`563ca03`**: compaction summaries now `temperature: 0.2`
  (was inheriting the 4B's global 0.7 — too loose for faithful summaries).
- **Auto-naming + low-temp** (`563ca03`): new service
  `octave/services/naming.py` (Lemonade 4B, temp 0.2, sanitizer); sessions
  auto-title staged via `sessions.title_source` (`None→auto1→auto`; `user`
  = locked; Alembic **`b7c1d4e2f5a8`**). Hooks in `pi_bridge/runtime.py`
  (`record_user_message`, `settled`) are **fire-and-forget + guarded** — a
  naming failure can never break a turn. Pushes `set_session_name` + a
  `session_renamed` fanout (frontend ignores it today; titles refresh on
  list refetch — live handler is optional polish).
- **Mobile** (`13af168`, `302b687`): `html,body{overflow-x:hidden}` + page-row
  title ellipsis (no more sideways scroll); `@media (hover:none)` makes the
  hover-only ✎🗑 visible + ≥40px tap targets (fixes tap-to-open vs rename);
  chat header `.titleRow` wraps + persona Select drops to its own line;
  focus chip raised above the composer. **Note: the chat CSS had essentially
  zero `@media` before this — mobile responsiveness is a known broad gap.**

## Semantic search / "embed the codebase" — where that landed
- **Octave already embeds conversation history**: `octave/ingest/worker.py`
  ("embed fresh transcript chunks into the vault") + `VaultKind.TRANSCRIPT_CHUNK`
  / `SESSION_SUMMARY`; agents get the `recall_memory` MCP tool (via the
  `octave-recall` stdio MCP) and there's a **REST `/api/devices/recall`**.
  → **Reuse this; don't build a parallel Qdrant index for history.**
- Two distinct needs: (1) *decision/history recall* — Octave already does it;
  (2) *semantic search over the SOURCE CODE* — Octave does NOT do this (it
  greps its own repo). Only (2) is an open gap.
- **Recommended next steps (decided but not built):**
  - A thin **`octave-recall` shim I can call from the host** (hit
    `/api/devices/recall`) so a working pi can semantically pull Octave's own
    history. Near-zero new infra, immediate payoff. → highest value, do first.
  - If code recall is wanted: **extend the existing ingest worker** to index
    repo files (a new `VaultKind.code_chunk`, symbol-aware chunking, git-hash
    incremental, exclude node_modules/.venv/dist) → ONE brain serving both
    Octave agents and host tooling. Do NOT add a second vector store.
- **Working "inside Octave" caveat**: Octave's agents run sandboxed in a
  rendered pi-home (template packs = `pi-local-models` + `pi-claude-pro`, no
  `remote-pi`/subagent/rig skills). Build/deploy/infra work (ssh thought,
  docker, sudo config, Qdrant, git push) needs a **host pi** — so split the
  labor (Octave = durable memory + dogfooding; host pi = hands), don't switch wholesale.

## Mobile UX — open (see also TODO.md "Mobile UX (open)")
- Page **delete rework** (general, cross-surface) — inline confirm is
  cramped on mobile; TODO item **G** has the fuller design (soft-delete +
  undo recommended).
- **"This chat" settings modal** — consolidate persona/style/pin (+focus?)
  behind one control on small screens; the proper fix past the wrap/raise
  stopgaps.
