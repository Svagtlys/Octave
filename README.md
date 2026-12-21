# Octave

> [!IMPORTANT]
> **Octave is an LLM-developed project.** Code is written by AI agents under the direction of a human software engineer, who reviews all logic and makes the architectural decisions.

> [!WARNING]
> **Not accepting external pull requests until v1.0.0.** The base architecture of Octave is still being decided, and these foundational decisions must be made with the long-term future of the repo in mind — consistency of design matters more than contribution volume at this stage. Please open issues instead: feedback, bug reports, and ideas are welcome and will shape the direction of the project.

## What is Octave?

Octave is a **local-first personal assistant**. The coding-agent industry
solved *repo context*; Octave is about **life context** — identity, curated
memory, and your personal data sources. The test that drives the design:

> *"Where did I put the scissors?"*

A coding harness can't answer that. Answering it needs three things no
repo-shaped tool provides:

1. **Identity injection** — the assistant knows who you are, how you like
   things done, and which standing instructions apply (the vault's
   preferences/prompts, rendered into every session).
2. **Curated object memory** — a recall store you write to *and* that
   quietly learns from your conversations (transcript ingest), queried
   semantically across sessions.
3. **A personal data plane** — your actual data sources (homelab, docs,
   mail, whatever you connect) exposed as MCP tools.

Octave does **not** reimplement an agent runtime. The loop, provider
management, MCP client, skills discovery, compaction, and transcript
persistence are delegated to [pi](https://github.com/badlogic/pi-mono)
(`@earendil-works/pi-coding-agent`, version-pinned), one subprocess per
active session. Octave is the product shell: auth, session index, standing
context, memory, the web UI. ([ADR 0004](docs/adr/0004-agent-runtime-delegation-to-pi.md))

**Core principles:**

- **Local-first** — all data stays on-prem. The only network calls are to
  inference/embedding endpoints you configure (e.g. a box running
  [Lemonade](https://github.com/lemonade-sdk/lemonade)).
- **Delegation over reimplementation** — commodity runtime problems go to
  a pinned, conformance-tested runtime; Octave's code lives in the
  life-context layer.
- **Config as the interface** — Octave steers pi by rendering per-user pi
  homes (`models.json`, `mcp.json`, skills, context, gate policy), not by
  patching it.
- **User-owned knowledge** — memory is vault items in your SQLite file,
  exportable and inspectable; nothing lives only inside a model.

## Architecture at a Glance

React frontend + FastAPI shell, one pi subprocess per active session, one
vector-capable local database (SQLite + vec0):

| Component | Role |
|-----------|------|
| **`octave.pi_bridge`** | pi lifecycle (spawn/idle-reap/crash-revive), per-user pi-home renderer, RPC JSONL client, event→UI translation, model catalog via throwaway pi |
| **`octave.recall`** | Built-in MCP server: `remember` / `recall_memory` / `list_memories` over vault notes, embedded via your local embedding model |
| **`octave.ingest`** | Crash-safe transcript ingest — finished pi sessions become searchable `transcript_chunk` vault items ("you never asked me to remember, but the transcripts are the record") |
| **`octave.db` + `octave.auth`** | Thin session index, vault, config rows; argon2id multi-user auth scoping *views* (single trust domain) |
| **Frontend** | Streaming transcript with tool cards/thinking blocks, `show_form` dialogs, vault browser, MCP fleet config, settings |

Full details in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md); the swap
decision and reversal map in [`docs/adr/`](docs/adr/).

## Roadmap

Octave is pre-1.0. Progress is tracked in [`docs/TODO.md`](docs/TODO.md)
and [GitHub issues](https://github.com/Svagtlys/Octave/issues). Current
state (branch `pi-runtime`):

**Done**
- Full pi-runtime migration: agent loop, MCP fleet, standing context,
  skills projection, session index, rich UI parity (Phase 1 gate +
  deletions + Phase 4 rich UI)
- Recall MCP server + object memory (the scissors test passes end-to-end)
- Transcript ingest → memory without being asked
- Session summaries rebuilt on pi transcripts
- Model catalog + capability tags served by pi; Settings drives pi's model
  discovery (`local-models.json` projection) + cold-boot retry hardening
  and the `default_model_known` guard
- Split-runtime transport seam (`SubprocessTransport` / `WsTransport` +
  PiHost) with a `pi_runners` registry
- Multi-user auth, tool-call gate extension, form round-trips, table
  rendering for structured tool output
- Notebook UI swap (E³): paper skin, ToC-first nav, notebooks/pages/
  ribbon pins/Now pile/margin notes/Appendix, desktop margin column
- Household UI (add/deactivate/reactivate members) + owner password
  reset (`PATCH /auth/users/{id}/password`, instant session revoke)
- Container E2E (fresh-volume browser test) + deployed to `thought`
  (runbook: [docs/DEPLOY.md](docs/DEPLOY.md))

**Up next (ordered 2026-12-21)**
1. **Claude Pro/Max/Ultra provider** via
   [`pi-claude-pro`](https://pi.dev/packages/pi-claude-pro) — research +
   integration sketch in
   [plans/subscription-providers.md](plans/subscription-providers.md).
   Biggest unlock (a strong generalist beside the local rig); baking,
   Appendix login-paste flow, experimental toggle. Seamless switching
   (`pi_set_model`) already ships.
2. **Focus mode for chat, model-triggerable** — the first "model-control
   tool + transcript card" seam; items 9–10 reuse it. Smallest win.
3. **Speech-to-text input** — mic key → editable composer text; whisper
   sidecar probe on `thought` first (no TTS/STT on the Lemonade proxy
   today).
4. **Ledger item viewers** — PDFs/images inline (lightbox/reader). First
   rung of the ink staircase (4 → 5 → 7 → 8).
5. **Sketchpad composer attachment** — draw in Octave, submit via chat.
6. **LLM web-page artifacts** — sandboxed iframe, versioned, openable
   as pages.
7. **Ink on ledger items** — annotations as first-class objects, flow
   back into context.
8. **Ink on artifacts** — screenshot→drawable route (see TODO).
9. **LLM settings tool** (allowlisted, before→after card + undo) —
   reuses seam from 2.
10. **LLM agent creation** (propose → diff card → approve) — reuses
    seam from 2; last until the review-card UX is battle-tested.
11. **Text-to-speech output** — read-aloud, sentence-chunked; shares the
    engine probe from 3.

**Still parked**
- Multi-PC integration pass: reverse-SSH tunnel runbook + real
  second-machine verification of `WsTransport` → PiHost
  ([ADR 0006 draft](docs/adr/0006-cross-machine-session-handoff.md))
- Charts for structured tool output (needs an output schema to honor)
- Runners settings UI
- pgvector adapter; per-user OS-level isolation if a real use case appears

## Development

See [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) for setup instructions.

## License

[AGPL-3.0-only](LICENSE) — compatible with the MIT-licensed pi runtime it
embeds.
