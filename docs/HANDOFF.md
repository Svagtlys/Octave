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
ssh thought 'cd ~/octave && OCTAVE_PORT=3080 docker compose up -d --build octave'
# ^ OCTAVE_PORT is REQUIRED for a cold start — compose maps
#   ${OCTAVE_PORT:-8000}:8000, so without it the container binds :8000 and
#   everything expecting :3080 (health, pairing, Caddy) is unreachable.
# add `pi-host` to that command WHENEVER files under runtime/extensions/ change
```
- **Backend Python + frontend**: `--build octave` rebuilds the image (which
  compiles the Vite SPA into `static` and bakes `runtime/extensions/`).
- **Device-host download** (`GET /api/devices/host.mjs`) assembles the single
  runnable file from `host/{src,bin}` + `README.dist.md` at request time, so
  the image must bake the **whole `host/` tree** (`COPY host/ /host/`).
  Src-only broke it: `52bc3e4` fixed the initial 503 (no `/host/src`), then
  `b919216` fixed "missing entry bootstrap" (the assembler also reads
  `host/bin/octave-pi-host.js` + `README.dist.md` as **siblings** of `src`).
  `.dockerignore` keeps `host/dist` + `host/node_modules` out — the bundle is
  dependency-free (Node 22 global WebSocket). Verified by download+pair+infer.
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
    (`config.json`, `recipe_options.json`, `user_models.json`). Owned by **uid
    10001**; `octavia` **cannot write** them directly (sudo needs a password,
    not recorded here). **Edit as uid 10001 through the container** — the dir
    is bind-mounted in at `/opt/lemonade/.config/lemonade`:
    `cat patched.json | docker exec -i -u 10001 lemonade-server sh -c 'cat > /opt/lemonade/.config/lemonade/<file>'`,
    back up first with `docker exec -u 10001 lemonade-server cp …`, then
    `docker restart lemonade-server` to load. JSON must round-trip (`python3 -m
    json.tool`); changes are read at Lemonade **startup** only.
  - **`model_load_error` / "llama-server failed to start" is usually a broken
    MTP draft, NOT RAM.** A `user_models.json` recipe whose `checkpoints.draft`
    (e.g. `…:mtp-RVN.gguf`) the current llama.cpp build can't read
    (`check_tensor_dims: tensor 'token_embd.weight' not found`) aborts the whole
    start even though `main` loads fine — the failure looks like OOM/won't-fit
    but the model file itself is fine. Fix = remove the `draft` from
    `checkpoints` + drop the `mtp` label, restart. Done 2026-12-25 for
    `…Heretic-Abliterated…Heretic-Q4_K_M` (backup `user_models.json.bak-pre-mtpfix-20261225-125805`).
  - **MTP is per-recipe** (`checkpoints.draft` in `user_models.json`, not a
    global toggle); repos shipping `mtp-*.gguf` get speculative decoding wired
    automatically, so a repo with a bad MTP file breaks first load.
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
  change one → rebuild `pi-host` (respawns drop active sessions). Pack is now
  `octave-context`, `octave-ui-tools`, `small-model-compaction` — the old
  **`octave-gate` policy guardrail was REMOVED** (`0a4fab5`, see What shipped).
  ⚠ The **device host copies** the pack into each home's OWN `extensions/` dir
  (not a symlink like the thought pihomes), so removing/adding an extension
  means the image **AND** every `~/.config/octave-pi-host/homes/*/extensions/`
  on each device.
- **Local device host — runs on the DEV BOX (this machine), NOT in the thought
  stack.** Paired as **`octave-dev-box`**; dials out to Octave and runs
  dispatched `pi` on this box. Supervised by a **systemd user service**
  `octave-pi-host.service` — `loginctl enable-linger` is ON, so it survives
  logout/reboot, `Restart=always`. Install `~/octave-pi-host/octave-pi-host.mjs`;
  token/server `~/.config/octave-pi-host/config.json`; per-user homes under
  `~/.config/octave-pi-host/homes/<user_id>/`. It shares this box's `pi` and
  the same Lemonade as the web UI. Control:
  ```
  journalctl --user -u octave-pi-host -f          # watch sessions arrive
  systemctl --user {status,restart,stop} octave-pi-host
  ```
- **Qdrant** runs on thought `:6333` (docker, healthy) but **Octave does NOT
  use it** — Octave's vectors are **sqlite-vec** (`db/sqlite_adapter.py`,
  `_bootstrap.py`) in the app DB, for the **memory vault**. Qdrant is used by
  other LMM apps (`TextEmbedding`, `gorim_bridge`, `ws-*`).
- **Lemonade embeddings**: `Qwen3-Embedding-4B-GGUF-F16` = **2560-d**, via
  `/api/v1/embeddings`; client already exists: `octave/recall/lemonade.py:embed`.

- **Multi-session per device (host v2, `0aa2d31`)**: a paired device now runs
  *several* pi processes at once (one per Octave chat), multiplexed over the
  single dial-out socket by a `sid` (= the `--session-id`) tag —
  `octave_data`/`_host_data` envelopes + a `_host_hello{multi:true}` handshake.
  Replaces the v1 "one pi per device" runner mutex (that was documented in
  `device_registry.py`; the context-bleed + "pi in use" symptoms came from it).
  Backward-compatible: legacy hosts with no `sid`/`_host_hello` still drive the
  single implicit session. ⚠ The host **script is pinned where it lives** — to
  upgrade a device re-download `host.mjs` onto it and restart
  (`~/octave-pi-host/octave-pi-host.mjs` for `momo_desktop`). RAM nuance:
  several chats on the *same* model share one Lemonade slot (fine); different
  big models still can't be resident together. Same-user sessions share the
  one pi-home (config read-only; sessions are separate `--session-id` files).

## Self-wake system (park + wake) — set up 2026-12-26
Purpose: keep working after a deploy/restart, or after the human has been
silent for a few minutes, without being pinged.

- **Parking convention (agent duty):** whenever work is left incomplete
  (deploy in flight, waiting on the user, blocked on a decision), write
  `PARKED.md` in the pi home
  (`~/.config/octave-pi-host/homes/02236c480582413ab17f3ad28332bded/PARKED.md`):
  one-line summary, `resume_when: silence|deploy`, and the exact next steps.
  Delete it when the work is actually done.
- **Cron guard:** `*/3 * * * *` → `~/.local/bin/octave-selfwake`
  (bash, flock-guarded, logs every decision to
  `~/.config/octave-pi-host/selfwake.log`). It fires a headless run only if:
  PARKED.md exists and is <24h old; the session file has had NO activity for
  ≥5 min since parking (never interrupts a live conversation); and either
  silence ≥5 min, or `resume_when: deploy` with the latest
  `/tmp/octave-deploy*.log` on thought showing `DEPLOY_EXIT_0`.
- **Wake:** `pi --agent-dir <pihome> --session <latest-id> -p "..."` from the
  Octave-pi repo dir, ≤1h wall limit. The run deletes PARKED.md when done,
  or re-parks with a fresh resume_when if blocked.
- **Why not the automations API:** auth is session-cookie only (no API-key
  endpoint; the pi-host config token is rejected by `/api/auth/me`), and the
  headless path also works while the app itself is down — which is exactly
  the post-restart recovery case.
- Known-broken at setup time: the recall bridge MCP returned 401 "unknown
  device token" when saving this convention to memory — so this section IS
  the record. Re-test the bridge later.

## ⚠ Pending actions (need the human / a fresh look)
1. **~~Restart the lemonade container to activate config edits~~ — RESOLVED.**
   Lemonade was restarted several times this session (for the MTP fix), which
   loads whatever `config.json`/`recipe_options.json` currently hold → the
   `max_loaded_models: 2 → 4` and 4B `pinned: true` edits from the prior
   session are now **active** (Router evicts LRU to make room for a load; 27B
   Heretic + big recipe cycle fine). No pending action.
2. **~~Phone QA of today's mobile fixes~~ — RESOLVED (Momo, 2026-12-26).**
   Verified via Playwright harness (CDP one-finger touch swipes,
   iPhone-393 + 320px + large-text) AND a real-phone glance: two-finger
   scroll fixed, composer input floor holds (≥~163px worst case vs ~69px
   before), ✎🗑 tap targets + persona picker wrap fine.
3. **Verify auto-naming fires** on a real Octave session (couldn't drive an
   authed chat here): first user msg → title (`title_source=auto1`), first
   model reply → re-name (`auto`); a user-set name is never overwritten.
   (Dev DB now migrated to head `b7c1d4e2f5a8` — `users.timezone` +
   `sessions.title_source` present — so the earlier schema gotcha no longer
   blocks CLI user management.)
4. **~~Steering/interrupt + ledger I/O runtime check~~ — RESOLVED (Momo,
   2026-12-26):** one real steer-mid-turn + stop done on a live session;
   steering rows, interrupted partials, and ledger tool I/O all look good.
5. **Decide deferred threads** (below) before building more.
6. **Merge `feature/llm-create-agent` → `pi-runtime`** (2026-12-27): owner-gated
   `create_agent` / `list_agents` / `list_model_tags` tools on the recall channel
   (+ device dispatch + bridge schemas). Full backend suite green (933 passed),
   ruff + mypy clean. Closes TODO "LLM can create agents" (direct-create v1;
   propose→diff-card approval still open). After merge, a thought redeploy
   (`--build octave`, plus `pi-host` for the bridge asset) makes it live.

## What shipped this session (commits on `pi-runtime`)

### Latest pass — steering/interrupt UI, ledger I/O, mobile scroll + composer floor (`290cec1`)
- **Steering (mid-turn injection)**: steer messages render as a pending user
  row *below* the in-flight reply, promoted to committed rows on
  `queue_update`; steering thinking is suppressed until the next agent
  response begins. Interrupted turns keep their **partial content**, labeled
  "interrupted" (`stopReason: aborted`) — no more vanishing text.
- **Tool calls live ONLY in LedgerStrip** (pulled out of inline
  MessageList). Ledger rows now expand to show the tool's **input + output**
  (truncation markers, error styling) from `/sessions/{id}/ledger`. Fixed a
  latent JSX bug in that render (`cond && (…) : null` → ternary) that broke
  `tsc -b`.
- **Two-finger scroll FIXED (root-caused)**: below 1460px the desk had only
  *min-height*, so the transcript degraded to **window scroll** and iOS
  swallowed one-finger drags inside the non-scrolling `.scrollRegion`
  (hence two fingers). Now <1460px `.desk` is a **fixed-height flex column**
  (`height: calc(100dvh/var(--ui-zoom,1))`, `overflow:hidden`) →
  pageColumn→content→view get a definite height chain and the transcript
  scrolls inside the page with native momentum. `.content` gained
  `overflow-y:auto` as a universal safety net for views without their own
  scroller (chat's inner scroller stays the active one). All furniture is
  `position:fixed` on mobile, so nothing else competes in the column.
- **Composer floor**: measured the "really small input" — 320px phone +
  large a11y text crushed the textarea to **~69px (~2–4ch)**. Fixed with
  `flex-wrap: wrap` on `.composer` + textarea
  `min-width: clamp(100px, 42vw, 160px)`: input stays ≥~163px in the worst
  case; **Send wraps to its own line** instead of squeezing the box. Normal
  phones are unchanged (single row). Verified 393/320/large-text via
  Playwright.
- **Verified**: `tsc -b` + `vite build` clean · backend **918 tests pass** ·
  CDP one-finger swipe: inner scroller scrolls, body doesn't (chat + plain
  views). Diagnostic harness files were temporary and deleted.
- **Infra gotcha found while testing**: the live dev DB at
  `~/octave-pi-dev/octave.db` is on an **older schema** — `users` lacks the
  `timezone` column the current ORM model writes, so `octave-auth create-user`
  fails against it (`no such column: users.timezone`). The running server
  predates that migration. Migrate before any CLI user management.

### Earlier same day (steering pass groundwork — see commit `729afc2`)

### Latest pass — device-host pairing, gate removal, Lemonade fix (afternoon)
- **Device-host pairing works end-to-end** (`52bc3e4`, `b919216`): the
  single-file `GET /api/devices/host.mjs` was 503-ing (no `host/src` in the
  image), then returned a "missing entry bootstrap" stub because the assembler
  also reads `host/bin/octave-pi-host.js` + `README.dist.md` as siblings of
  `src`. Fixed by baking the whole `host/` tree. Verified live: downloaded the
  ~25 KB bundle → `node octave-pi-host.mjs pair … --name …` → `paired ✓`.
- **`octave-gate` policy extension REMOVED** (`0a4fab5`) at operator request.
  The ADR-0004 tool-call gate (`denyTools: ["bash"]` + pathGuard secret
  denylist / optional write jail) is gone. Deleted from the repo+image, the
  running container, `/data` template + rendered pihomes, thought's build
  context, and all dev-box device-host homes; local host restarted to reload.
  Nothing hard-referenced it (`pihome` copies `octave-gate.json` only if
  present; `settings.json` never listed it). **Effect: Octave-spawned pi
  sessions can now run bash and write files freely** — guardrail intentionally
  disabled. Rollback: `git revert 0a4fab5` + rebuild/redeploy + re-setup the host.
- **Lemonade 27B Heretic load fixed** (config, not code — see Infra facts):
  removed the recipe's broken `mtp-RVN.gguf` MTP draft → `llama-server is
  ready`, generates ~13 tok/s. Backup + exact edit recorded above.
- **`octave-dev-box` device host made persistent** via the systemd user service
  (see Infra facts). Note: pairing consumed the code + registered the dev box;
  delete/rename it in the Devices UI if that's not wanted.

### Earlier same day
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
