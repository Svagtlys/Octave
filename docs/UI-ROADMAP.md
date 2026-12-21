# Octave UI roadmap

Living doc. Mobile-first build is **E³ "The Notebook"** (live, `frontend/`); the paper-archive
prototype set lives in `~/octave-ui-preview/` (e3-notebook.html is the canonical reference).

## Desktop iterations (2026-08-11) — not yet chosen

Three self-contained prototypes, openable side by side; each carries its own annotation banner:

| | file | thesis | cost |
|---|---|---|---|
| **D1 Long Table** | `d1-long-table.html` | phone layout grown up: persistent ToC rail + one column; ribbons keep their exact phone position | plain; width under-used |
| **D2 Reading Room** | `d2-reading-room.html` | the width buys an *organized margin*: pinned pages → flagged index cards, Now pile → docked card column; nothing ever floats over the page | loses the stuck-on-desk charm |
| **D3 Studio** | `d3-studio.html` | desktop's payoff is **process visibility**: transcript column + live workbench (run steps, tool trace, steer box, artifacts); ToC is a hover-widening hairline | two panels compete; needs the run to justify it |
| **D4 Quiet Room** ★ | `d4-quiet-room.html` | user direction after seeing D1–D3: **D2's content model, full-viewport**: quiet 52px ToC spine (color chips; swells on hover, `⌘K` pins open, `Esc` tucks — overlay, no layout jump), chat ~40vw centered, pins & Now as ~10vw edge margin | margin gets tight below ~1300px; workbench (D3) not represented — could dock into the margin when a run is live |

**Decision (2026-08-11, user):** D2's model wins; D4 is its wide, quiet-ToC evolution.
All earlier drafts stay for reference; `?wide` on D1–D3 toggles fluid-width variants.

**D5 (sketch-driven, 2026-12-20):** user annotated a D4 screenshot (image input to pi now works).
Changes folded in: spine notebooks = neutral letter **tabs** (color language was confusing against pin
flags); spine footer hints hidden-when-collapsed + platform-aware Ctrl/⌘; **pinned-lines gutter**
(left of page, ↪ anchors, hover-highlights source); **context dock** between chat and pins rail
(runs / related pages / external notes / media — conditional, absent = desk); rail cards drag toward
page. D5 = current build target. Open from sketch: bottom desk stays empty (user OK), pins/Now stay
far-right (user's "maybe move here?" left un-merged for now).

**D5.2/3 refinement (user):** left gutter = **Margin notes** (user's word for the column) — two
sources, one affordance:
a saved response (pin any reply) or the user's own jotting (+ note) — and anything in it can be
cited: click → ref chip rides into the composer, quotes itself into the transcript on send;
hovering a quote highlights its source. User notes render warm (yellow wash), pinned refs ink. Gutter width now mirrors the context dock
(`clamp(300px,24vw,460px)` — symmetric bookends). Book-spine bars replaced letter tabs (letters
read as keycaps). Spine overlap with the gutter was a real bug, fixed (layout insets past the
fixed spine).

**D5 shipped (2026-12-20, commits 5829206 + babb3ed):** backend `margin_notes` table
(migration c8d2f4a6b9e1) + session-scoped CRUD (participants, no existence leak);
frontend SpineNav (≥1024), MarginNotesPanel (docked ≥1760, drawer below) with
note/pin/cite → ref tray → citations composed into the sent text,
MessageList hover-pin, ContextDock (docked ≥1400; Related = honest empty until
recall), SideRail (pins + Now) replacing floating RibbonRail/StickiesLayer at
≥1400. Deferred deliberately: hover-quote → source highlight (needs transcript
seq anchoring), rail-card-drag-to-page, related-pages wiring (recall), workbench
(D3) docking into the margin.

**Recommendation (mine, for your eyes later):** converge **D3's workbench + D1's rail** — the workbench
is the only iteration that gives desktop a *capability* rather than just width; D2's margin is the calmest
Now-layer and its card format degrades well to a drawer on mobile. Keep ribbons (they work at every width).

## Conventions (all iterations)

- Breakpoints: **<1024px** = current phone build, untouched; 1024–1279 rail + single column; ≥1280 margin/workbench appears.
- Row handles (⋯) and pin controls are hover-revealed on pointer devices, always-visible on touch (`@media (hover:none)`).
- Shortcuts: `⌘K`/`Ctrl+K` contents, `n` new page, `/` focus composer, `Esc` close panel/drawer.
- Settings/appendix tables stay tables at ≥1024 (no phone stacking).
- Composer max width ≈ 1 column of reading measure (~640–760px); the transcript never stretches edge-to-edge.

## Backlog (UI, ordered)

1. Desktop layout decision (pick/blend D1–D3) → spec this file, implement.
2. Handoff UI slice: ⋯ menu "move to ‹machine›…" + header banner on `session_handoff` WS frame (backend ships both today: `POST /api/sessions/{id}/handoff`, frame type `session_handoff`).
3. Subscriptions tiles in Appendix → Pens (pairs with backend S1, see plans/subscription-providers.md).

**D5.1 (2026-12-21, user):** three columns are the desk, not the page —
margin | page | rail mounts in AppShell on EVERY route ≥1400 (margin shows
an empty-state on non-chat pages; rail is global). Margin/cite state moved
to a ShellChrome context; SessionChatView keeps only the ref tray + the
page-context drawer (now a drawer at all widths). ChatInput wrapper fills
its row; stickies never overlap the composer (bottom clamp on chat pages);
spine inset moved from page margin to desk padding (column stays centered).

**D5.2 (2026-12-21, user):** 1) non-chat pages: margin column is BARE
(no header/hint — furniture). 2) spine hover actually widens now (was
opacity-only). 3) context dock back as the desk's 4th column on chat
pages (state published up via ShellChrome). 4) **100% = 150%**: html
zoom applied pre-paint (localStorage `octave.uiZoom` to override, phone
excluded); breakpoints re-read as physical px — desk row >=1460,
spine >=960 (layout budget = physical / zoom).
