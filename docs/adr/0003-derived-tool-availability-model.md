# Derived, human-driven tool availability (injected vs searchable)

The shipped turn path injects the **entire MCP fleet inventory** into every
model request (`DefaultTurnRunner.run_turn` → `translate_tools(registry.inventory())`),
which does not scale past a handful of servers. Issue #22 shipped tool tags as
"filtering surface only" and explicitly deferred availability tiers to a
Context Manager ticket; the 0.4 skill-linking chain (#38 gateway skills, #33
vault population, #42 skill-to-model linking) all join against that missing
vocabulary. We settled the model: **two availability tiers — *injected* (the
tool's schema is present in the model request) and *searchable* (absent,
discoverable and callable on demand) — decided per agent per turn by a
derived policy in the context plane, with no new storage.**

## Considered Options

- **Ternary tiers (auto-inject / context-inject / searchable)** — rejected: the
  model observes exactly two states (schema present or not); "how it got
  injected" is selection policy inside the injected tier, mirroring #34's
  per-turn selection for vault items. Naming it a tier forks the vocabulary
  from the injection engine's shipped posture.
- **Declared availability (stored per-tool or per-agent-per-tool property)** —
  rejected: new schema, a second "what reaches the model" mechanism, and it
  contradicts the gateway-skill posture already in the glossary ("availability
  is derived, not assigned"). Derived from existing signals — tool tags via
  `ToolTagFilter` + the agent's capability tags — keeps one mechanism.
- **Default-searchable (nothing injected unless tagged inject-worthy)** —
  rejected: a fresh instance with an untagged fleet would give agents zero
  callable tools. **Default-injected** preserves shipped behavior; tags act as
  human-driven *demotion* signals, so the policy is opt-in per tool and safe
  to activate before tagging adoption.
- **Dynamic promotion (`search_tools` mutates the loop's toolset mid-turn)** —
  rejected: makes the tier boundary turn-order-dependent (a tool injected one
  round, searchable the next) and complicates transcript reconstruction. The
  meta-tool pair keeps tiers crisp for the whole turn with `ToolLoop`
  untouched.
- **Tools-plane policy (`octave.tools`)** — rejected: that plane is
  guard-tested pure (no DB). The policy reads sessions and tag maps; it lives
  in `octave.context` beside `ContextInjector`, which already makes the
  identical class of decision for vault items (#34).

## The model

- **Scoping signal:** `AgentAssignments.tags` — the agent's existing capability
  tag set (#34) — is the one vocabulary on both surfaces. Inclusion is by
  intersection, identical to vault-item semantics: a *tagged* tool is injected
  for agents carrying any of its tags and searchable for agents that don't;
  *untagged* tools are injected for every agent. No separate tool-scope field.
- **Search surface:** an **Octave-native meta-tool pair** — `search_tools`
  (keyword substring over name+description, optional tag intersection,
  deterministic ordering, capped results with schemas inline) and `call_tool`
  (executes any discovered tool through `McpToolExecutor`, reusing the #113
  `routes` transcript mapping). v1 is deterministic keyword+tag matching;
  **semantic vector search is the named successor at the same seam once #13 +
  #41 land** (replaces one function body, not the surface contract). #38's
  skill-read tool rides this same native-tool surface.
- **Native-tool exemption:** the availability policy governs the **MCP fleet
  only**. Octave-native tools (`search_tools`, `call_tool`, future skill-read)
  are always injected — they are the machinery of availability; demoting
  `search_tools` would make the searchable tier unreachable.
- **The flip knob:** a per-agent flag on `AgentAssignments` (e.g.
  `tools_default_searchable`) inverts only the *untagged* default for that
  agent — flip on, untagged tools become searchable; tagged targeting is
  unchanged. Zero migration (JSON column); no global config home needed, and
  with today's single default agent the per-agent flag is observationally
  equivalent to an instance-wide switch.

## Consequences

- The `Tool tag` glossary line "availability is decided elsewhere" now points
  at a defined mechanism: the context-plane availability policy interprets
  tags; tags themselves remain annotation (the #22 posture survives).
- `DefaultTurnRunner` swaps `translate_tools(inventory())` for the policy's
  effective toolset; the agent plane stays orchestration-only.
- Tool-schema tokens remain **unbudgeted**: the availability policy is
  human-driven tag discipline; the #36 token budget keeps governing vault
  content only. Unifying them (auto-demoting tools under budget pressure) is
  a named non-goal — it would make tiers nondeterministic from the user's
  view.
- Two calling conventions coexist by design (native calls for injected tools,
  `call_tool` for searchable); the meta-tool descriptions must teach the
  distinction.
- User-initiated tool calls (#113) are a separate surface: unaffected by
  tiers — searchable is about *model visibility*, not callability.
- The 0.4 chain is unblocked: #38's derived gateway-skill availability now
  has a concrete join (capability availability = the two tiers), and #42's
  tag vocabulary has a settled sibling.
