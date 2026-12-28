# Octave Pi — UI/UX To-Do (collated 2027-01-08)

> Working checklist distilled from `TODO.md`, `README.md` (Roadmap),
> `docs/plans/mobile-ux-decision.md` (D4 "Quiet Room" is the canonical
> mobile design; D2 "Reading Room" + extended D4 for desktop), open
> `area:ui` GitHub issues, and memory notes. Canonical roadmaps stay in
> README/TODO — this file is the **front-end-experience** view of them,
> mobile-first with desktop refinements after.

## 0. Recently shipped (context, not to-do)

- One-finger scroll fixed: session pages no longer hijack phone scroll
  (2027-01-08). Watch for regressions in the sticky-composer /
  in-page-scroll pair.
- Page delete affordance: ToC row ⋯ → 🗑 + notebook hover 🗑 (2027-01-06).
- Dark-mode foundation: `[data-theme=dark]` tokens, `theme.ts` controller,
  no-FOUC boot, Settings Appearance card, SpineNav ThemeToggle (2026-12-24).
- Focus mode: manual `f` / masthead chip + `set_focus_mode` model tool
  (verified 2026-12-24), persisted, ~500 ms fold.
- Ledger v1: files + tool calls + touched/deleted files, Sections/Timeline
  modes, provenance jump, attachment backlinks (↳N).
- Voice: STT input (🎙 → editable text) and TTS read-aloud core
  (per-message 🔊, auto-read Off/last, voice picker).
- LLM agent creation direct-create v1 (owner-gated recall-channel tools).

## 1. Mobile UX (top priority)

- [ ] **1.1 Page-delete rework** — current inline "delete …? / keep" row is
      cramped + unintuitive on mobile; redesign *across* surfaces (ToC +
      chat), not a spot-fix (TODO §G). Decision recorded: **soft-delete
      first** (`status='deleted'` + purge sweep) so the ~8 s undo snackbar
      is honest, hard purge later. Verify FK cascade (margin notes, pins →
      ribbon drop, stickies) and add tests: owner-only, hidden from
      list/endpoints, undo restores within window.
- [ ] **1.2 "This chat" settings modal** — consolidate the crowded chat
      header (persona / style / pin, arguably focus-mode) behind one gear/⋯
      on small screens; persona must never overflow; focus affordance needs
      a home that doesn't fight the composer.
- [ ] **1.3 Verify stopgaps on a real phone** — (a) header persona wraps
      cleanly, (b) focus chip clears Send even while the composer grows.
      If (b) fails, 1.2 is the fix, not another raise/wrap patch.
- [ ] **1.4 Live-session delete guard** — deleting the page you're in →
      land on the parent notebook ToC; deleting a *running* session →
      friendly "stop it first" (offer abort-then-delete) instead of a raw 409.
- [ ] **1.5 Touch affordances** — ⋯/✎ and similar hover-reveal controls need
      reliable tap targets on touch (pairs with 2.3; same code, two modes).
