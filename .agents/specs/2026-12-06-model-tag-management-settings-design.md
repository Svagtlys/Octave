# Model Tag Management — Settings UI — Design (Issue #188)

> Branch: `feature/model-tag-management-settings` · Draft PR: [#190](https://github.com/Svagtlys/Octave/pull/190)
> Approved: 2026-12-06 (brainstorming session, maintainer sign-off per section)
> Depends on: [2026-12-03 Model Tagging System design](2026-12-03-model-tagging-system-design.md) (#14 — ships `ModelTagStore`, whose §9 deferred exactly this ticket's HTTP + UI surface)

## Problem & Scope

`ModelTagStore` (issue #14) ships the full tag-registry backend — def CRUD, per-model
assignments, the `tag_lookup` seam — but **no HTTP endpoints and no UI exist**. Tags can
only be created programmatically, so the agent page's model-tag dropdown (#187) renders
empty and model selection by capability tag is unusable end-to-end.

**In scope:**

- Tag endpoints on `routes/settings_inference.py`: `GET /settings/inference/tags`,
  `POST /tags`, `PATCH /tags/{name}` (description-only), `DELETE /tags/{name}` with
  `?force=`, `PUT /tags/assignments/{model_id}`.
- Frontend API client `lib/api/modelTags.ts`.
- `ModelTagsCard` in Settings: registry CRUD (create / edit description / delete with
  confirm-and-force) + per-model tag assignment over the engine-reported model list.
- Owner-only writes, consistent with the #57/#187 precedent; reads for any authenticated
  user (the #187 dropdown consumes `GET /tags`).
- Tests: backend route tests (extend `test_inference_settings_routes.py`) + vitest
  (client + card).

**Out of scope:**

- **Tag rename.** The issue body says "create/rename/delete", but the store's
  `update_tag_def` is description-only by design (#14 D2: "no rename in v1 — delete +
  create is the supported path"), and the MCP tool-tag registry (#22) made the identical
  choice. Maintainer decision for #188: **honor the posture — no rename affordance at
  all**; the UI offers description-edit + delete. The issue wording should be updated at
  PR time to "create/edit-description/delete".
- Surfacing orphaned tags (tags on models the engine no longer reports) — see D3.
- Wiring #187's dropdown: no code change; the endpoint contract populates it. Verify
  against the merged #187 client during implementation.
- Store changes of any kind (`octave/inference/tagging.py` stays byte-identical).

## Decisions

| # | Decision | Choice |
|---|----------|--------|
| D1 | Rename | **None.** Description-edit + delete only; consistent with #14 D2 / #22. Explicit deviation from the issue's "rename" wording, recorded above |
| D2 | HTTP architecture | **Approach A — thin routes on the existing `settings_inference.py` router** wrapping `ModelTagStore` 1:1; errors mapped at the route boundary (the file's established posture); routes own commits; zero store changes |
| D3 | Model list source | **Engine models only** — assignment rows come from the existing `GET /settings/inference/models` (live adapter). Tags on removed models stay in the stored map (declarative posture, #14 §3) and keep resolving for agent bindings, but are not surfaced for editing |
| D4 | Delete semantics | **Confirm-and-force**: UI deletes without `force`; on `409` (body carries `model_ids`) it shows "Assigned on N models — delete anyway?" and re-sends `?force=true` on confirm |
| D5 | GET /tags shape | `{tags: [{name, description}], assignments: {model_id: [tag, …]}, config_saved: bool}` — one call serves the Settings card and #187's dropdown. Readable by **any authenticated user** (the dropdown serves members; writes stay owner-only) |
| D6 | Env-only config | `config_saved: false` in the GET response; assignment writes fail `409 ModelTagConfigMissing` (the store refuses to auto-create the config row — #14 §2). UI shows "Save your inference engine config first" instead of assignment rows |
| D7 | UI placement | **New `ModelTagsCard`** as a third card in `SettingsView`, below Inference Engine and MCP Global — self-contained component following the `McpSettingsCard` pattern |
| D8 | Assignment write | `PUT /tags/assignments/{model_id}` = **full replacement** (store `assign_tags` semantics; empty list clears). Model ids not validated against live discovery (#14 declarative posture) |
| D9 | Validation layering | Request models carry `Field(pattern=MODEL_TAG_NAME_PATTERN)` so bad names fail FastAPI `422` before the store; the store's own checks stay (defense in depth, and it's the shared surface) |
| D10 | Frontend state | No optimistic writes — the server response is truth; each mutation updates local state from the response (SettingsView / #184 modal precedent) |

## §1 HTTP Surface — `routes/settings_inference.py`

All endpoints under the existing `/settings/inference` prefix. Routes construct
`ModelTagStore(session)` and own the commit; `AdapterError` subclass mapping stays local
to this module (no global handler — it would affect non-tag routes).

| Endpoint | Authz | Success | Errors |
|---|---|---|---|
| `GET /tags` | `get_current_user` | `200` D5 shape | — (read paths never raise: missing config → `assignments: {}`, `config_saved: false`) |
| `POST /tags` (`status_code=201`) | `require_owner` | `201 {name, description}` | `ModelTagInvalidName` → 422 · `ModelTagNameTaken` → 409 |
| `PATCH /tags/{name}` | `require_owner` | `200 {name, description}` | `ModelTagInvalidName` → 422 · absent → 404 |
| `DELETE /tags/{name}?force=false` | `require_owner` | `204` | `ModelTagInUse` → 409 structured body · absent → 404 |
| `PUT /tags/assignments/{model_id}` | `require_owner` | `200 {model_id, tags}` | `ModelTagInvalidName`/`ModelTagUndefined` → 422 · `ModelTagConfigMissing` → 409 |

### §1.1 Response & request shapes

```json
// GET /settings/inference/tags
{
  "tags": [{"name": "thinking", "description": "Multi-step reasoning"}],
  "assignments": {"llama-3.1-70b": ["thinking"]},
  "config_saved": true
}

// POST /settings/inference/tags  {"name": "coding", "description": null}
// PATCH /settings/inference/tags/coding  {"description": "Code generation & review"}
// PUT /settings/inference/tags/assignments/llama-3.1-70b  {"tags": ["thinking", "coding"]}
```

Path/query params: `{name}` and `{model_id}` are plain strings (model ids may contain
`/`-free dots/colons; provider ids with slashes are out of scope — engine-reported ids
in this deployment don't contain them). `force` is a boolean query param, default `false`.

### §1.2 Error surface

| Failure | HTTP | Detail shape |
|---|---|---|
| Tag name fails `^[a-z][a-z0-9_]{0,63}$` (body-level) | 422 | FastAPI validation |
| `ModelTagInvalidName` (store-level) | 422 | string |
| `ModelTagUndefined` | 422 | string listing offenders |
| `ModelTagNameTaken` | 409 | string |
| `ModelTagInUse` | 409 | `{"error": "ModelTagInUse", "detail": "…assigned on models: …", "model_ids": ["…"]}` |
| `ModelTagConfigMissing` | 409 | string ("save inference config before assigning tags") |
| Unknown tag name (PATCH/DELETE) | 404 | string |
| Authenticated member (any write) | 403 | existing auth-deps behavior |

The `ModelTagInUse` 409 uses a **dict detail** so the UI can read `model_ids` for the
confirm dialog (D4). Other errors keep plain-string details.

```mermaid
graph LR
    UI[ModelTagsCard] -->|GET POST PATCH DELETE| TAGS[settings_inference tag routes]
    UI -->|PUT assignments| ASSIGN[PUT tags/assignments model_id]
    UI -->|GET models| MODELS[existing models endpoint]
    DROP[#187 agent dropdown] -->|GET tags| TAGS
    TAGS --> STORE[ModelTagStore unchanged]
    ASSIGN --> STORE
    STORE --> DEFS[(model_tag_defs)]
    STORE --> MAP[(inference_config.model_tags)]
```

## §2 Frontend — API client `lib/api/modelTags.ts` (new)

Mirrors `inferenceSettings.ts` (typed interfaces over `client.ts` helpers):

```ts
export interface ModelTagDef { name: string; description: string | null }
export interface TagRegistry {
  tags: ModelTagDef[];
  assignments: Record<string, string[]>;
  config_saved: boolean;
}
fetchTagRegistry(): Promise<TagRegistry>
createTagDef(name: string, description?: string | null): Promise<ModelTagDef>
updateTagDescription(name: string, description: string | null): Promise<ModelTagDef>
deleteTagDef(name: string, force?: boolean): Promise<void>
assignModelTags(modelId: string, tags: string[]): Promise<{ model_id: string; tags: string[] }>
```

`client.ts` already exports `get`/`post`/`put`/`patch`/`deleteRequest` on this branch —
no client changes needed.

## §3 Frontend — `ModelTagsCard.tsx` (new) + `ModelTagsCard.module.css`

Self-contained card following the `McpSettingsCard` pattern; mounted in `SettingsView`
as the third `<Card>` (below Inference Engine, MCP Global). Header: **Model Tags**.

**Registry section**

- Rows: `Badge` chip (name) + description text; per-row **Edit** (inline `Input`,
  description-only — PATCH on save) and **Delete** button.
- Create row: name `Input` + optional description `Input` + Add button. Client-side
  pre-validation against `^[a-z][a-z0-9_]{0,63}$` with inline error (mirrors #184 D7);
  server 409/422 also surface inline.
- Empty registry: "No tags yet — agents can't bind by capability until you create one."

**Assignment section**

- **Fetch models** button → `fetchInferenceModels()` (engine-only list, D3), disabled
  while dirty-config or non-owner (same gating as the inference card's fetch).
- Each model row: model id + `Badge` chips of assigned tags (from `assignments` map)
  + `Combobox` of defined tag names to add. Chip × removes. Each toggle sends
  `PUT /tags/assignments/{model_id}` with the **full replacement list** (D8); response
  updates the row (D10).
- `config_saved === false`: section replaced by "Save your inference engine config
  first" note (D6).
- Engine unreachable on fetch: inline `role="alert"`; registry CRUD stays usable.

**Delete flow (D4):** DELETE → `409` → confirm UI ("Assigned on N models — delete
anyway? Assignments are removed.") → re-DELETE `force=true` → row removed.

**Owner gating:** all write controls disabled for non-owners (`useAuth` role, same
pattern as `SettingsView`'s fetch-models gating). Registry list remains visible.

**Errors:** `ApiError.status`-driven inline messages; 409-delete → confirm flow; 422 →
message under the offending input.

## §4 Testing

**Backend — `backend/tests/routes/test_inference_settings_routes.py`** (extend; same
`app_and_factory` fixture):

- `GET /tags`: empty registry → `{tags: [], assignments: {}, config_saved: false}`;
  after programmatic def + assignment → populated, `config_saved: true`; member reads OK.
- `POST /tags`: 201 + shape; member → 403; duplicate → 409; bad name → 422.
- `PATCH /tags/{name}`: description updates; unknown → 404; member → 403.
- `DELETE /tags/{name}`: 204; unknown → 404; in-use → 409 with `model_ids` in body;
  `?force=true` strips assignments and deletes.
- `PUT /tags/assignments/{model_id}`: happy path; full replacement; empty list clears;
  undefined tag → 422; no saved config → 409; member → 403.
- `octave/inference/tagging.py` untouched → `tests/inference/test_tagging.py` unchanged.

**Frontend — vitest:**

- `frontend/tests/modelTags.test.ts`: each client function → correct URL/method/payload
  (fetch-mock pattern from `inferenceSettings.test.ts`).
- `frontend/tests/views/ModelTagsCard.test.tsx`: renders registry rows; create rejects
  invalid name client-side (no fetch); valid create POSTs and appends row; description
  edit PATCHes; delete 409 → confirm → force retry; assignment toggle PUTs the full
  replacement list; `config_saved: false` hides assignments; non-owner sees disabled
  write controls.

## Consequences

- `GET /settings/inference/tags` becomes the **contract** for #187's dropdown; its shape
  must match the merged #187 client — implementation starts by checking that client and
  pinning this shape to it (fallback: the D5 shape as designed).
- The singleton config row now has a third writer surface (tags via HTTP), still
  disjoint columns; routes own commits per convention.
- The issue's "rename" criterion is intentionally unmet (D1); update the issue text when
  the PR is ready.
- Orphaned assignments are invisible-but-live (D3): agent bindings keep resolving against
  them; a future "show all tagged models" affordance can read the `assignments` map
  without an endpoint change.
- First tag-registry UI in the project; when MCP tool tags get their UI, this card is
  the template (same store shape, same confirm-and-force delete, same no-rename posture).
