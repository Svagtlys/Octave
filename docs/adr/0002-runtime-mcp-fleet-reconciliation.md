# Runtime reconciliation of the MCP fleet (reverses #21's hot-reload carve-out)

Issue #21 (MCP server config persistence) explicitly deferred runtime
hot-reload: "DB edits take effect at next restart." Issue #172 reverses
that carve-out. We decided: **`POST /api/mcp/servers/sync` reconciles the
live fleet against the persisted `mcp_servers` rows on demand** —
register+start new enabled servers, stop+retire removed/disabled ones,
retire-then-re-register changed ones, rename in place — no restart.

## Considered Options

- **Restart-only (the #21 status quo)** — zero new concurrency surface, but the MCP Connector UI (#47/#48) would tell users to restart Octave for every config edit; unacceptable UX for a local-first tool and a blocker for #47/#48.
- **Automatic watchers (file/DB polling)** — zero-effort sync, but unrequested behavior, polling costs or fs-dependency, and surprising fleet churn behind the user's back. Deferred until a concrete need exists.
- **Explicit on-demand reconciliation (chosen)** — deterministic, testable, composes with the existing UI CRUD flow; the user (or #47's sync affordance) triggers exactly when they expect fleet changes.

## Decision mechanics

Full reconciliation: the DB is the sole source of truth — fleet entries
without a DB row (explicit `configs=` boots) are retired too. Any config
diff (transport included) means retire + re-register, one mutation path;
name-only edits rename in place. `enabled=False` rows mean "must not run."

The critical constraint (unchanged from #18/#21): stopping a supervisor
stays **cooperative** (flag + wake) — cross-task cancellation delivered
into a live connection's SDK cancel scopes corrupts anyio's per-task scope
stack. `McpServerManager.retire()` adds an awaited variant (a per-record
`stopped` event set in the supervisor's `finally`), and the retry backoff
became wake-interruptible so retire never waits out a 60 s delay.
Registry listeners are the exception: they own no SDK scopes, so
`ToolRegistry.detach()` cancels a per-listener `CancelScope` — the same
mechanism `ToolRegistry.stop()` already used wholesale.

## Consequences

- `register()` remains boot-only; `add`/`retire`/`rename` are the runtime verbs. `fleet_configs()` is mcp-plane internal (configs hold secrets — never serialized to HTTP).
- `SyncReport` carries ids only; corrupt rows are skipped (boot posture extended to sync) and failures are contained per-server.
- Shutdown got faster as a side effect: `stop_all()` no longer waits out backoff delays either.
- In-flight tool calls racing a retire get `McpConfigError` (unknown id) — acceptable: the caller initiated the removal.
- #47/#48 gate: they call the endpoint and render `SyncReport`.
