# Notebook UI swap → container finish → multi-user (plan 2026-12-29)

UI direction settled: **E³ "The Notebook"** (prototypes at `~/octave-ui-preview/e3-notebook.html`).
Sheet-music variants (G/H) shelved. Three phases, sequential; commit per phase-step.

## Phase 1 — Notebook UI swap

### Data model (migration A)
- `notebooks`: id, name, created_by_user_id (FK RESTRICT), sort_order, created/updated.
- `sessions` += `notebook_id` (FK → notebooks, SET NULL… no: **RESTRICT-less nullable** is wrong;
  use ON DELETE SET NULL so a notebook delete never eats pages) + `pinned` bool default 0.
- Migration backfill: one `Loose pages` notebook per user that owns sessions; assign all.
- `stickies`: id, user_id (FK CASCADE), body, source, pos_x/pos_y (nullable), created/updated.

### Backend
- `db/notebook_store.py`: create/rename/list (with per-notebook recent-3 + page count)/pages;
  default-notebook lazy-ensure used by session create.
- `db/sticky_store.py`: user-scoped CRUD.
- `routes/notebooks.py`: GET /notebooks, POST /notebooks, PATCH /notebooks/{id},
  GET /notebooks/{id} (all pages newest-first, pinned first not reordered — newest wins).
- `routes/stickies.py`: GET/POST/PATCH(x,y)/DELETE.
- sessions route: `SessionResponse` += notebook_id, pinned; POST accepts notebook_id
  (default = owner's Loose pages); PATCH /sessions/{id}/pin {pinned}.
- No "live" dot source yet (sub-agents unbuilt) — wire when run status exists.

### Frontend (paper theme swap)
- `theme.ts` + `index.css`: E³ tokens (paper #faf6ee, ink #23201c, accent #9a6b3f, ember #b3541e,
  ribbon red/blue/green), serif stack.
- Shell: drop Sidebar/TopBar → masthead page-column; keep logout as a small link in masthead.
- Routes: `/` → TableOfContentsView (was redirect to /sessions); `/n/$notebookId` → NotebookView;
  `/sessions/$sessionId` stays (chat page); `/apx` → AppendixView; `/vault|/mcp|/agents`
  reachable from Appendix; `/settings` folds into Appendix (embed or redirect).
- `StickiesLayer`: fixed overlay, drag-persist (PATCH pos), ✕ dismiss, "+ note" add.
- `RibbonRail`: pinned pages (max ~4), right edge, click → page; pin/unpin in chat header.
- SessionChatView: remove conversation panel; breadcrumbs (notebook · p.N); page header + pin.
- TableOfContents: notebook rows (name, count) + recent-3 pages each + "+ write a new page"
  + Appendix row (quiet). NotebookView: full page list newest-first.
- Responsive (hard requirement): single paper column everywhere; on ≤720px the ribbon rail
  collapses into a horizontal pinned-page chip strip under the masthead; stickies get
  larger touch targets (≥44px hit areas, touch-action: none); ToC rows full-width tap targets;
  composer stays sticky with safe-area-inset padding (notched phones); no hover-only affordances.
- PWA: vite-plugin-pwa — manifest (name "Octave", paper theme color, standalone display),
  generated icons (192/512 + maskable), service worker precaches the app shell ONLY;
  API/WS always network (never cache transcripts — multi-user correctness).
  Installability must not break the SPA fallback (SW scope /, excludes /api).
- Appendix: Binding & machines (devices + host downloads), Pens (inference settings),
  Household (Phase 3), House rules (gate policy text), links to MCP/Agents/Vault.

### Tests
- backend: notebook CRUD + backfill + session create default/pin + stickies (owner-scoped).
- frontend: ToC renders notebooks/recent, NotebookView lists pages, pin toggles API,
  stickies add/dismiss/persist calls, Appendix sections render; fix App.test.tsx for new `/`.

## Phase 2 — Container finish ✅ (2026-12-21)
- [x] Model discovery in-image: WORKED all along (22 models; earlier "failure" was `docker exec`
      probes missing PID 1's `NODE_EXTRA_CA_CERTS` — uvicorn spawns inherit it via os.environ).
- [x] Full E2E in container: setup → login → inference save → notebook → page → chat →
      assistant reply VERIFIED in the live UI (fresh volume, :8124). Transcript REST lags the
      live turn by design (ingest at idle).
- [x] Race/hardening found en route: discovery retry window in local_models_payload
      (30×5s — beats cold engine boot; default was 3×1.5s) + supervisor attempts 10→20.
- [x] Guard: PUT /settings/inference reports `default_model_known` (false = name not in the
      engine catalog — the ACE-Step-Music footgun); UI warns. Non-blocking per spec #189 D4.
- [x] Runbook: docs/DEPLOY.md (CA placement, model picking, troubleshooting).
- [ ] Actual deploy to thought: next step (needs repo/image on thought).

## Phase 3 — Multi-user ✅ (2026-12-21)
- [x] Scoping audit: notebooks user-scoped (`list_for_user`), stickies 404-not-403 cross-user,
      margins via session access, deactivation revokes all auth_sessions. Solid — no gaps found.
- [x] Gap filled: `PATCH /auth/users/{id}/password` — owner-initiated reset (hasher path,
      revokes the member's sessions instantly; 403 non-owner, 404 unknown).
- [x] Frontend: Appendix → Household already shipped with E³ (list/add/deactivate/reactivate);
      added inline "reset pw" per member.
- [x] First-login: no forced password-change flow exists (trust model) — nothing to skip.

## Deployed to thought ✅ (2026-12-21)
Repo shipped via `git archive` → `thought:~/octave` (the `/srv` path is root-owned);
`OCTAVE_PORT=8100` (8000 taken); build + up via compose. A prior attempt had already
bootstrapped owner `momo` with inference → `http://192.168.0.51:13305/api/v1` (direct,
bypasses Caddy) and the Chat recipe default — volumes reused, data intact. Verified on
the rig: pi spawns in-container, 22 models discovered (throwaway token, deleted after).
URL: `http://192.168.0.51:8100`. NOTE: overwrote `~/octave/.env` with `OCTAVE_PORT=8100`.

## Definition of done
All tests green both suites; container boots and serves the new UI from a single image;
owner can create a second user and that user sees their own ToC; deploy pushed to thought.
