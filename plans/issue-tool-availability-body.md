## Description

Derive tool availability per agent per turn: two tiers — **injected** (schema present in the model request) and **searchable** (absent, discoverable/callable on demand via an Octave-native meta-tool pair). The policy lives in the context plane, reads tool tags ∩ `AgentAssignments.tags`, and defaults untagged tools to injected. Settled model: [ADR 0003](docs/adr/0003-derived-tool-availability-model.md).

## Why

The shipped turn path injects the entire MCP fleet inventory into every request (`DefaultTurnRunner.run_turn` → `translate_tools(registry.inventory())`) — token cost grows with every server added. Issue #22 shipped tags as "filtering surface only" and deferred availability tiers to this ticket; the 0.4 skill-linking chain (#38/#33/#42) joins against the vocabulary settled here.

## Scope

- [ ] Availability policy in `octave.context` (beside `ContextInjector`): per-agent-per-turn effective toolset; tagged tool → injected iff the agent carries any of its tags, else searchable; untagged → injected (ADR 0003)
- [ ] `AgentAssignments.tools_default_searchable` flag (JSON field, zero migration): inverts the untagged default for that agent only; tagged targeting unchanged
- [ ] Octave-native meta-tools, always injected (policy governs the MCP fleet only): `search_tools` (case-insensitive substring over name+description, optional tag intersection, deterministic order, capped results with schemas inline) and `call_tool` (executes any discovered tool through `McpToolExecutor`, reusing the #113 `routes` transcript mapping)
- [ ] `DefaultTurnRunner` consumes the policy's effective toolset + meta-tools instead of the raw fleet inventory
- [ ] Tests: policy (tag targeting, default posture, flag flip), meta-tools (search matching, call routing, unknown tool), turn-runner wiring

Out of scope (follow-ups): HTTP endpoints + Settings UI for the flag; semantic vector search (named successor at the same seam once #13 + #41 land); tool-schema token budgeting (named non-goal in ADR 0003).
