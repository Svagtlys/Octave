# Split runtime: pi in-container or on the user's own PC (transport seam)

**Status: IMPLEMENTED (2026-12-18, Phase 2).** `PiTransport` protocol with
`SubprocessTransport` (default) and `WsTransport` → `PiHost`
(`pi_bridge/host.py`); `pi_runners` registry routes each user to a runner.
The multi-PC hardware integration pass (reverse-SSH tunnel runbook, real
second-machine verification) is parked, not skipped.
The swap plan assumed Octave spawns pi next to itself. New requirement: the
Octave shell should be deployable on a server (reachable web UI), while the
pi harness runs **either** (a) sandboxed inside the Octave container, **or**
(b) on the user's personal PC, where it can reach personal files, tools, and
the local data plane. We decided: **introduce a transport seam in
`octave/pi_bridge` — the RPC client speaks JSONL to a `PiTransport`, with a
`SubprocessTransport` (sandbox mode, today's behavior) and a `WsTransport`
(personal-PC mode, connecting to a new `pi-host` daemon).** The supervisor,
hub translation, and everything above are transport-agnostic.

## Considered Options

- **All-PC deployment** — simplest; but no always-on web reachability, PC
  must stay awake, and the server becomes a second-class citizen.
- **All-server + LAN MCP bridges** — pi on the server reaching PC data via
  MCP servers over the LAN; but every personal capability needs an MCP
  surface, and local tools (filesystem, editor, shell-shaped work) never
  fit that shape cleanly. This is the fallback, not the primary.
- **Transport split (chosen)** — one JSONL client, two transports. Server
  hosts auth/UI/session index/vault; the harness runs where the user wants.
  Matches the product thesis: the life-context data plane lives with the
  user; the web layer lives where it's reachable.

## Decision mechanics

- **Seam shape:** `PiTransport` owns process/socket details — `start`,
  `write(record)`, `close(grace)`, `alive`, `pid`, `stderr_tail`,
  `describe()`, and fires `on_line`/`on_exit(returncode|None)` into the
  client. `PiRpcClient` keeps framing, id correlation, timeouts, dispatch.
  The supervisor injects a `transport_factory(session_id)` instead of argv.
- **`pi-host` daemon (on the PC):** binds `127.0.0.1` only; bearer-token
  auth (4401 close); one pi child per connection (`pi --mode` rpc + fixed
  argv/pihome); pumps JSONL frames both ways; stderr forwarded out-of-band
  as `{"type":"_host_stderr","line"}` control frames (never mixed into the
  protocol stream); reports child exit as `{"type":"_host_exit","code"}`
  before closing. On ws disconnect: stdin-EOF → TERM → KILL ladder, so the
  PC never leaks pi processes when the server vanishes.
- **Network posture:** the daemon never needs a public port. The
  recommended link is an **outbound reverse SSH tunnel** from the PC
  (`ssh -R 127.0.0.1:PORT:127.0.0.1:PORT server`), so the PC initiates and
  no NAT/firewall hole is punched; TLS-over-tunnel by construction. Direct
  TLS is an option for users who manage their own ingress.
- **Failure semantics unify:** ws drops (PC sleeps, lid closes, tunnel dies)
  surface as `on_exit(None)` → session goes **CRASHED** with
  `describe()` naming the host (`ws://…`). CRASHED stays sticky — no
  auto-respawn (a PC that wakes shouldn't silently resurrect a turn); the
  hub's next user message calls `respawn()`, which reconnects and (P1-5)
  resumes the persisted session. The web UI renders "harness offline — send
  a message to resume on <host>".
- **Session routing (P1-5 hook):** `sessions` gains `runtime_host`
  (`local` | runner name, default `local`); the composition layer maps it
  to a transport factory. A multi-runner registry table is deferred to
  Phase 2 until a second PC or the first real need exists.

## Consequences

- Supervisor tests run against in-memory fake transports (no processes) —
  deterministic and fast; subprocess/ws transports get their own loopback
  integration tests (`pi-host` ⇄ `WsTransport` ⇄ fake pi).
- Idle reaping applies equally in both modes (an idle pi on the PC holds
  RAM too).
- Trust model unchanged in kind, broader in scope: a PC-hosted harness
  means the server can drive the PC with the gate extension's guardrails —
  same single-trust-domain caveat as ADR 0004, now spanning two machines;
  the bearer token protects reach, not the user from themselves.
- pi-home config (models/mcp/skills) for remote runners is rendered **on
  the PC** by the daemon's fixed config in v1 (manual); push-sync is
  deferred — one PC, one user, don't build the fleet yet.
