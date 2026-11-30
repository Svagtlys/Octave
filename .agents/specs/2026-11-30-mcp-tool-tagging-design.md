# MCP Tool Tagging — Design (Issue #22)

> Branch: `feature/mcp-tool-tagging` · Draft PR: [#175](https://github.com/Svagtlys/Octave/pull/175)
> Approved: 2026-11-30 (brainstorming session, maintainer sign-off per section)

## Problem & Scope

Octave discovers MCP tools fleet-wide (`ToolRegistry`) but has no internal
vocabulary for them: consumers (Context Manager, future HTTP surface) cannot
ask "which tools do file ops?" or "which tools retrieve context?". Issue #22
adds **internal Octave tags** on discovered tools and a **tag-based filtering
surface**.

**Settled in brainstorming (Q1):** this ticket delivers the *filtering surface
only* — tags annotate tools and expose query APIs. What gets injected/exposed
to the model is unchanged and stays with a later Context Manager ticket. The
GLOSSARY placeholder "Injected vs searchable tools" remains open, re-pointed
to that follow-up.

**Delivery surface (Q6, backend only):** `ToolRegistry`-composable query API +
tag-definition CRUD service. REST endpoints and frontend UI are follow-up
tickets that will wrap these same services.

## Decisions

| # | Decision | Choice |
|---|----------|--------|
| D1 | Tag semantics | Filtering/annotation only; no availability tiers in this ticket |
| D2 | Assignment storage | `mcp_servers.tool_tags` JSON map `{tool_name: [tags]}` — zero new per-tool tables, vault `meta.tags` precedent |
| D3 | Tag vocabulary | User-defined registry; assignments validated against the user's definitions |
| D4 | Definition storage | New `mcp_tool_tag_defs` table (name PK, optional description, timestamps) |
| D5 | Delete semantics | Loud rejection when referenced; `force=True` cascade-strips assignments in one transaction |
| D6 | Architecture | Approach A: read-side join in a new `octave/mcp/tagging.py`; registry, `ToolInfo`, sync, manager untouched |

## §1 Data Model

### New table `mcp_tool_tag_defs`

| Column | Type | Notes |
|--------|------|-------|
| `name` | `TEXT` PK | snake_case, validated by regex; the name **is** the identity — assignments reference it by value |
| `description` | `TEXT NULL` | optional human guidance |
| `created_at` | `UTCDateTime` | base pattern |
| `updated_at` | `UTCDateTime` | base pattern, `onupdate` |

Model lives in `octave/db/models/mcp.py` alongside `McpServer`.

### New column `mcp_servers.tool_tags`

`JSON NULL` — `{tool_name: [tag, ...]}`. `NULL` = nothing tagged on that
server. One Alembic revision adds the table **and** the column.

Promotion trigger (one-way-door note, `vault_tags` style): promote to a
`mcp_tool_tag_assignments` join table only when cross-server tag analytics or
referential integrity at the SQL level becomes a requirement.

## §2 Write Surface — `ToolTagStore`

New module `octave/mcp/tagging.py`. Plane-owned store, the `McpConfigStore`
pattern: constructed with the caller's `AsyncSession`, **never commits**.

API:

- `create_tag_def(*, name, description=None) -> McpToolTagDef` —
  `McpTagInvalidName` on format violation, `McpTagNameTaken` on duplicate
  (check-then-insert + `IntegrityError` race guard, mirroring
  `McpServerNameTaken`).
- `get_tag_def(name) -> McpToolTagDef | None`
- `list_tag_defs() -> list[McpToolTagDef]` (name order)
- `update_tag_def(name, *, description) -> McpToolTagDef | None` — description
  only; **no rename in v1** (rename rewrites every assignment map;
  delete+create is the supported path).
- `delete_tag_def(name, *, force=False) -> bool` — scans
  `mcp_servers.tool_tags` for references; referenced + `force=False` raises
  `McpTagInUse` (message lists offending server ids); `force=True` strips the
  tag from all rows in the same transaction, then deletes the def. Returns
  existence (idempotent for absent names, matching `delete` server precedent).
- `assign_tags(*, server_id, tool_name, tags) -> None` — **full replacement**
  of one tool's tag list (vault `upsert` semantics; empty list clears).
  Validates every tag against `mcp_tool_tag_defs` → `McpTagUndefined` (lists
  offenders). Unknown server id → `McpConfigError`. Tool names are **not**
  validated against discovery results: tags are declarative and may precede
  first discovery or survive tool churn.
- `unassign_tags(*, server_id, tool_name) -> None` — removes the key.

### Format validation

Tag name regex: `^[a-z][a-z0-9_]{0,63}$`. Enforced on def creation and
structurally on assignment (the regex is the definition of a valid tag).

### Explicit isolation

`McpConfigStore`, `to_server_config`, and `FleetSynchronizer` are **not
touched**. Tag writes never route through server-config CRUD, so a tag edit is
invisible to sync diffing (which compares transport configs only) — a tag edit
never restarts a server. `FleetSynchronizer._sync_locked` reads rows but only
via `to_server_config`/`name`/`enabled`; the new column cannot perturb it.

## §3 Read Surface — `ToolTagFilter`

Pure read-side joiner in the same module. Composes on:

- `ToolRegistry` — inventory (self-healing staleness already)
- `McpConfigStore.list_rows()` — the `tool_tags` maps

No cache of its own: tag edits are visible on the next query; zero coherence
machinery.

API:

- `tools_by_tag(*tags, match_all=False) -> list[TaggedTool]` — fleet-wide;
  OR by default, AND with `match_all=True`. Unknown tag names are legal here
  (returns tools carrying them; empty if none) — read paths never validate
  against defs. No tags passed = tag-agnostic listing: every discovered tool,
  each carrying its resolved tags.
- `tagged_inventory() -> list[ServerTaggedInventory]` — per-server inventory
  with resolved tags attached, registration order.
- `tags_for(*, server_id, tool_name) -> frozenset[str]`
- `defined_tags() -> list[McpToolTagDef]` — passthrough to defs (reads via
  the same session's store).

New types (in `octave/mcp/tagging.py`, re-exported from `octave.mcp`):

- `TaggedTool` — `tool: ToolInfo`, `tags: frozenset[str]`, `server_id: str`,
  `server_name: str`
- `ServerTaggedInventory` — `server_id`, `server_name`, `state`,
  `tools: list[TaggedTool]`, plus the freshness fields from
  `ServerToolInventory` (compose rather than duplicate: holds a
  `ServerToolInventory` and its resolved tag maps)

### Corrupt-data posture

Malformed `tool_tags` JSON (not a dict, values not string lists) degrades to
untagged with a logged warning — the established corrupt-JSON tolerance from
`context/injection.py` and the sync boot posture. `ToolTagFilter` never raises
on config data; only `McpConfigError` for unknown server ids (registry/manager
semantics preserved).

```mermaid
graph LR
    DB[(mcp_servers.tool_tags + mcp_tool_tag_defs)] --> TS[ToolTagStore writes]
    DB --> TF[ToolTagFilter reads]
    TR[ToolRegistry inventory] --> TF
    TF --> CM[Context Manager - later ticket]
    TS --> HTTP[REST endpoints - later ticket]
    TF --> HTTP
```

## §4 Errors & Exports

New in `octave/mcp/errors.py`, all subclass `McpError`:

- `McpTagInvalidName` — tag name fails the regex
- `McpTagNameTaken` — duplicate definition
- `McpTagUndefined` — assignment references an undefined tag
- `McpTagInUse` — delete blocked by assignments (carries offending server ids)

Exported from `octave.mcp.__init__` alongside existing symbols, plus
`ToolTagStore`, `ToolTagFilter`, `TaggedTool`, `ServerTaggedInventory`.
`octave.mcp.types.ToolInfo` gains nothing (inference-facing type stays pure).

## §5 Glossary

Add **Tool tag** entry to `GLOSSARY.md`: an internal Octave annotation on a
discovered MCP tool, drawn from a user-defined registry, driving the filtering
surface only. The "Injected vs searchable tools" placeholder stays open,
re-pointed to the follow-up Context Manager availability ticket.

## §6 Testing

- `tests/mcp/test_tagging.py` (store): def CRUD (taken, format validation),
  `update` description-only, assign validation (undefined tag, unknown
  server, full-replacement semantics), delete reject + `force` cascade,
  corrupt-JSON tolerance on scan paths.
- `tests/mcp/test_tagging_filter.py` (filter): OR/AND matching, untagged
  servers, empty-tag inventory, stale-registry interplay (filter reflects
  refreshed inventory — uses the fake-manager pattern from
  `tests/mcp/test_registry.py`), corrupt map degrades to untagged.
- `tests/db/`: model round-trip for `McpToolTagDef` + `tool_tags` column in
  the models test; new revision applies in `test_migrations.py`.
- No changes to registry/manager/sync/inference tests — those modules are
  byte-identical after this work.

## §7 Out of Scope (follow-up tickets)

- HTTP endpoints (`/mcp/tags`, `GET /mcp/tools?tag=...`) — wrap
  `ToolTagStore`/`ToolTagFilter`
- Frontend UI (tag chips in MCP Connector, filter controls)
- Availability tiers (injected / searchable / auto-inject) — settles the
  glossary placeholder
- Context Manager tagged-tool vault builder
- Sync/manager awareness of tags; config-CRUD routes for `tool_tags`
- Tag rename (delete+create is the supported path)

## Consequences

- Two new error classes surface in any future API layer; the HTTP ticket maps
  them to 4xx.
- `tool_tags` keys are original MCP tool names (unprefixed) — same addressing
  as `ToolRegistry.call_tool`; the translator's exposed-name mapping stays
  irrelevant to tagging.
- The `mcp_tool_tag_defs` PK-as-name choice makes assignment validation a
  single SELECT; it forecloses tag display-name changes (accepted: rename is
  delete+create).
