**Status: SHIPPED (2026-12-18, branch `pi-runtime`, Phase 5 complete).**
All reversals below are landed: the loop, MCP client, context package, agent
instances, and (Phase 5) the entire inference stack are deleted from the
codebase; the pi runtime, recall server, transcript ingest, and rich-UI
transport are live behind `OCTAVE_PI_RUNTIME_ENABLED=1`. One amendment
during shipping: model discovery (`GET /settings/inference/models`) is
served by a throwaway pi RPC process (`pi_bridge/model_catalog`) rather
than an Octave-rendered catalog query — the list is what pi can actually
run.

# Delegation of the agent runtime to pi (reverses the in-house harness decisions #8, #93/#98/#100, #79, #27)

Octave's founding posture was a from-scratch harness: our own inference adapter
(#8), MCP client + lifecycle + registry (#11/#18/#21/#93/#98/#100), tool-use loop
(#79), message router (#27), and context injection (#34). We decided:
**Octave stops being an agent harness. The agent runtime — loop, provider/model
management, MCP client behavior, skills discovery, compaction, transcript
persistence — is delegated to one pinned `pi --mode rpc` subprocess per active
session.** Octave becomes the product shell: auth, session index, standing
context config, skills projection, MCP fleet config, recall MCP server, and the
web UI. Full plan:
[`plans/2026-12-17-pi-runtime-swap-plan.md`](../../plans/2026-12-17-pi-runtime-swap-plan.md).

## Considered Options

- **Continue in-house** — full control, but we lose the scale answers pi already
  has (deferred tool exposure, progressive-disclosure skills, mature compaction)
  and spend our hours where commodity already exists; the product ("where are my
  scissors") is one loop-wide refactor behind us at 38k LOC.
- **Adopt a full open-source assistant (Open WebUI/LibreChat et al.)** — fastest,
  but they optimize for chat-with-documents, not identity-as-config + personal
  data plane + curated memory; same dead end, someone else's shape.
- **Embed pi as a runtime, own the product layer (chosen)** — MIT license,
  documented RPC protocol designed for custom frontends, validated end-to-end by
  a pre-decision spike (`~/pi-octave-spike/`, 2026-12-17): 0.7 s spawn→ready,
  14 s prompt→settled, structured tool `details` intact over JSONL, interactive
  `confirm` round-trips both ways.

## Reversal map

| Superseded | What it owned | Goes to |
|---|---|---|
| #8 (inference adapter interface) | completions/streaming/embeddings/registry | pi providers + `models.json` renderer |
| #93/#98/#100 (MCP manager/registry/translation) | fleet lifecycle, tool cache, provider translation | pi MCP client + per-user `mcp.json` renderer |
| #79 (tool-use loop) | reason/act/observe | pi loop |
| #27 (message router + decider) | multi-agent turn-taking | deleted (single agent/session; design spec kept for a future subagent extension) |
| #25/#26 partial | live instance state | supervisor state, not DB; definitions/assignments stay |
| #35/#34 partial | transcript brackets/archival; injection delivery | JSONL ingest (chunks); injection via extension reading rendered config |
| transcript model (events/seq) | chat transcript source-of-truth | pi session JSONL; Octave keeps a thin `sessions` index (D1-b) |

## Decision mechanics

- One pi subprocess per active session, idle-reaped, respawn-on-crash; pinned
  pi version (1.10.0 at decision time) upgraded only via PR with the RPC
  conformance suite (golden fixtures seeded from the spike's `events.jsonl`).
- `PI_CODING_AGENT_DIR` isolates a per-user pi home rendered from Octave-owned
  config (models/settings/mcp.json/skills/context file).
- `extension_ui_request` responses are shaped per-method (`confirm`→`confirmed`,
  `select`/`input`→`value`) — translation lives in exactly one hub module.
- Trust model: single trust domain (household). Auth scopes *view*, not
  *isolation*; the gate extension is a model guardrail, not a sandbox. Per-user
  OS-level isolation is on the books pending a real use case.

## Consequences

`octave/inference`, `octave/mcp`, `octave/tools`, the loop/router portion of
`octave/agent`, and `octave/context`'s archiver are deleted after their
replacements pass the Phase-1 parity gate — each deletion its own PR referencing
this ADR. Multi-agent sessions leave the product. Our differentiation moves
wholly to the life-context layer (standing config, memory capture, recall
quality, personal data plane). Risk concentrates in a third-party protocol:
mitigated by the pin, the conformance harness, and the `archive/pre-pi` branch
(`origin/develop` @ 2026-12-17) as the full history fallback.
