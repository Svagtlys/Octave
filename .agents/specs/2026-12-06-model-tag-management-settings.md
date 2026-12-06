# Model Tag Management — Settings UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the HTTP endpoints and a Settings card that let owners create/edit-description/delete model capability tags and assign them to engine-reported models, populating the agent-page model-tag dropdown.

**Architecture:** Five thin routes on the existing `routes/settings_inference.py` wrapping the unchanged `ModelTagStore` 1:1 (routes own commits; `AdapterError` subclasses mapped at the boundary to 422/409/404). Frontend: a `modelTags.ts` API client plus a self-contained `ModelTagsCard` (container) that renders a `TagRegistryEditor` and a `ModelAssignmentEditor`, mounted as a third card in `SettingsView`. No store, schema, or migration changes.

**Tech Stack:** Python 3 / FastAPI / SQLAlchemy async / pytest-asyncio / httpx ASGI (backend); React 19 / TypeScript / Vite / vitest / @testing-library (frontend).

**Spec:** [`.agents/specs/2026-12-06-model-tag-management-settings-design.md`](./2026-12-06-model-tag-management-settings-design.md)

**Branch:** `feature/model-tag-management-settings` · **Draft PR:** [#190](https://github.com/Svagtlys/Octave/pull/190) · **Issue:** [#188](https://github.com/Svagtlys/Octave/issues/188)

---

## Conventions (read before starting)

- **Backend commands** run from `backend/`: lint `uv run ruff check .`, types `uv run mypy src`, tests `uv run pytest`.
- **Frontend commands** run from `frontend/`: lint `npm run lint`, format check `npm run format:check`, tests `npm test`, build `npm run build`.
- **The store is frozen.** `octave/inference/tagging.py` and its tests must stay byte-identical. Read its surface before wiring:
  - `ModelTagStore(session)` — never commits; routes commit.
  - `create_tag_def(*, name, description=None) -> ModelTagDef`
  - `list_tag_defs() -> list[ModelTagDef]` (name order)
  - `update_tag_def(name, *, description) -> ModelTagDef | None` (`None` = absent; description-only)
  - `delete_tag_def(name, *, force=False) -> bool` (`False` = absent)
  - `assign_tags(*, model_id, tags) -> None` (full replacement; empty clears)
  - `tags_for(*, model_id) -> frozenset[str]`
  - `models_by_tag(*tags) -> list[str]` (no args = every tagged model, sorted)
- **Errors** in `octave.inference.errors`, all subclass `AdapterError`: `ModelTagInvalidName`, `ModelTagNameTaken`, `ModelTagUndefined`, `ModelTagInUse` (carries `.model_ids: tuple[str, ...]`), `ModelTagConfigMissing`.
- **Tag-name regex** `^[a-z][a-z0-9_]{0,63}$` — exported as `MODEL_TAG_NAME_PATTERN` from `octave.inference.tagging`.
- **Authz:** reads `get_current_user`; every write `require_owner` (both already imported in `routes/settings_inference.py`).
- **Commit messages:** conventional, scoped, suffixed `(issue #188)`.

---

## Task 0: Commit the design doc

The design doc was authored in architect mode (which cannot run git). Commit it first so the PR carries spec + plan + code.

- [ ] **Step 1: Stage and commit the design doc**

```bash
git add .agents/specs/2026-12-06-model-tag-management-settings-design.md
git commit -m "docs(specs): model tag management settings design (issue #188)"
```

- [ ] **Step 2: Commit this plan**

```bash
git add .agents/specs/2026-12-06-model-tag-management-settings.md
git commit -m "docs(specs): model tag management settings implementation plan (issue #188)"
```

---

## Task 1: Backend — `GET /settings/inference/tags` (read surface)

**Files:**
- Modify: `backend/src/octave/routes/settings_inference.py` (add imports, response models, `_assignments_map` helper, `get_model_tags` route)
- Test: `backend/tests/routes/test_inference_settings_routes.py` (append section + seed helpers)

- [ ] **Step 1: Write the failing tests**

Append to the end of `backend/tests/routes/test_inference_settings_routes.py`:

```python
# -- model tags (issue #188) --------------------------------------------------

from octave.inference.config_store import InferenceConfigStore  # noqa: E402
from octave.inference.tagging import ModelTagStore  # noqa: E402


async def _seed_config(factory) -> None:
    async with factory() as session:
        await InferenceConfigStore(session).upsert(
            adapter="openai",
            base_url="http://ollama:11434/v1",
            default_model="llama3.1",
            api_key=None,
            clear_api_key=False,
        )
        await session.commit()


async def _seed_tag(factory, name: str, description: str | None = None) -> None:
    async with factory() as session:
        await ModelTagStore(session).create_tag_def(name=name, description=description)
        await session.commit()


async def _seed_assignment(factory, model_id: str, tags: list[str]) -> None:
    async with factory() as session:
        await ModelTagStore(session).assign_tags(model_id=model_id, tags=tags)
        await session.commit()


async def test_tags_get_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/settings/inference/tags")).status_code == 401


async def test_tags_get_empty_registry(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/tags")
    assert response.status_code == 200
    assert response.json() == {"tags": [], "assignments": {}, "config_saved": False}


async def test_tags_get_populated(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding", "Code generation")
    await _seed_tag(factory, "thinking")
    await _seed_assignment(factory, "llama3.1", ["coding", "thinking"])
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/tags")
    assert response.status_code == 200
    body = response.json()
    assert body["config_saved"] is True
    assert body["tags"] == [
        {"name": "coding", "description": "Code generation"},
        {"name": "thinking", "description": None},
    ]
    assert body["assignments"] == {"llama3.1": ["coding", "thinking"]}


async def test_tags_get_member_can_read(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        assert (await client.get("/api/settings/inference/tags")).status_code == 200
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -k tags_get -v`
Expected: FAIL — 404 responses (route not defined) / import errors.

- [ ] **Step 3: Write the implementation**

In `backend/src/octave/routes/settings_inference.py`, extend the imports. Replace:

```python
from pydantic import BaseModel, HttpUrl
```

with:

```python
from pydantic import BaseModel, Field, HttpUrl
```

Add below the existing `from octave.inference.registry import default_registry` line:

```python
from octave.inference.errors import (
    ModelTagConfigMissing,
    ModelTagInUse,
    ModelTagInvalidName,
    ModelTagNameTaken,
    ModelTagUndefined,
)
from octave.inference.tagging import MODEL_TAG_NAME_PATTERN, ModelTagStore
```

Append the response models and the GET route to the end of the file:

```python
# -- model tags (issue #188) --------------------------------------------------


class ModelTagDefResponse(BaseModel):
    name: str
    description: str | None


class TagRegistryResponse(BaseModel):
    tags: list[ModelTagDefResponse]
    assignments: dict[str, list[str]]
    config_saved: bool


async def _assignments_map(store: ModelTagStore) -> dict[str, list[str]]:
    """Stored ``{model_id: [tags]}`` map, read via the store's public surface."""
    result: dict[str, list[str]] = {}
    for model_id in await store.models_by_tag():
        result[model_id] = sorted(await store.tags_for(model_id=model_id))
    return result


@router.get("/tags")
async def get_model_tags(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> TagRegistryResponse:
    """Tag registry + stored assignment map + whether a config row exists.

    Read paths never raise: a missing config yields an empty assignment map and
    ``config_saved: false`` (writes need a saved config — spec #14 §2)."""
    store = ModelTagStore(session)
    defs = await store.list_tag_defs()
    assignments = await _assignments_map(store)
    config_saved = await InferenceConfigStore(session).get() is not None
    return TagRegistryResponse(
        tags=[
            ModelTagDefResponse(name=d.name, description=d.description) for d in defs
        ],
        assignments=assignments,
        config_saved=config_saved,
    )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -k tags_get -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Lint + types**

Run: `uv run ruff check . && uv run mypy src`
Expected: no errors.

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/routes/settings_inference.py backend/tests/routes/test_inference_settings_routes.py
git commit -m "feat(inference): GET /settings/inference/tags registry endpoint (issue #188)"
```

---

## Task 2: Backend — `POST /settings/inference/tags` (create)

**Files:**
- Modify: `backend/src/octave/routes/settings_inference.py` (add `CreateTagRequest`, `create_model_tag`)
- Test: `backend/tests/routes/test_inference_settings_routes.py` (append)

- [ ] **Step 1: Write the failing tests**

```python
async def test_tags_create_owner(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/settings/inference/tags",
            json={"name": "coding", "description": "Code generation"},
        )
    assert response.status_code == 201
    assert response.json() == {"name": "coding", "description": "Code generation"}


async def test_tags_create_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.post(
            "/api/settings/inference/tags", json={"name": "coding"}
        )
    assert response.status_code == 403


async def test_tags_create_duplicate_is_409(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/settings/inference/tags", json={"name": "coding"}
        )
    assert response.status_code == 409


async def test_tags_create_bad_name_is_422(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.post(
            "/api/settings/inference/tags", json={"name": "Bad Name!"}
        )
    assert response.status_code == 422
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -k tags_create -v`
Expected: FAIL — 404/405 (route not defined).

- [ ] **Step 3: Write the implementation**

Append to `backend/src/octave/routes/settings_inference.py`:

```python
class CreateTagRequest(BaseModel):
    name: str = Field(pattern=MODEL_TAG_NAME_PATTERN)
    description: str | None = None


@router.post("/tags", status_code=201)
async def create_model_tag(
    body: CreateTagRequest,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> ModelTagDefResponse:
    """Register one tag. Name pattern enforced by the request model (422 before
    the store); duplicate name is a 409."""
    try:
        row = await ModelTagStore(session).create_tag_def(
            name=body.name, description=body.description
        )
    except ModelTagNameTaken as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ModelTagInvalidName as exc:  # defence in depth; pattern pre-validates
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await session.commit()
    return ModelTagDefResponse(name=row.name, description=row.description)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -k tags_create -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Lint + types**

Run: `uv run ruff check . && uv run mypy src`
Expected: no errors.

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/routes/settings_inference.py backend/tests/routes/test_inference_settings_routes.py
git commit -m "feat(inference): POST /settings/inference/tags create endpoint (issue #188)"
```

---

## Task 3: Backend — `PATCH /settings/inference/tags/{name}` (description only)

**Files:**
- Modify: `backend/src/octave/routes/settings_inference.py` (add `UpdateTagRequest`, `update_model_tag`)
- Test: `backend/tests/routes/test_inference_settings_routes.py` (append)

- [ ] **Step 1: Write the failing tests**

```python
async def test_tags_update_description(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding", "old")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch(
            "/api/settings/inference/tags/coding",
            json={"description": "new guidance"},
        )
    assert response.status_code == 200
    assert response.json() == {"name": "coding", "description": "new guidance"}


async def test_tags_update_unknown_is_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch(
            "/api/settings/inference/tags/nope", json={"description": "x"}
        )
    assert response.status_code == 404


async def test_tags_update_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding")
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.patch(
            "/api/settings/inference/tags/coding", json={"description": "x"}
        )
    assert response.status_code == 403
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -k tags_update -v`
Expected: FAIL — 404/405 (route not defined).

- [ ] **Step 3: Write the implementation**

Append to `backend/src/octave/routes/settings_inference.py`:

```python
class UpdateTagRequest(BaseModel):
    description: str | None = None


@router.patch("/tags/{name}")
async def update_model_tag(
    name: str,
    body: UpdateTagRequest,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> ModelTagDefResponse:
    """Description-only edit (no rename — spec #14 D2). Absent name → 404."""
    row = await ModelTagStore(session).update_tag_def(name, description=body.description)
    if row is None:
        raise HTTPException(status_code=404, detail="model tag not found")
    await session.commit()
    return ModelTagDefResponse(name=row.name, description=row.description)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -k tags_update -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Lint + types**

Run: `uv run ruff check . && uv run mypy src`
Expected: no errors.

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/routes/settings_inference.py backend/tests/routes/test_inference_settings_routes.py
git commit -m "feat(inference): PATCH /settings/inference/tags description endpoint (issue #188)"
```

---

## Task 4: Backend — `DELETE /settings/inference/tags/{name}` (force + 409 in-use)

**Files:**
- Modify: `backend/src/octave/routes/settings_inference.py` (add `delete_model_tag`)
- Test: `backend/tests/routes/test_inference_settings_routes.py` (append)

- [ ] **Step 1: Write the failing tests**

```python
async def test_tags_delete_owner(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.delete("/api/settings/inference/tags/coding")
    assert response.status_code == 204


async def test_tags_delete_unknown_is_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.delete("/api/settings/inference/tags/nope")
    assert response.status_code == 404


async def test_tags_delete_in_use_is_409_with_model_ids(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding")
    await _seed_assignment(factory, "llama3.1", ["coding"])
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.delete("/api/settings/inference/tags/coding")
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["error"] == "ModelTagInUse"
    assert detail["model_ids"] == ["llama3.1"]


async def test_tags_delete_force_strips_assignments(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding")
    await _seed_assignment(factory, "llama3.1", ["coding"])
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.delete(
            "/api/settings/inference/tags/coding", params={"force": True}
        )
        assert response.status_code == 204
        after = await client.get("/api/settings/inference/tags")
    assert after.json()["tags"] == []
    assert after.json()["assignments"] == {}


async def test_tags_delete_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding")
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.delete("/api/settings/inference/tags/coding")
    assert response.status_code == 403
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -k tags_delete -v`
Expected: FAIL — 405/404 (route not defined).

- [ ] **Step 3: Write the implementation**

Append to `backend/src/octave/routes/settings_inference.py`:

```python
@router.delete("/tags/{name}", status_code=204)
async def delete_model_tag(
    name: str,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
    force: bool = False,
) -> None:
    """Delete a definition. Referenced + no force → 409 with the offending
    ``model_ids`` (confirm-and-force flow, spec D4). Absent name → 404.

    ``force`` is a query param (declared last so the dependency params keep
    Python's non-default-before-default ordering)."""
    try:
        deleted = await ModelTagStore(session).delete_tag_def(name, force=force)
    except ModelTagInUse as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "ModelTagInUse",
                "detail": str(exc),
                "model_ids": list(exc.model_ids),
            },
        ) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="model tag not found")
    await session.commit()
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -k tags_delete -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Lint + types**

Run: `uv run ruff check . && uv run mypy src`
Expected: no errors.

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/routes/settings_inference.py backend/tests/routes/test_inference_settings_routes.py
git commit -m "feat(inference): DELETE /settings/inference/tags with force flow (issue #188)"
```

---

## Task 5: Backend — `PUT /settings/inference/tags/assignments/{model_id}`

**Files:**
- Modify: `backend/src/octave/routes/settings_inference.py` (add `AssignTagsRequest`, `AssignTagsResponse`, `put_model_tag_assignments`)
- Test: `backend/tests/routes/test_inference_settings_routes.py` (append)

- [ ] **Step 1: Write the failing tests**

```python
async def test_tags_assign_owner(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding")
    await _seed_tag(factory, "thinking")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["coding", "thinking"]},
        )
    assert response.status_code == 200
    assert response.json() == {"model_id": "llama3.1", "tags": ["coding", "thinking"]}


async def test_tags_assign_full_replacement_then_clear(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding")
    await _seed_tag(factory, "thinking")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["coding", "thinking"]},
        )
        replaced = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["thinking"]},
        )
        assert replaced.json() == {"model_id": "llama3.1", "tags": ["thinking"]}
        cleared = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1", json={"tags": []}
        )
        assert cleared.json() == {"model_id": "llama3.1", "tags": []}
        after = await client.get("/api/settings/inference/tags")
    assert after.json()["assignments"] == {}


async def test_tags_assign_undefined_tag_is_422(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["ghost"]},
        )
    assert response.status_code == 422


async def test_tags_assign_without_config_is_409(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_tag(factory, "coding")
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["coding"]},
        )
    assert response.status_code == 409


async def test_tags_assign_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_config(factory)
    await _seed_tag(factory, "coding")
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.put(
            "/api/settings/inference/tags/assignments/llama3.1",
            json={"tags": ["coding"]},
        )
    assert response.status_code == 403
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -k tags_assign -v`
Expected: FAIL — 404/405 (route not defined).

- [ ] **Step 3: Write the implementation**

Append to `backend/src/octave/routes/settings_inference.py`:

```python
class AssignTagsRequest(BaseModel):
    tags: list[str] = Field(default_factory=list)


class AssignTagsResponse(BaseModel):
    model_id: str
    tags: list[str]


@router.put("/tags/assignments/{model_id}")
async def put_model_tag_assignments(
    model_id: str,
    body: AssignTagsRequest,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> AssignTagsResponse:
    """Full replacement of one model's tags (empty clears). Undefined tags →
    422; no saved config → 409 (the store refuses to auto-create the row)."""
    store = ModelTagStore(session)
    try:
        await store.assign_tags(model_id=model_id, tags=body.tags)
    except (ModelTagInvalidName, ModelTagUndefined) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ModelTagConfigMissing as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await session.commit()
    tags = sorted(await store.tags_for(model_id=model_id))
    return AssignTagsResponse(model_id=model_id, tags=tags)
```

- [ ] **Step 4: Run the full backend suite**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -v`
Expected: PASS (all tag tests + the pre-existing #57 tests).

- [ ] **Step 5: Lint + types**

Run: `uv run ruff check . && uv run mypy src`
Expected: no errors.

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/routes/settings_inference.py backend/tests/routes/test_inference_settings_routes.py
git commit -m "feat(inference): PUT /settings/inference/tags/assignments endpoint (issue #188)"
```

---

## Task 6: Frontend — `lib/api/modelTags.ts` client

**Files:**
- Create: `frontend/src/lib/api/modelTags.ts`
- Test: `frontend/tests/modelTags.test.ts`

- [ ] **Step 1: Write the failing tests**

Create `frontend/tests/modelTags.test.ts`:

```ts
// Model tag registry client (issue #188): URL/payload contract against the
// backend tag routes. deleteTagDef appends ?force=true only when asked.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  put: vi.fn(),
  deleteRequest: vi.fn(),
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      message: string,
    ) {
      super(message);
      this.name = 'ApiError';
    }
  },
}));
vi.mock('../src/lib/api/client', () => clientMocks);

import {
  fetchTagRegistry,
  createTagDef,
  updateTagDescription,
  deleteTagDef,
  assignModelTags,
  modelIdsFromError,
} from '../src/lib/api/modelTags';

beforeEach(() => vi.clearAllMocks());

describe('fetchTagRegistry', () => {
  it('GETs the tags path', async () => {
    clientMocks.get.mockResolvedValue({ tags: [], assignments: {}, config_saved: false });
    const res = await fetchTagRegistry();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/inference/tags');
    expect(res.config_saved).toBe(false);
  });
});

describe('createTagDef', () => {
  it('POSTs name + description', async () => {
    clientMocks.post.mockResolvedValue({ name: 'coding', description: null });
    await createTagDef('coding');
    expect(clientMocks.post).toHaveBeenCalledWith('/api/settings/inference/tags', {
      name: 'coding',
      description: null,
    });
  });
});

describe('updateTagDescription', () => {
  it('PATCHes the encoded tag path', async () => {
    clientMocks.patch.mockResolvedValue({ name: 'coding', description: 'x' });
    await updateTagDescription('coding', 'x');
    expect(clientMocks.patch).toHaveBeenCalledWith(
      '/api/settings/inference/tags/coding',
      { description: 'x' },
    );
  });
});

describe('deleteTagDef', () => {
  it('DELETEs without force by default', async () => {
    clientMocks.deleteRequest.mockResolvedValue({});
    await deleteTagDef('coding');
    expect(clientMocks.deleteRequest).toHaveBeenCalledWith(
      '/api/settings/inference/tags/coding',
    );
  });
  it('appends ?force=true when forced', async () => {
    clientMocks.deleteRequest.mockResolvedValue({});
    await deleteTagDef('coding', true);
    expect(clientMocks.deleteRequest).toHaveBeenCalledWith(
      '/api/settings/inference/tags/coding?force=true',
    );
  });
});

describe('assignModelTags', () => {
  it('PUTs the full tag list to the encoded model path', async () => {
    clientMocks.put.mockResolvedValue({ model_id: 'm/1', tags: ['coding'] });
    await assignModelTags('m/1', ['coding']);
    expect(clientMocks.put).toHaveBeenCalledWith(
      '/api/settings/inference/tags/assignments/m%2F1',
      { tags: ['coding'] },
    );
  });
});

describe('modelIdsFromError', () => {
  it('reads model_ids from a wrapped 409 detail', () => {
    const err = new clientMocks.ApiError(
      409,
      JSON.stringify({ detail: { error: 'ModelTagInUse', model_ids: ['a', 'b'] } }),
    );
    expect(modelIdsFromError(err)).toEqual(['a', 'b']);
  });
  it('returns [] for non-ApiError or unparsable bodies', () => {
    expect(modelIdsFromError(new Error('boom'))).toEqual([]);
    expect(modelIdsFromError(new clientMocks.ApiError(500, 'not json'))).toEqual([]);
  });
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `npm test -- modelTags`
Expected: FAIL — cannot resolve `../src/lib/api/modelTags`.

- [ ] **Step 3: Write the implementation**

Create `frontend/src/lib/api/modelTags.ts`:

```ts
// Model tag registry client (issue #188). Mirrors the backend contract in
// routes/settings_inference.py. Writes are owner-only server-side; the UI also
// gates them. modelIdsFromError decodes the confirm-and-force 409 body.
import { ApiError, deleteRequest, get, patch, post, put } from './client';

export interface ModelTagDef {
  name: string;
  description: string | null;
}

export interface TagRegistry {
  tags: ModelTagDef[];
  assignments: Record<string, string[]>;
  config_saved: boolean;
}

export interface AssignResult {
  model_id: string;
  tags: string[];
}

const BASE = '/api/settings/inference/tags';

export async function fetchTagRegistry(): Promise<TagRegistry> {
  return get<TagRegistry>(BASE);
}

export async function createTagDef(
  name: string,
  description?: string | null,
): Promise<ModelTagDef> {
  return post<ModelTagDef>(BASE, { name, description: description ?? null });
}

export async function updateTagDescription(
  name: string,
  description: string | null,
): Promise<ModelTagDef> {
  return patch<ModelTagDef>(`${BASE}/${encodeURIComponent(name)}`, { description });
}

export async function deleteTagDef(name: string, force = false): Promise<void> {
  await deleteRequest<void>(`${BASE}/${encodeURIComponent(name)}${force ? '?force=true' : ''}`);
}

export async function assignModelTags(
  modelId: string,
  tags: string[],
): Promise<AssignResult> {
  return put<AssignResult>(`${BASE}/assignments/${encodeURIComponent(modelId)}`, { tags });
}

/** Model ids carried by a tag, read from a delete-conflict (409) error body. */
export function modelIdsFromError(err: unknown): string[] {
  if (err instanceof ApiError) {
    try {
      const body = JSON.parse(err.message) as {
        detail?: { model_ids?: unknown };
      };
      const ids = body.detail?.model_ids;
      return Array.isArray(ids) ? (ids as string[]) : [];
    } catch {
      return [];
    }
  }
  return [];
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `npm test -- modelTags`
Expected: PASS (all cases).

- [ ] **Step 5: Lint + format**

Run: `npm run lint && npm run format:check`
Expected: no errors (run `npm run format` first if Prettier flags the new file).

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/api/modelTags.ts frontend/tests/modelTags.test.ts
git commit -m "feat(frontend): model tag registry API client (issue #188)"
```

---

## Task 7: Frontend — `TagRegistryEditor.tsx`

**Files:**
- Create: `frontend/src/views/TagRegistryEditor.tsx`
- Test: `frontend/tests/views/TagRegistryEditor.test.tsx`

- [ ] **Step 1: Write the failing tests**

Create `frontend/tests/views/TagRegistryEditor.test.tsx`:

```tsx
// Tag registry editor (issue #188): create with client-side regex gate,
// description-only edit, delete with confirm-and-force on 409.
import { it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const tagApi = vi.hoisted(() => ({
  createTagDef: vi.fn(),
  updateTagDescription: vi.fn(),
  deleteTagDef: vi.fn(),
  modelIdsFromError: vi.fn(),
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      message: string,
    ) {
      super(message);
      this.name = 'ApiError';
    }
  },
}));
vi.mock('../../src/lib/api/modelTags', () => tagApi);

import TagRegistryEditor from '../../src/views/TagRegistryEditor';

const TAGS = [
  { name: 'coding', description: 'Code generation' },
  { name: 'thinking', description: null },
];

beforeEach(() => {
  vi.clearAllMocks();
  tagApi.modelIdsFromError.mockReturnValue([]);
});

function renderEditor(overrides: Partial<React.ComponentProps<typeof TagRegistryEditor>> = {}) {
  const props = { tags: TAGS, isOwner: true, onChanged: vi.fn(), ...overrides };
  render(<TagRegistryEditor {...props} />);
  return props;
}

it('renders a row per tag with its name and description', async () => {
  renderEditor();
  expect(await screen.findByText('coding')).toBeTruthy();
  expect(screen.getByText('Code generation')).toBeTruthy();
});

it('create rejects an invalid name client-side without calling the API', async () => {
  const { onChanged } = renderEditor();
  const nameInput = await screen.findByLabelText(/New tag name/i);
  await userEvent.type(nameInput, 'Bad Name!');
  await userEvent.click(screen.getByRole('button', { name: /^add$/i }));
  expect(tagApi.createTagDef).not.toHaveBeenCalled();
  expect(await screen.findByRole('alert')).toBeTruthy();
});

it('create posts a valid name and calls onChanged', async () => {
  tagApi.createTagDef.mockResolvedValue({ name: 'quick', description: null });
  const { onChanged } = renderEditor();
  await userEvent.type(await screen.findByLabelText(/New tag name/i), 'quick');
  await userEvent.click(screen.getByRole('button', { name: /^add$/i }));
  await waitFor(() => expect(tagApi.createTagDef).toHaveBeenCalledWith('quick', null));
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('description edit PATCHes the new description', async () => {
  tagApi.updateTagDescription.mockResolvedValue({ name: 'coding', description: 'updated' });
  const { onChanged } = renderEditor();
  const editButtons = await screen.findAllByRole('button', { name: /^edit$/i });
  await userEvent.click(editButtons[0]);
  // Exact label: the create field is "Description (optional)"; the inline edit
  // field is exactly "Description" (regex would match both).
  const descInput = await screen.findByLabelText('Description');
  await userEvent.clear(descInput);
  await userEvent.type(descInput, 'updated');
  await userEvent.click(screen.getByRole('button', { name: /^save$/i }));
  await waitFor(() =>
    expect(tagApi.updateTagDescription).toHaveBeenCalledWith('coding', 'updated'),
  );
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('delete shows a confirm dialog on 409 and force-deletes on confirm', async () => {
  const conflict = new tagApi.ApiError(409, 'in use');
  tagApi.deleteTagDef.mockRejectedValueOnce(conflict);
  tagApi.modelIdsFromError.mockReturnValue(['llama3.1']);
  tagApi.deleteTagDef.mockResolvedValueOnce(undefined);
  const { onChanged } = renderEditor();
  const deleteButtons = await screen.findAllByRole('button', { name: /^delete$/i });
  await userEvent.click(deleteButtons[0]);
  expect(await screen.findByText(/in use by 1 model/i)).toBeTruthy();
  await userEvent.click(screen.getByRole('button', { name: /delete anyway/i }));
  await waitFor(() => expect(tagApi.deleteTagDef).toHaveBeenCalledWith('coding', true));
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('non-owner sees disabled write controls', async () => {
  renderEditor({ isOwner: false });
  await screen.findByText('coding');
  const add = screen.getByRole('button', { name: /^add$/i }) as HTMLButtonElement;
  expect(add.disabled).toBe(true);
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `npm test -- TagRegistryEditor`
Expected: FAIL — cannot resolve `../../src/views/TagRegistryEditor`.

- [ ] **Step 3: Write the implementation**

Create `frontend/src/views/TagRegistryEditor.tsx`:

```tsx
// Tag-definition registry editor (issue #188). Creates tags (client-side name
// gate), edits descriptions only (no rename — spec #14 D2), and deletes with a
// confirm-and-force flow on 409. All writes owner-gated; onChanged refetches.
import { useState } from 'react';
import { Badge, Button, Field, Input } from '../components/ui';
import {
  createTagDef,
  deleteTagDef,
  modelIdsFromError,
  updateTagDescription,
  type ModelTagDef,
} from '../lib/api/modelTags';
import styles from './ModelTagsCard.module.css';

const NAME_PATTERN = /^[a-z][a-z0-9_]{0,63}$/;

interface Props {
  tags: ModelTagDef[];
  isOwner: boolean;
  onChanged: () => void;
}

export default function TagRegistryEditor({ tags, isOwner, onChanged }: Props) {
  const [newName, setNewName] = useState('');
  const [newDescription, setNewDescription] = useState('');
  const [createError, setCreateError] = useState<string | null>(null);

  const [editingName, setEditingName] = useState<string | null>(null);
  const [editDescription, setEditDescription] = useState('');

  const [pendingDelete, setPendingDelete] = useState<{ name: string; modelIds: string[] } | null>(
    null,
  );

  const onCreate = async () => {
    const name = newName.trim();
    if (!NAME_PATTERN.test(name)) {
      setCreateError('Lowercase letters, digits and underscores; start with a letter.');
      return;
    }
    setCreateError(null);
    const description = newDescription.trim() === '' ? null : newDescription.trim();
    await createTagDef(name, description);
    setNewName('');
    setNewDescription('');
    onChanged();
  };

  const startEdit = (tag: ModelTagDef) => {
    setEditingName(tag.name);
    setEditDescription(tag.description ?? '');
  };

  const onSaveDescription = async (name: string) => {
    await updateTagDescription(name, editDescription.trim() === '' ? null : editDescription.trim());
    setEditingName(null);
    onChanged();
  };

  const onDelete = async (name: string, force: boolean) => {
    try {
      await deleteTagDef(name, force);
      setPendingDelete(null);
      onChanged();
    } catch (err) {
      const ids = modelIdsFromError(err);
      if (ids.length > 0 || (err as { status?: number }).status === 409) {
        setPendingDelete({ name, modelIds: ids });
      }
    }
  };

  return (
    <div className={styles.registry}>
      <div className={styles.createRow}>
        <Field htmlFor="tag-new-name" label="New tag name">
          <Input
            id="tag-new-name"
            value={newName}
            disabled={!isOwner}
            invalid={createError !== null}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="e.g. coding"
          />
        </Field>
        <Field htmlFor="tag-new-description" label="Description (optional)">
          <Input
            id="tag-new-description"
            value={newDescription}
            disabled={!isOwner}
            onChange={(e) => setNewDescription(e.target.value)}
          />
        </Field>
        <Button onClick={() => void onCreate()} disabled={!isOwner}>
          Add
        </Button>
      </div>
      {createError !== null && (
        <p className={styles.errorText} role="alert">
          {createError}
        </p>
      )}

      {tags.length === 0 && <p className={styles.status}>No tags yet.</p>}

      <ul className={styles.tagList}>
        {tags.map((tag) => (
          <li key={tag.name} className={styles.tagRow}>
            <Badge tone="accent">{tag.name}</Badge>
            {editingName === tag.name ? (
              <span className={styles.editGroup}>
                <label className={styles.srOnly} htmlFor={`tag-desc-${tag.name}`}>
                  Description
                </label>
                <Input
                  id={`tag-desc-${tag.name}`}
                  value={editDescription}
                  disabled={!isOwner}
                  onChange={(e) => setEditDescription(e.target.value)}
                />
                <Button size="sm" onClick={() => void onSaveDescription(tag.name)} disabled={!isOwner}>
                  Save
                </Button>
                <Button variant="ghost" size="sm" onClick={() => setEditingName(null)}>
                  Cancel
                </Button>
              </span>
            ) : (
              <span className={styles.tagMeta}>
                <span className={styles.tagDescription}>{tag.description ?? '—'}</span>
                <Button variant="secondary" size="sm" onClick={() => startEdit(tag)} disabled={!isOwner}>
                  Edit
                </Button>
                <Button variant="ghost" size="sm" onClick={() => void onDelete(tag.name, false)} disabled={!isOwner}>
                  Delete
                </Button>
              </span>
            )}
          </li>
        ))}
      </ul>

      {pendingDelete !== null && (
        <div className={styles.confirm} role="alertdialog" aria-label="Confirm delete">
          <p>
            {`"${pendingDelete.name}" is in use by ${pendingDelete.modelIds.length} model${
              pendingDelete.modelIds.length === 1 ? '' : 's'
            }. Delete anyway? Assignments will be removed.`}
          </p>
          <Button variant="ghost" size="sm" onClick={() => void onDelete(pendingDelete.name, true)}>
            Delete anyway
          </Button>
          <Button variant="secondary" size="sm" onClick={() => setPendingDelete(null)}>
            Cancel
          </Button>
        </div>
      )}
    </div>
  );
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `npm test -- TagRegistryEditor`
Expected: PASS (6 cases).

- [ ] **Step 5: Lint + format**

Run: `npm run lint && npm run format:check`
Expected: no errors (run `npm run format` first if needed).

- [ ] **Step 6: Commit**

```bash
git add frontend/src/views/TagRegistryEditor.tsx frontend/tests/views/TagRegistryEditor.test.tsx
git commit -m "feat(frontend): tag registry editor with confirm-and-force delete (issue #188)"
```

---

## Task 8: Frontend — `ModelAssignmentEditor.tsx`

**Files:**
- Create: `frontend/src/views/ModelAssignmentEditor.tsx`
- Test: `frontend/tests/views/ModelAssignmentEditor.test.tsx`

- [ ] **Step 1: Write the failing tests**

Create `frontend/tests/views/ModelAssignmentEditor.test.tsx`:

```tsx
// Model assignment editor (issue #188): fetch engine models, toggle defined
// tags per model via full-replacement PUT; config_saved=false hides the list.
import { it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const tagApi = vi.hoisted(() => ({
  assignModelTags: vi.fn(),
}));
vi.mock('../../src/lib/api/modelTags', () => tagApi);

const modelApi = vi.hoisted(() => ({
  fetchInferenceModels: vi.fn(),
}));
vi.mock('../../src/lib/api/inferenceSettings', () => modelApi);

import ModelAssignmentEditor from '../../src/views/ModelAssignmentEditor';

const TAGS = [
  { name: 'coding', description: null },
  { name: 'thinking', description: null },
];

beforeEach(() => {
  vi.clearAllMocks();
  modelApi.fetchInferenceModels.mockResolvedValue([
    { id: 'llama3.1', owned_by: null },
    { id: 'qwen', owned_by: null },
  ]);
  tagApi.assignModelTags.mockResolvedValue({ model_id: 'llama3.1', tags: [] });
});

function renderEditor(
  overrides: Partial<React.ComponentProps<typeof ModelAssignmentEditor>> = {},
) {
  const props = {
    tags: TAGS,
    assignments: {},
    configSaved: true,
    isOwner: true,
    onChanged: vi.fn(),
    ...overrides,
  };
  render(<ModelAssignmentEditor {...props} />);
  return props;
}

it('shows a save-config note when config is not saved', async () => {
  renderEditor({ configSaved: false });
  expect(await screen.findByText(/save your inference engine config/i)).toBeTruthy();
});

it('fetches models and lists each with its assigned tags', async () => {
  renderEditor({ assignments: { 'llama3.1': ['coding'] } });
  await userEvent.click(await screen.findByRole('button', { name: /fetch models/i }));
  expect(await screen.findByText('llama3.1')).toBeTruthy();
  expect(screen.getByText('qwen')).toBeTruthy();
  // The assigned chip is present for llama3.1.
  expect(screen.getAllByText('coding').length).toBeGreaterThan(0);
});

it('adding a tag PUTs the full replacement list', async () => {
  const { onChanged } = renderEditor({ assignments: { 'llama3.1': ['coding'] } });
  await userEvent.click(await screen.findByRole('button', { name: /fetch models/i }));
  await screen.findByText('llama3.1');
  // Radix Select (role=combobox), not a native <select> — drive it with
  // trigger-click + option-click, scoped to the model's row (ui.test.tsx
  // pattern; selectOptions does not work on Radix).
  const row = screen.getByText('llama3.1').parentElement as HTMLElement;
  await userEvent.click(within(row).getByRole('combobox'));
  await userEvent.click(await within(row).findByRole('option', { name: 'thinking' }));
  await waitFor(() =>
    expect(tagApi.assignModelTags).toHaveBeenCalledWith('llama3.1', ['coding', 'thinking']),
  );
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('removing a tag PUTs the remaining list', async () => {
  const { onChanged } = renderEditor({ assignments: { 'llama3.1': ['coding', 'thinking'] } });
  await userEvent.click(await screen.findByRole('button', { name: /fetch models/i }));
  await screen.findByText('llama3.1');
  await userEvent.click(await screen.findByLabelText(/remove thinking from llama3.1/i));
  await waitFor(() =>
    expect(tagApi.assignModelTags).toHaveBeenCalledWith('llama3.1', ['coding']),
  );
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('non-owner cannot fetch or toggle', async () => {
  renderEditor({ isOwner: false });
  const fetch = (await screen.findByRole('button', {
    name: /fetch models/i,
  })) as HTMLButtonElement;
  expect(fetch.disabled).toBe(true);
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `npm test -- ModelAssignmentEditor`
Expected: FAIL — cannot resolve `../../src/views/ModelAssignmentEditor`.

- [ ] **Step 3: Write the implementation**

Create `frontend/src/views/ModelAssignmentEditor.tsx`:

```tsx
// Per-model tag assignment (issue #188). Models come from the live engine
// (engine-only posture, spec D3). Each toggle sends a full replacement list
// (spec D8). config_saved=false hides the list (spec D6). Owner-gated writes.
import { useState } from 'react';
import { Badge, Button, Select } from '../components/ui';
import { fetchInferenceModels, type ModelOption } from '../lib/api/inferenceSettings';
import { assignModelTags, type ModelTagDef } from '../lib/api/modelTags';
import styles from './ModelTagsCard.module.css';

interface Props {
  tags: ModelTagDef[];
  assignments: Record<string, string[]>;
  configSaved: boolean;
  isOwner: boolean;
  onChanged: () => void;
}

export default function ModelAssignmentEditor({
  tags,
  assignments,
  configSaved,
  isOwner,
  onChanged,
}: Props) {
  const [models, setModels] = useState<ModelOption[] | null>(null);
  const [state, setState] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle');
  const [message, setMessage] = useState<string | null>(null);

  const onFetch = async () => {
    setState('loading');
    setMessage(null);
    try {
      setModels(await fetchInferenceModels());
      setState('ready');
    } catch {
      setState('error');
      setMessage("Couldn't reach the engine.");
    }
  };

  if (!configSaved) {
    return (
      <p className={styles.status}>Save your inference engine config first to assign tags.</p>
    );
  }

  const tagNames = tags.map((t) => t.name);

  const toggle = async (modelId: string, next: string[]) => {
    await assignModelTags(modelId, next);
    onChanged();
  };

  return (
    <div className={styles.assign}>
      <Button variant="secondary" onClick={() => void onFetch()} disabled={!isOwner || state === 'loading'}>
        {state === 'loading' ? 'Fetching…' : 'Fetch models'}
      </Button>
      {message !== null && (
        <p className={styles.errorText} role="alert">
          {message}
        </p>
      )}
      {state === 'ready' && models !== null && models.length === 0 && (
        <p className={styles.status}>No models reported by the engine.</p>
      )}
      {state === 'ready' &&
        models !== null &&
        models.map((model) => (
          <ModelRow
            key={model.id}
            modelId={model.id}
            assigned={assignments[model.id] ?? []}
            allTagNames={tagNames}
            isOwner={isOwner}
            onToggle={(next) => void toggle(model.id, next)}
          />
        ))}
    </div>
  );
}

interface RowProps {
  modelId: string;
  assigned: string[];
  allTagNames: string[];
  isOwner: boolean;
  onToggle: (next: string[]) => void;
}

function ModelRow({ modelId, assigned, allTagNames, isOwner, onToggle }: RowProps) {
  const available = allTagNames.filter((t) => !assigned.includes(t));
  const [pick, setPick] = useState('');

  const onAdd = (tag: string) => {
    if (tag === '') return;
    onToggle([...assigned, tag].sort());
    setPick('');
  };

  return (
    <div className={styles.modelRow}>
      <span className={styles.modelId}>{modelId}</span>
      <span className={styles.chips}>
        {assigned.map((tag) => (
          <Badge key={tag} tone="accent">
            {tag}
            <button
              type="button"
              className={styles.chipRemove}
              aria-label={`remove ${tag} from ${modelId}`}
              disabled={!isOwner}
              onClick={() => onToggle(assigned.filter((t) => t !== tag))}
            >
              ×
            </button>
          </Badge>
        ))}
      </span>
      <label className={styles.srOnly} htmlFor={`assign-${modelId}`}>
        {`add tag to ${modelId}`}
      </label>
      <Select
        id={`assign-${modelId}`}
        value={pick}
        placeholder="Add tag…"
        disabled={!isOwner || available.length === 0}
        options={available.map((t) => ({ value: t, label: t }))}
        onValueChange={onAdd}
      />
    </div>
  );
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `npm test -- ModelAssignmentEditor`
Expected: PASS (5 cases).

- [ ] **Step 5: Lint + format**

Run: `npm run lint && npm run format:check`
Expected: no errors (run `npm run format` first if needed).

- [ ] **Step 6: Commit**

```bash
git add frontend/src/views/ModelAssignmentEditor.tsx frontend/tests/views/ModelAssignmentEditor.test.tsx
git commit -m "feat(frontend): per-model tag assignment editor (issue #188)"
```

---

## Task 9: Frontend — `ModelTagsCard.tsx` container + mount + CSS

**Files:**
- Create: `frontend/src/views/ModelTagsCard.tsx`
- Create: `frontend/src/views/ModelTagsCard.module.css`
- Modify: `frontend/src/views/SettingsView.tsx` (import + mount the card)
- Test: `frontend/tests/views/ModelTagsCard.test.tsx`
- Modify: `frontend/tests/SettingsView.test.tsx` (mock the new client so the existing suite stays green)

- [ ] **Step 1: Write the failing tests**

Create `frontend/tests/views/ModelTagsCard.test.tsx`:

```tsx
// Model Tags card container (issue #188): hydrates the registry, shows the
// save-config note, gates writes for members. Children editors are real; only
// their API modules are stubbed so nothing hits fetch.
import { it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const tagApi = vi.hoisted(() => ({
  fetchTagRegistry: vi.fn(),
  createTagDef: vi.fn(),
  updateTagDescription: vi.fn(),
  deleteTagDef: vi.fn(),
  modelIdsFromError: vi.fn(() => []),
  assignModelTags: vi.fn(),
}));
vi.mock('../../src/lib/api/modelTags', () => tagApi);

vi.mock('../../src/lib/api/inferenceSettings', () => ({
  fetchInferenceModels: vi.fn(),
}));

const authMock = vi.hoisted(() => ({ useAuth: vi.fn() }));
vi.mock('../../src/lib/auth/useAuth', () => authMock);

import ModelTagsCard from '../../src/views/ModelTagsCard';

beforeEach(() => {
  vi.clearAllMocks();
  authMock.useAuth.mockReturnValue({ user: { role: 'owner' } });
});

it('hydrates tag rows from GET', async () => {
  tagApi.fetchTagRegistry.mockResolvedValue({
    tags: [{ name: 'coding', description: 'Code generation' }],
    assignments: {},
    config_saved: true,
  });
  render(<ModelTagsCard />);
  expect(await screen.findByText('coding')).toBeTruthy();
});

it('shows the save-config note when config_saved is false', async () => {
  tagApi.fetchTagRegistry.mockResolvedValue({ tags: [], assignments: {}, config_saved: false });
  render(<ModelTagsCard />);
  expect(await screen.findByText(/save your inference engine config/i)).toBeTruthy();
});

it('member sees owner-required and disabled create control', async () => {
  authMock.useAuth.mockReturnValue({ user: { role: 'member' } });
  tagApi.fetchTagRegistry.mockResolvedValue({ tags: [], assignments: {}, config_saved: true });
  render(<ModelTagsCard />);
  const add = (await screen.findByRole('button', { name: /^add$/i })) as HTMLButtonElement;
  expect(add.disabled).toBe(true);
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `npm test -- ModelTagsCard`
Expected: FAIL — cannot resolve `../../src/views/ModelTagsCard`.

- [ ] **Step 3: Write the container**

Create `frontend/src/views/ModelTagsCard.tsx`:

```tsx
// Model Tags card (issue #188): loads the tag registry once and shares it with
// the registry editor and the assignment editor. onChanged refetches so the
// server stays the source of truth (spec D10). Mounted in SettingsView.
import { useCallback, useEffect, useState } from 'react';
import { Card } from '../components/ui';
import { useAuth } from '../lib/auth/useAuth';
import { fetchTagRegistry, type TagRegistry } from '../lib/api/modelTags';
import ModelAssignmentEditor from './ModelAssignmentEditor';
import TagRegistryEditor from './TagRegistryEditor';
import styles from './ModelTagsCard.module.css';

const EMPTY: TagRegistry = { tags: [], assignments: {}, config_saved: false };

export default function ModelTagsCard() {
  const { user } = useAuth();
  const isOwner = user?.role === 'owner';

  const [registry, setRegistry] = useState<TagRegistry>(EMPTY);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');

  const load = useCallback(async () => {
    try {
      setRegistry(await fetchTagRegistry());
      setState('ready');
    } catch {
      setState('error');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <Card className={styles.card} header={<strong>Model Tags</strong>}>
      {state === 'loading' && (
        <p className={styles.status} role="status">
          Loading tags…
        </p>
      )}
      {state === 'error' && (
        <p className={styles.errorText} role="alert">
          Couldn’t load model tags.
        </p>
      )}
      {state === 'ready' && (
        <>
          {!isOwner && <p className={styles.status}>Owner privileges required to edit tags.</p>}
          <h3 className={styles.sectionHeading}>Tag registry</h3>
          <TagRegistryEditor tags={registry.tags} isOwner={isOwner} onChanged={() => void load()} />
          <h3 className={styles.sectionHeading}>Assign tags to models</h3>
          <ModelAssignmentEditor
            tags={registry.tags}
            assignments={registry.assignments}
            configSaved={registry.config_saved}
            isOwner={isOwner}
            onChanged={() => void load()}
          />
        </>
      )}
    </Card>
  );
}
```

- [ ] **Step 4: Write the CSS module**

Create `frontend/src/views/ModelTagsCard.module.css`:

```css
.card {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

.sectionHeading {
  margin: 0;
  font-size: 0.85rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-dim, #a0a0b8);
}

.registry,
.assign {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.createRow {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 0.5rem;
}

.tagList {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}

.tagRow {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
}

.tagMeta,
.editGroup {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-left: auto;
}

.tagDescription {
  color: var(--text-dim, #a0a0b8);
  font-size: 0.85rem;
}

.modelRow {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
  padding: 0.35rem 0;
  border-top: 1px solid rgba(255, 255, 255, 0.06);
}

.modelId {
  font-family: monospace;
  min-width: 12ch;
}

.chips {
  display: flex;
  gap: 0.35rem;
  flex-wrap: wrap;
}

.chipRemove {
  margin-left: 0.35rem;
  border: none;
  background: transparent;
  color: inherit;
  cursor: pointer;
  line-height: 1;
}

.chipRemove:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.confirm {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
  padding: 0.5rem;
  border: 1px solid var(--warn, #d9a441);
  border-radius: 6px;
}

.status {
  color: var(--text-dim, #a0a0b8);
  margin: 0;
}

.errorText {
  color: var(--err, #e06c75);
  margin: 0;
}

.srOnly {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
```

- [ ] **Step 5: Run the container tests to verify they pass**

Run: `npm test -- ModelTagsCard`
Expected: PASS (3 cases).

- [ ] **Step 6: Mount the card in `SettingsView.tsx`**

In `frontend/src/views/SettingsView.tsx`, add the import after the `McpSettingsCard` import (line 26):

```tsx
import ModelTagsCard from './ModelTagsCard';
```

Then mount it after the MCP card block. Replace:

```tsx
        <div className={styles.mcpCard}>
          <McpSettingsCard />
        </div>
      </section>
```

with:

```tsx
        <div className={styles.mcpCard}>
          <McpSettingsCard />
        </div>
        <div className={styles.mcpCard}>
          <ModelTagsCard />
        </div>
      </section>
```

- [ ] **Step 7: Keep the existing SettingsView suite green**

In `frontend/tests/SettingsView.test.tsx`, add a mock for the new client so mounting `ModelTagsCard` doesn’t hit `fetch`. Insert after the existing `vi.mock('../src/lib/api/inferenceSettings', () => api);` line (line 15):

```tsx
vi.mock('../src/lib/api/modelTags', () => ({
  fetchTagRegistry: vi.fn().mockResolvedValue({ tags: [], assignments: {}, config_saved: false }),
  createTagDef: vi.fn(),
  updateTagDescription: vi.fn(),
  deleteTagDef: vi.fn(),
  modelIdsFromError: vi.fn(() => []),
  assignModelTags: vi.fn(),
}));
```

- [ ] **Step 8: Run the SettingsView suite**

Run: `npm test -- SettingsView`
Expected: PASS (existing cases still green).

- [ ] **Step 9: Lint + format + build**

Run: `npm run lint && npm run format:check && npm run build`
Expected: no errors (run `npm run format` first if Prettier flags new files).

- [ ] **Step 10: Commit**

```bash
git add frontend/src/views/ModelTagsCard.tsx frontend/src/views/ModelTagsCard.module.css frontend/src/views/SettingsView.tsx frontend/tests/views/ModelTagsCard.test.tsx frontend/tests/SettingsView.test.tsx
git commit -m "feat(frontend): Model Tags settings card + SettingsView mount (issue #188)"
```

---

## Task 10: Full verification + dropdown contract check

**Files:** none (verification only)

- [ ] **Step 1: Backend full suite**

Run (from `backend/`): `uv run ruff check . && uv run mypy src && uv run pytest`
Expected: all green.

- [ ] **Step 2: Frontend full suite**

Run (from `frontend/`): `npm run lint && npm run format:check && npm test && npm run build`
Expected: all green.

- [ ] **Step 3: Verify the #187 dropdown contract**

Once the branch is rebased onto (or merged with) the #187 frontend, open the merged agent-page model-tag dropdown client (likely `frontend/src/lib/api/agents.ts` or the picker component) and confirm it reads `GET /api/settings/inference/tags` and consumes `{ tags: [{ name, description }] }`. If it expects a different shape (e.g. a bare `string[]`), adjust `TagRegistryResponse`/the client here to match and add a note on the PR. If the shape matches, record "contract verified" in the PR description.

- [ ] **Step 4: Update the draft PR description**

Note on PR #190: the issue’s "rename" criterion is intentionally unmet (design D1 — no rename affordance; description-edit + delete only, consistent with #14/#22). Ask the maintainer to update issue #188 wording to "create/edit-description/delete".

- [ ] **Step 5: Final commit (if the contract check required a change)**

```bash
git add -A
git commit -m "fix(frontend): align tags response with #187 dropdown contract (issue #188)"
```

(Only if Step 3 produced a change; otherwise skip.)

---

## Self-Review

**Spec coverage:**
- D1 (no rename) → `update_tag_description` is description-only (Task 3); no rename route/UI. ✔
- D2 (thin routes, boundary errors, routes own commits) → Tasks 1–5. ✔
- D3 (engine-only list) → `ModelAssignmentEditor` uses `fetchInferenceModels` (Task 8). ✔
- D4 (confirm-and-force) → DELETE 409 with `model_ids` (Task 4) + confirm UI (Task 7). ✔
- D5 (GET shape, member-readable) → Task 1. ✔
- D6 (`config_saved` + note) → Task 1 (flag) + Task 8 (note) + Task 9 (test). ✔
- D7 (third card in SettingsView) → Task 9. ✔
- D8 (full-replacement PUT) → Task 5 (route) + Task 8 (toggle sends full list). ✔
- D9 (request-model pattern pre-validation) → `CreateTagRequest` pattern (Task 2) + client-side regex (Task 7). ✔
- D10 (no optimistic state) → every mutation calls `onChanged` → refetch (Tasks 7–9). ✔
- Testing section → backend Tasks 1–5; frontend Tasks 6–9. ✔

**Placeholder scan:** No TBD/TODO. The one conditional (Task 4 mypy-accepted signature) provides two complete alternatives, both runnable. Task 10 Step 3 is a verification action with a concrete expected shape, not a placeholder.

**Type consistency:** `ModelTagDef { name, description }`, `TagRegistry { tags, assignments, config_saved }`, `AssignResult { model_id, tags }` defined once in Task 6 and imported unchanged in Tasks 7–9. Backend `ModelTagDefResponse`/`TagRegistryResponse`/`AssignTagsResponse` field names match the TS interfaces (snake_case end to end). `modelIdsFromError` defined Task 6, used Task 7. `onChanged`/`onToggle` signatures consistent across container/children.
