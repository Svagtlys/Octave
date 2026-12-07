# Glossary

Shared domain vocabulary for Octave. Terms defined here are canonical; avoid
synonyms the glossary explicitly disfavors. Entries are added lazily when a
term actually gets resolved (via triage, grilling, or design work).

## Knowledge Store

**Context Vault**:
The store of standing context items — prompts, preferences, skills, session
summaries, transcript chunks. External knowledge lives *outside* the vault
and flows in via MCP (live query) or user-directed import.

**Gateway skill**:
A skill that documents **how to use a capability available to the agent** —
an MCP tool, a sub-agent, etc. — enhanced guidance beyond what the capability's
own description carries. Distinct from standing skills (prompts/preferences),
which are assigned to agents by tags or names.

- **Derived availability:** a gateway skill is available to an agent iff its
  linked capability is available to that agent — *injected* (unconditionally
  or by selection policy) or *searchable* (see *Injected vs searchable
  tools*). Availability is never assigned directly to the skill.
- **Progressive disclosure:** the agent sees the gateway skill's summary in
  context and loads its full text through a dedicated read tool.

_Avoid_: "tool skill" (initial draft term in #38 triage; too narrow — the
linked capability may be a tool, sub-agent, or other agent-facing surface).

_Drafted in #38 triage (2026-10-18, renamed per maintainer note same day);
storage shape (dedicated `VaultKind` vs `meta` marker) and the read-tool
contract remain open._

**Tool tag**:
An internal Octave annotation on a discovered MCP tool, drawn from a
user-defined registry (`mcp_tool_tag_defs`), stored per server as a
`{tool_name: [tags]}` map on the config row. Drives the **filtering surface
only** (#22) — availability to the model is decided elsewhere (see *Injected
vs searchable tools*).
_Avoid_: "MCP annotation" (tags never travel to the server — MCP has no
tool-annotation primitive), "label" (reserved for GitHub triage labels)

**Model tag**:
An internal Octave capability annotation on a provider model id (e.g.
`thinking`, `coding`, `quick`, `embedding`), drawn from a user-defined
registry (`model_tag_defs`), stored as a `{model_id: [tags]}` map on the
singleton inference config row. Tags originate from the owner or from the
capability probe (the probe auto-creates missing defs and applies tags
additively — user deletions hold until the next probe). Drives model
selection through the `tag_lookup` seam (`octave/db/binding.py`); the pick
among multiple matches is lexicographic-first until the decision-model
successor lands (#14 design §9).
_Avoid_: "capability label" (label is reserved for GitHub triage labels),
"model capability" (implies engine-reported truth; tags are user assertions —
a tag on a removed model fails at call time, not at write time)

**Capability probe**:
The best-effort step, triggered by an owner action (saving the inference
engine config, or fetching the model list), that derives model tags from
engine metadata through the documented heuristic map
(`octave/inference/capabilities.py`) and applies them additively. A failed
probe never blocks the action that triggered it.
_Avoid_: "auto-tag" (implies unattended — the probe runs only when the owner
acts), "capability detection" as truth (the heuristic map is a guess, not a
guarantee)

**Injected vs searchable tools**:
The two canonical availability tiers for a capability facing the model.
*Injected*: the tool's schema is present in the model request — the model can
call it directly. *Searchable*: absent from the request, discoverable and
callable on demand through a discovery surface. How a tool became injected
(unconditionally, or by a per-turn selection policy) is selection policy
inside the injected tier, not a third tier.
_Avoid_: "auto-inject"/"context-inject" as tiers (selection policy, not
availability states), "hidden" (implies unavailable — user-initiated calls are
a separate surface), "exposed" (overloaded with server-side MCP exposure)

## UI

**Component Catalog**:
The set of host-native UI primitives an agent may address when generating
interface descriptions — name → component + props schema. The shared
primitives library (#7) is the seed of Octave's catalog; the registry layer
is deferred to a dedicated generative-UI ticket.
_Avoid_: "widget library" (implies third-party/pre-built, not agent-addressable)

**Elicitation**:
The MCP mechanism by which a server requests structured input from the user
mid-tool-call via a flat JSON Schema, answered through the client with
accept/decline/cancel. Octave renders elicitation as a form built from the
Component Catalog.
_Avoid_: "prompt", "form request" (both collide with vault prompts and
generic HTML forms)
