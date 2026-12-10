# Tool Tagging UI — Design

> Branch: `feature/tool-tagging-ui` · Draft PR: [#194](https://github.com/Svagtlys/Octave/pull/194)
> Approved: 2026-12-10 (brainstorming session, maintainer sign-off per section)
> Prereq: `octave.mcp.tagging` services shipped by issue #22 ([`2026-11-30-mcp-tool-tagging-design.md`](2026-11-30-mcp-tool-tagging-design.md)); tool explorer shipped by issue #49 ([`2026-12-01-mcp-tool-explorer-design.md`](2026-12-01-mcp-tool-explorer-design.md))

## Problem & Scope

Issue #22 shipped the tagging services (`ToolTagStore` def CRUD + per-tool
assignments; `ToolTagFilter` reads) but deliberately left the HTTP and UI
surfaces as follow-ups (§Out of scope there). This ticket delivers exactly
those: **REST routes over `octave.mcp.tagging`** (tag-definition CRUD +
per-tool assign/clear) and a **tag editor/badges UI inside
`McpServerToolsView`**, so owners can annotate discovered tools with the
internal vocabulary that drives ADR 0003 availability tiers.

**Settled in brainstorming:**

| Q | Decision |
|---|---|
| Q1 Registry placement | Inside `McpServerToolsView` — a collapsible "Tag registry" section above the tool panes. No Settings card. The defs are fleet-wide, but the explorer is where tagging happens. |
| Q2 Auth posture | Owner-only writes (def CRUD + assign/clear); reads for any authenticated user. Mirrors model tags (#188) and MCP server CRUD — "reading is visibility, mutation is owner". |
| Q3 Not-running servers | Tag UI only renders with a registered inventory (running server). Stored tags survive; the API still serves/accepts them for stopped rows, but the UI's empty state stays as-is (YAGNI). |
| Q4 Fleet filter | `GET /api/mcp/tools?tag=` stays out of scope — a later ticket wraps `ToolTagFilter.tools_by_tag`. This ticket ships only what the UI needs. |
| Approach | A: new `routes/mcp_tags.py`; tags ride a dedicated per-server map endpoint. Rejected B (fold tags into `McpServerToolsResponse` — couples the shipped #49 read path to tag storage) and C (whole-server map PUT — last-writer-wins races across tools). |

## §1 Data Model & Store Change

No schema changes — `mcp_tool_tag_defs` and `mcp_servers.tool_tags` exist
(issue #22). One **additive** store change in
`backend/src/octave/mcp/tagging.py`:

```python
async def tag_map_for(self, server_id: str) -> dict[str, frozenset[str]]:
    """One server's stored {tool_name: tags}, tolerantly parsed. Unknown
    server id -> McpConfigError. Registry-agnostic: serves stopped servers'
    stored tags."""
```

Rationale: `all_tag_maps()` reads every row; the per-server route shouldn't.
Keeping the parse inside the store preserves the single corrupt-JSON
degradation point (`_parse_tag_map` + logged warning, never raises).

Isolation posture (spec #22 D6) holds unchanged: `ToolRegistry`, `ToolInfo`,
`McpConfigStore`, `FleetSynchronizer` untouched — tag writes never look like
config changes, so they never restart a server.

## §2 REST Surface — new `backend/src/octave/routes/mcp_tags.py`

`APIRouter(prefix="/mcp", tags=["mcp"])`, included in `app.py` beside
`mcp_servers_router`. Thin wrappers over `ToolTagStore`; **no
registry/manager/sync dependency** — these routes never 503 on MCP state.
Routes own commits (the established `get_db_session` posture).

| Route | Auth | Success | Failures |
|---|---|---|---|
| `GET /api/mcp/tags` | `get_current_user` | `{"tags": [{"name", "description"}]}` (name order, store passthrough) | — |
| `POST /api/mcp/tags` | `require_owner` | `201` + `{"name", "description"}` | `McpTagNameTaken` → 409; `McpTagInvalidName` → 422 (defense in depth — the request model pre-validates via `Field(pattern=TAG_NAME_PATTERN)`) |
| `PATCH /api/mcp/tags/{name}` | `require_owner` | `200` + def | absent → 404 |
| `DELETE /api/mcp/tags/{name}?force=` | `require_owner` | `204` | `McpTagInUse` → 409 body `{"error": "McpTagInUse", "detail": str(exc), "server_ids": [...]}`; absent → 404 |
| `GET /api/mcp/servers/{id}/tags` | `get_current_user` | `{"server_id", "tags": {tool_name: [tags]}}` (sorted keys/values) | unknown row → 404 |
| `PUT /api/mcp/servers/{id}/tags/{tool_name}` | `require_owner` | `200` + `{"server_id", "tool_name", "tags"}` sorted | `McpTagUndefined`/`McpTagInvalidName` → 422; unknown row → 404 |

Notes:

- **Def CRUD mirrors #188** (`routes/settings_inference.py` model-tag routes)
  1:1, including the confirm-and-force 409 body — here carrying `server_ids`
  (the `McpTagInUse` payload) instead of `model_ids`.
- **`PUT` is full replacement** (`{"tags": []}` clears), mapping exactly onto
  `assign_tags` store semantics; this subsumes a separate "clear" route.
  `unassign_tags` stays store-side only.
- `tool_name` is a path segment: MCP tool names are dot/underscore tokens
  (no `/`), URL-encoded client-side regardless.
- The GET-map route is DB-only: it serves stored tags for **any existing
  row, including stopped servers**. Q3's "tagging requires a running server"
  is a UI rule, not an API rule — the API stays inventory-agnostic, matching
  the store's declarative-tag posture (tags may precede discovery).
- Response models are explicit Pydantic classes (the redaction-boundary
  pattern); no config material is reachable from these routes by
  construction.

## §3 Frontend

### `frontend/src/lib/api/mcpTags.ts` (new)

Mirrors §2: `fetchToolTagDefs()`, `createToolTagDef(name, description?)`,
`updateToolTagDescription(name, description)`, `deleteToolTagDef(name,
force=false)`, `fetchServerToolTags(serverId)`, `assignToolTags(serverId,
toolName, tags)`. Plus `serverIdsFromError(err)` decoding the 409
confirm-and-force body (same shape as `modelIdsFromError` in
`lib/api/modelTags.ts`).

### `frontend/src/views/ToolTagRegistryEditor.tsx` (new)

Collapsible "Tag registry" section (collapsed by default — the tool panes
are the page's primary purpose) rendered by `McpServerToolsView` **only when
`registered: true`**, above the tool panes:

- Create row: name + optional description, client-side
  `^[a-z][a-z0-9_]{0,63}$` gate, inline error on violation.
- Per-def rows: `Badge` + description (or `—`), edit-in-place description
  (no rename), delete.
- Delete → 409 triggers a confirm-and-force dialog: "in use on N servers —
  delete anyway? Assignments will be removed." Force retry on confirm.
- All writes owner-gated (`disabled` for members), mirroring
  `TagRegistryEditor.tsx` from #188.

### `frontend/src/views/ToolTagEditor.tsx` (new)

Per-tool editor in the detail pane for the selected tool: assigned tags as
badges with `×` remove, plus an "Add tag…" `Select` over defined-but-not-yet-
assigned tags. Every toggle sends a **full replacement list** via
`assignToolTags` — the `ModelRow` pattern from `ModelAssignmentEditor.tsx`.
Owner-gated.

### `McpServerToolsView.tsx` (modified)

- Fetches `fetchServerToolTags` and `fetchToolTagDefs` alongside
  `fetchServerTools` on load and after Refresh-now.
- Tool-list rows render compact tag badges under the tool name (tagging
  state visible at a glance).
- Detail pane gains the `ToolTagEditor` under the schema block.
- Every tag mutation refetches the tag map (and defs when the registry
  changed) — server stays the source of truth (#188 D10 precedent). Tag
  failures render inline in their section and never blank the tool panes.
- `McpServerToolsView.module.css` grows the registry/editor/badge styles.

```mermaid
graph LR
    V[McpServerToolsView] --> A[lib/api/mcpTags.ts]
    V --> T1[ToolTagRegistryEditor]
    V --> T2[ToolTagEditor]
    T1 --> A
    T2 --> A
    A --> R[routes/mcp_tags.py]
    R --> S[ToolTagStore]
    S --> DB[(mcp_tool_tag_defs + mcp_servers.tool_tags)]
    X[routes/mcp_servers.py untouched] -.-> V
```

## §4 Error Handling

- 409-in-use → confirm-and-force dialog (registry editor).
- 422 responses are backstops only: the UI gates tag names client-side and
  offers only defined tags.
- Route-level errors reuse `describeError` ("Couldn't …"). The tag section's
  own load failure shows a retry affordance in-section; the tool panes keep
  rendering from their own successful fetch.
- `GET /servers/{id}/tags` corrupt-JSON maps degrade to untagged (store
  posture) — the UI simply shows no chips.

## §5 Testing

**Backend** — `backend/tests/routes/test_mcp_tags_routes.py`:

- Auth gates: member reads 200, member writes 403, owner writes pass.
- Def CRUD: create 201; duplicate 409; invalid name 422 (pattern gate);
  patch 200/404; delete 204, absent 404, referenced 409 carrying
  `server_ids`, `?force=true` 204 + assignments stripped.
- `GET /servers/{id}/tags`: 404 unknown row; stopped server (row only, no
  fleet entry) serves its stored map; corrupt map degrades to `{}`.
- `PUT .../tags/{tool}`: assign 200 sorted echo; `{"tags": []}` clears
  (key absent on next GET); undefined tag 422; invalid name 422; unknown
  server 404.
- Store unit test for `tag_map_for` (round-trip, unknown id raises, corrupt
  map tolerant) appended to `backend/tests/mcp/test_tagging.py`.

**Frontend** — vitest + Testing Library:

- `lib/api/mcpTags.test.ts` — contract tests against the fetch stubs
  (paths, verbs, bodies, `serverIdsFromError`).
- `views/McpServerToolsView.test.tsx` (new) — badges render in list rows;
  registry create (client-gate rejects bad name) / description edit /
  delete→409→confirm-force; chip add/remove sends full-replacement PUT;
  member sees disabled controls; tag UI absent when `registered: false`.

## §6 Out of Scope (follow-up tickets)

- Fleet-wide `GET /api/mcp/tools?tag=` filter (`ToolTagFilter.tools_by_tag`).
- Tag rename (delete+create remains the supported path).
- Settings-page tag registry card.
- Tagging UI for not-running servers (API already supports it).
- Context Manager tagged-tool vault builder; availability-tier changes.

## Consequences

- Two UI components + one API module + one route module: all thin wrappers
  over shipped services; the store gains exactly one read method.
- The registry is fleet-wide while edited from a per-server page — accepted
  (Q1): editing context is where tags get used; the editor labels defs as
  shared vocabulary.
- `PUT .../tags/{tool_name}` full-replacement means concurrent editors of
  the *same tool* last-writer-wins; different tools never collide (per-key
  map merge in the store).
