# Chat Default-Agent Spawn — Design

> Issue: #167 · PR: #168 · Branch: `fix/chat-default-agent-spawn`
> Date: 2026-11-28 · Status: Approved in brainstorming
> Depends on: 2026-09-27 Agent Lifecycle Model design, 2026-09-25 Tool-Use Orchestration Loop design, 2026-11-23 Wire-E2E-Request-Flow design
> Milestone: 0.1 — "chat works out of the box"

## Problem Statement

Chat appears dead after inference settings are saved: `MessageRouter.deliver`
awaits a roster candidate that never arrives, because nothing ever creates or
spawns an agent definition into a chat session. There is no agent-management UI
in 0.1, and the lifecycle spec (2026-09-27) deliberately shipped
library-level only — no routes, no composition wiring. Issue #167 closes that
gap with the smallest possible seam: a built-in default agent, spawned on
demand.

## Goal

When a user sends a message in an active session and the inference pipeline is
configured, the built-in `octave-default` agent exists, is spawned into the
session, and takes the turn — no agent management required. A saved inference
settings panel is sufficient for a reply.

## Solution (ratified from branch)

`ensure_default_agent(session, *, adapter_name, model, session_id)` in
`octave.agent.composition`, called per inbound WS user-message frame inside the
caller-owned transaction (never commits):

1. Build the desired binding from live engine config:
   `ExplicitModelBinding(kind="explicit", adapter=<live adapter>, model=<default_model or "">)`.
2. Definition missing → create `octave-default` (name "Octave") with that
   binding.
3. Definition exists and is **paused** → return without touching anything.
   Pause is a policy gate: the session awaits its human.
4. Definition exists and the binding drifted (adapter swap / model change via
   Settings) → update `model_binding` to follow the live engine (hot-swap).
5. Session already has **any** agent instance → do not spawn. A session with a
   roster owns its roster; multi-agent orchestration stays explicit.
6. Otherwise `AgentInstanceManager.spawn(agent_id=DEFAULT_AGENT_ID, session_id=...)`.
   All lifecycle gates (terminal session, duplicate, participant creation /
   re-invite) are enforced by the manager — the spec's single write path is
   preserved.

Idempotent: repeated frames re-run the checks and produce no duplicates
(`UniqueConstraint(agent_id, session_id)` plus the manager's
`InstanceExistsError` guard backstop step 6).

## Deviation register (deliberate, 0.1 pragmatism)

| # | Deviation from lifecycle spec | Justification |
|---|---|---|
| D1 | `explicit` binding instead of `tag` form | Model tagging (#14) is unimplemented; `kind: "explicit"` is spec-legal. Migration to tag-form binding is a follow-up once #14 lands. |
| D2 | Runtime writes to the definition row (drift sync, step 4) | `octave-default` is harness-managed, not user-authored; the "read-only at runtime" rule protects user definitions. Drift sync is what makes Settings hot-swap work with zero UI. |
| D3 | Spawn at first user message, not at session creation | Matches the architecture's "route to active agent (or spawns new)"; leaves the session-creation REST route untouched; spawn is idempotent and cheap. |
| D4 | Default defers to *any* existing roster, not just other defaults | Fallback semantics: the default fills agent-less sessions only. Keeps 0.1 multi-agent behavior deterministic and reversible when orchestration (#87) lands. |

## Defect fix (in scope): error-frame handling

`ensure_default_agent` currently runs **outside** the `try/except` in
`_handle_user_message` (`octave/websocket/connection.py`). A
`TerminalSessionError` — a message into a `completed`/`failed`/`cancelled`
session — escapes the per-frame handler and kills the WebSocket via the outer
`except`.

Fix: move the `ensure_default_agent` call (and the pure
`build_message_router` wiring) into the existing `try` block, so any failure
follows the established per-frame path: `rollback` → send
`{"type": "error", ...}` frame → socket stays alive. The transaction boundary
is unchanged (the `async with factory()` scope already wraps both calls).

## Testing

- Existing unit tests in `backend/tests/agent/test_composition.py` are kept
  as the behavior contract: create-and-spawn-once (idempotency), binding drift,
  paused-respected, roster-deferral.
- New WS-level regression test: user message into a terminal-status session →
  error frame received, socket stays open (fails red before the fix).
- New WS-level test: first message on a fresh session spawns the
  `octave-default` instance and produces a reply (guards the end-to-end
  wiring this issue is about).

## Consequences

- `octave-default` appears in any DB that serves chat traffic; it is not
  user-deletable in 0.1 (no definition CRUD exists).
- The default's binding tracks the **last frame's** engine config; two
  adapters configured simultaneously is out of scope (single-adapter world).
- When model tagging (#14) lands, D1's migration point is the switch to
  `{"kind": "tag", ...}` bindings with fail-loud resolution.

## Non-Goals

- Agent management UI, definition CRUD routes, per-session agent selection.
- Session-creation-time spawn, tag-form bindings, multi-agent orchestration
  (#87), turn policy.
- Frontend changes — the WS protocol and frames are unchanged.

## Follow-up Issues to File

1. Migrate `octave-default` to tag-form `model_binding` when #14 (model
   tagging) lands.
2. Definition deletion / re-creation semantics for the harness-managed default
   (extends the lifecycle spec's recorded deletion caveat).