- [ ] **1.6 Image history in reopened transcripts** — pi stores image bytes
      in the session file but ingest replays text only, so reopened pages
      show no thumbnails (TODO §Chat #2). Thread image blocks through
      `pi_bridge/ingest` + the transcript endpoint (or per-message image URL).

## 2. Desktop layout (TODO "UI — Desktop layout")

- [ ] **2.1** ≥1024 px: ToC as a persistent narrow left column (notebook
      heads) beside the current page — navigation stays the book.
- [ ] **2.2** Transcript two-column friendly: generous measure, readable
      line length; composer not pinned to a phone-width column.
- [ ] **2.3** Hover affordances for touch-origin controls + keyboard
      shortcuts: `n` new page, `/` focus composer, `⌘K` ToC.
- [ ] **2.4** Ribbon rail (pinned pages) on the right edge at desktop
      widths instead of the mobile fold.
- [ ] **2.5** Breakpoint audit: Settings/Appendix tables currently stack
      like phone cards on wide screens — give them real table layouts.

## 3. Ledger & provenance v2 (TODO §Ledger)

- [ ] **3.1 Full backlinks** — "which responses later referenced this
      file": scan assistant content for file refs → multiple seqs per row.
- [ ] **3.2 Tool-call status badge** (ok/error) — needs pairing
      `tool_call` ↔ `tool_result.is_error`.
- [ ] **3.3 Snapshot/view created & touched files** — clicking a `touched`
      row today only jumps; add sandboxed content view (realpath-containment
      inside the session's pi-home, viewable-mime + size caps). NOT a raw
      read-from-args endpoint.
- [ ] **3.4 Draw on ledger items** — freehand ink / arrows / rectangles;
      strokes persist as first-class ledger annotations (not flattened
      pixels) and flow back into the model's context as image + annotation
      set.

## 4. Voice I/O (TODO §Voice, roadmap #11)

- [ ] **4.1 TTS polish** — sentence-chunk streaming (voice starts before
      the reply finishes); "all" auto-read mode; per-user voice pref on the
      user row (follows account across devices) instead of localStorage.
- [ ] **4.2 Full voice loop** — continuous capture (VAD or hold-to-talk v1,
      not click-per-utterance) → page router (embedding match + LLM
      pick-or-create, names its page out loud) → contract pass (≤2
      clarifying rounds) → send → speak reply. Mood tag on the *human*
      input (`[mood: …]` as context, never raw transcript text), may steer
      prosody. UI: floating mic orb (listening/thinking/speaking) with
      barge-in; v1 push-to-talk.

## 5. Model control & review cards (roadmap #9–10, TODO §I)

- [ ] **5.1 LLM settings tool** — narrow allowlisted settings surface
      (default model, focus mode, inference params); every write surfaces a
      settings-change card (before→after + one-click undo); never exposes
      secrets/vault.
- [ ] **5.2 Agent-edit propose → diff card → approve** — `get` free,
      `patch` PROPOSED only; approval IS the command record; no silent
      writes; owner-scope + tag-registry validation (existing 422 path).
      (Direct-create v1 shipped; the diff-card refinement is the open part.)
- [ ] **5.3 Shared review-card seam** — one card component reused by 5.1/5.2
      so before→after, apply/reject, undo stay consistent.

## 6. Artifacts & drawing staircase (roadmap #5–#8)

- [ ] **6.1 LLM web-page artifacts** — ` ```artifact ` fence → store →
      sandboxed iframe viewer route; versioned per turn; openable as
      notebook pages.
- [ ] **6.2 Sketchpad composer attachment** — blank-canvas sheet: draw,
      optionally hand/lasso-edit, attach to the next prompt as an image part.
- [ ] **6.3 Ink on artifacts** — pick route after 6.1/6.2 prototype:
      (a) overlay ink over live iframe, (b) one-click screenshot → drawable
      ledger image (simpler, survives re-renders).

## 7. Cross-page conversations @pagename (TODO §E)

- [ ] **7.1 `page_message` substrate** — delivery to another session's hub:
      turn-shaped event AND persisted to target transcript (survives
      reload).
- [ ] **7.2 `octave-pages` tool** — `list`, `read`, `say <page> <text>`;
      user `@page` mentions address it.
- [ ] **7.3 UI surface** — `@` autocomplete in ChatInput (owner pages);
      incoming messages render distinctly (source chip linking to the
      originating page, like margin pins); per-session inbox counter in the
      This-page card.
- [ ] **7.4 Safety & liveness** — untrusted-content posture (source label +
      "data, not instructions"); per-hop rate limit + depth cap; sleeping
      targets woken headlessly (reuse C2 runner spawn-and-settle).

## 8. Providers & subscriptions UI (roadmap #1)

- [ ] **8.1 Claude Pro/Max/Ultra via `pi-claude-pro`** — experimental,
      off-by-default toggle + Appendix login-paste flow; usage footers
      visible in transcript. Integration sketch in
      `plans/subscription-providers.md`.
- [ ] **8.2 ChatGPT/Codex/Copilot** — pi-native `/login` flows through the
      same Appendix login-paste surface (see support matrix in the plan).

## 9. Dark-mode follow-ups (TODO §Voice/Dark mode)

- [ ] **9.1** Persist theme on the **user row** (like voice prefs) so it
      follows the account across devices, not just localStorage.
- [ ] **9.2** Verify ledger thumbnails + PDF frames don't double-flip under
      `[data-theme=dark]`; add `--color-ribbon-*` tokens and tokenize
      `RibbonRail` module CSS (only remaining hex literals).

## 10. Migrated from GitHub issues (issues closed 2027-01-08)

These were open `area:ui` issues; the checklist line is now the tracker.

- [ ] **10.1 MCP tool explorer + manual invocation UI** (was #50) — server
      CRUD exists (`/mcp`); the tool-level browser with schemas and a manual
      invoke path does not (explicitly absent per `McpServersView`).
- [ ] **10.2 Context vault browser at `/vault`** (was #51) — categorized
      skills / prompts / preferences; the route is currently a
      PlaceholderView pointing at these issues.
- [ ] **10.3 Vault item editor** (was #52) — create/edit/delete vault items.
- [ ] **10.4 Per-session context viewer** (was #53) — what is injected into a
      running session (agent definition, persona, context items), viewable
      from the page or Appendix.
- [ ] **10.5 Expose `tool_call`/`tool_result` events in the transcript API**
      (was #158) — dependency of §3.2 status badges.
- [ ] **10.6 Bug: unpaired tool-call rows render nameless 'tool' error
      cards** (was #195).

Closed as superseded (no checklist line needed):

- **#54 agent status dashboard** — session state is visible in the notebook
  UI (ToC running badges, This-page card); agent definitions live at `/agents`.
- **#55 agent panel in chat** — replaced by the This-page card + agent editor
  + ledger.
- **#59 user preferences panel** — Settings has Theme / model assignment /
      MCP / devices cards; residual gaps (voice pref persistence, language)
      are §4.1/§9.1.
- **#119 responsive mobile shell** — superseded by the E³ notebook UI
  (mobile-first) + 2027-01-08 scroll fix; live follow-ups are §1–§2.

## 11. Parked (README "Still parked" + later buckets)

- Charts for structured tool output (needs an output schema to honor).
- Runners settings UI.
- Bulk tidy: multi-select in notebook view ("delete these 12 old pages").
- Full voice mode wake-word (v1 is push-to-talk).

## Suggested order (mobile-first)

1. **§1 mobile** — 1.1 (soft-delete + undo), 1.2/1.3 (header/modal, phone
   verify), 1.4 (live guard), 1.5 (touch affordances), 1.6 (image history).
2. **§9 dark-mode follow-ups** (small, closes the Dec-24 work).
3. **§10.6 tool-card bug** + **§10.5 transcript API events** (small,
   unblock §3.2).
4. **§2 desktop layout** (D2 + extended D4) — after mobile is stable.
5. **§3 ledger v2** then **§6 artifacts/ink staircase** (viewer → ink →
   sketchpad order, per README).
6. **§5 review-card seam** before anything else that writes settings.
7. **§10.1–10.4 MCP/vault/context surfaces**, **§7 @page**, **§8 providers**,
   **§4 voice loop** — independent tracks.
