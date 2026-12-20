# ADR 0006 (draft): Cross-machine session handoff — move a live page between the server and a paired PC, context intact

**Status: DRAFT (2027-01-01).** Builds on ADR 0005 (split-runtime
transport seam: `WsTransport` → `PiHost`, `pi_runners` registry, device
pairing) — all implemented. This ADR unlocks the one deliberate
restriction that shipped with it: `PATCH /sessions/{id}/runtime-host`
refuses to move a session **once it has spoken** ("a session that has
already spoken has its pi transcript on that machine"). That was the
correct v1 floor; it is now the feature request.

## The user stories (verbatim intent)

1. "I start a conversation on the server, then want to run it on my
   local machine."
2. "I start on my local machine, but my computer goes down and I want
   to switch to the server."

Story 1 is a **graceful handoff**. Story 2 is **forced reclaim** — the
difference is everything: forced reclaim can only work if the server
kept something while the laptop was alive.

### The mental model (requirements, stated 2027-01-01)

> "You should be able to access the chat from any device — eg desktop,
> laptop, mobile — and continue having it run on the same pi it started
> on, unless you purposefully change it or the original pi is
> inaccessible, eg device off."

That is the spec. Restated as invariants:

- **A page has one home pi** — implicit, not a ritual. It starts
  running on one (server or a paired PC) and stays there.
- **Devices are windows.** Any device opening the URL sees the same
  page, joined, streaming live from the home pi. For server-homed
  pages this already works today; for device-homed pages the server
  relays through the device's daemon connection (ADR 0005).
- **Purposeful change** = the machine picker ("move this page's pi…"),
  which carries context (the move mechanism below).
- **Home pi inaccessible** (laptop off/sleeping/evicted) = automatic
  continuation on the server from the rolling mirror copy, announced
  visibly on the page. When the home returns, the page re-pins back
  through the same move mechanism — or stays, if the user chose it.

No checkout rituals, no per-device state, no download buttons. One
move mechanism, one failover policy, many windows.

## Ground truth (what already exists)

- `sessions.runtime_host` — pins where pi spawns (`null`/"local" =
  server; a `pi_runners.name` = the paired PC). Set-at-creation and
  the locked PATCH both live in `routes/sessions.py`.
- `PiRunner` (kind `device`): the PC dials **in** to `/ws/pi-host`
  with a hashed device token (pairing codes, `last_seen_at` = the UI's
  online/offline signal). The daemon (`pi_bridge/host.py`) owns that
  PC's pi home and speaks the pi RPC frames through the WS.
- A pi session is a **JSONL file** in the runner's home
  `sessions/` dir, named by `sessions.pi_session_id`, and it is
  **append-only with id/parent links** (pi's tree format).
- pi RPC already has `new_session {parentSession}` (context fork) —
  useful for conflict recovery.

## Options considered

**A. Continuous two-way sync (Dropbox model).** Rejected: session
files have two writers with no lock in the protocol; conflict merge
for an LLM transcript is undefined semantics; sync machinery dwarfs
the feature.

**B. Network filesystem (server hosts the file, runner mounts).**
Rejected: pi needs low-latency local fs semantics; fs-over-network is
a crash-generatrix and re-opens the whole "where does the home live"
question ADR 0005 settled.

**C. Explicit checkout/check-in of session bundles, with opportunistic
mirroring for failover.** Chosen: matches the ownership model already
encoded in `runtime_host` (one current host per session), maps cleanly
onto append-only JSONL (descendant checks are cheap and honest), and
degrades gracefully because a conflict is just a fork pi already
supports.

## Design

### Bundle

A session bundle is the raw pi session JSONL — deliberately, so an
exported page is **importable into a vanilla `pi --session …` on any
machine**, no Octave required (this also serves "laptop wants to work
offline/airgapped"). Manifest (sidecar JSON, not in the JSONL):

```json
{
  "octave_session_id": "…",
  "pi_session_id": "…",
  "host": "thinkpad",
  "byte_len": 148223,
  "head_sha256": "…",            // last line
  "exported_at": "…",
  "model": "local-model/…"       // informational only
}
```

### Graceful handoff (story 1)

`POST /api/sessions/{id}/handoff {to: "<runner-name>" | "server"}`:

1. Gate: caller passes `resolve_access`; target runner must be online
   (`last_seen_at` fresh) — **fail loud, never queue**.
2. Server tells the current host to reap pi for the session (kill +
   confirm). `PiHost` gains two daemon RPCs:
   - `export_session {pi_session_id}` → `{bytes, head_sha256}`
   - `import_session {pi_session_id, bytes, overwrite_if_descendant}`
3. Target imports; it accepts iff its own copy is absent, identical,
   or an **ancestor of the incoming head** (append-only descendant
   check on the id/parent chain). Anything else → conflict path.
4. Server flips `runtime_host`, records `handoff_ledger` (below),
   returns. The web UI's existing machine picker becomes the trigger
   — unlocked after first message with an explicit "move with context"
   confirmation (the old strict PATCH stays for pre-flight moves).

### Forced reclaim (story 2 — the dead laptop)

Only possible with a **mirror**: while a session lives on a device
runner, the daemon pushes the session JSONL to the server (a) on every
`agent_settled`, (b) on device disconnect (best-effort, the daemon's
'before-quit' hook), (c) throttled-poll fallback every ~60 s for
crash resilience (laptop mid-turn → worst case we lose the turn in
flight, not the conversation).

Server stores mirrors in a new table `session_mirrors`
`(session_id, host, head_sha256, bytes [or path], mirrored_at)` —
keep the newest per (session, host). `forced_reclaim = POST …/handoff
{to: "server", force: true}`:

1. Gate: target runner must be **offline** (or `force` confirmed) —
   this endpoint exists precisely because the old host can't answer.
2. Server imports the newest mirror into its own home and re-pins to
   local.
3. The page header shows a persistent, quiet banner: "restored from
   your laptop as of 14:32" — never silently.

Reconcile-later: when the laptop returns, its copy will *not* be a
descendant (server appended new turns). On first post-reclaim touch
of that runner, we detect divergence and present the fork choice
(below). We do not auto-merge.

### Conflicts = forks, never merges

If an import's ancestor check fails (both sides appended): offer
"keep both": server keeps its copy; a **new page** is created on the
diverged side via pi `new_session {parentSession}` so nothing is ever
lost or overwritten. Naming: "‹title› (continued)". Ledger row records
the event; user decides the survivor.

**The common wake-up is not a conflict:** laptop off the whole failover
period ⇒ its copy is a strict ancestor of the server's ⇒ the page
re-pins back to the laptop with the server's newer copy pushed down.
Clean, automatic, no fork.

### Security & privacy

- Bundles are full conversations: transfer ONLY over the existing
  authenticated device WS (`/ws/pi-host`, device-token hashed at rest,
  pairing codes single-use) — never a public download URL.
- Handoff endpoints use `resolve_access` (owner/participant); ledger
  is owner-visible.
- LAN posture caveat: the device channel today is `ws://` on the LAN
  like the app itself; handoff adds no new transport. If the app ever
  gets a Caddy/HTTPS route, the device channel upgrades with it —
  noted, not solved here.

### Data model delta (minimal)

- `session_mirrors` table (above).
- `sessions.mirror_state`: `off | on | stale` (default off; on while
  pinned to a device-kind runner).
- No new state for the graceful path — `runtime_host` remains the
  single source of "who is home".

## Phasing

- **M0** — daemon RPCs `export_session` / `import_session` in
  `host.py` + `WsTransport` plumbing + descendant-check helper (pure,
  unit-tested against fixture JSONL). No behavior change.
- **M1** — graceful handoff endpoint + unlocked machine picker ("move
  with context" confirm) + handoff ledger + runbook. Manual QA on two
  real PCs — this finally does the multi-PC integration pass the
  roadmap parked.
- **M2** — mirroring (settled-push + disconnect-flush + poll
  fallback) + forced reclaim + restore banner.
- **M3** — divergence detection on runner return + fork-to-continuation
  UI.

## Decisions (2027-01-01, from the model above)

1. **No raw-bundle download UI.** Conversation portability is the
   automatic move mechanism; a file-download button would only widen
   the privacy surface. (The bundle format stays vanilla-pi-compatible
   by construction, so a manual escape hatch always exists.)
2. **Mirror cadence decided:** push after every settled turn +
   best-effort flush on daemon disconnect + 60 s safety-net poll
   while pinned to a device runner. Simplicity beats LAN-chatter
   worries at this scale.
3. **Failover is offered, not silent:** when the home pi's device link
   drops while someone is viewing, the page banner offers "continue on
   the server" (one tap; default-highlighted). If nobody is viewing,
   re-pinning happens at next open. A page never silently changes its
   home pi without a visible stamp.
