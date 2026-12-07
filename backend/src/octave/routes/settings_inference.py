"""Inference engine settings HTTP surface (issue #57).

GET is readable by any authenticated user; writes and model fetching are
owner-only (instance-wide infrastructure — the auth spec's "uniform feature
access" does not extend to engine control). The stored API key never leaves
the backend: responses carry only ``api_key_set`` — no key material, not even
a last-4 hint.
Routes own commits (deps compose ``get_db_session``).
"""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.db.deps import get_db_session
from octave.db.models import User
from octave.inference.adapter import InferenceAdapter
from octave.inference.config import AdapterConfig, InferenceSettings
from octave.inference.config_store import InferenceConfigEntry, InferenceConfigStore
from octave.inference.errors import (
    AdapterError,
    ModelTagConfigMissing,
    ModelTagInUse,
    ModelTagInvalidName,
    ModelTagNameTaken,
    ModelTagUndefined,
)
from octave.inference.probe import ProbeReport, probe_model_tags
from octave.inference.registry import default_registry
from octave.inference.tagging import MODEL_TAG_NAME_PATTERN, ModelTagStore
from octave.inference.types import ModelInfo

__all__ = ["router"]

router = APIRouter(prefix="/settings/inference", tags=["settings"])

logger = logging.getLogger(__name__)


class InferenceConfigResponse(BaseModel):
    source: Literal["db", "env"]
    adapter: str
    base_url: str
    default_model: str | None
    api_key_set: bool


class AdapterListResponse(BaseModel):
    adapters: list[str]


class ModelOption(BaseModel):
    id: str
    owned_by: str | None = None


class ModelListResponse(BaseModel):
    models: list[ModelOption]
    tags_probed: bool = False
    tags_derived_for: int = 0


class UpdateInferenceConfigRequest(BaseModel):
    adapter: str
    base_url: HttpUrl
    default_model: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False


class InferenceConfigUpdateResponse(InferenceConfigResponse):
    tags_probed: bool
    tags_derived_for: int


def _to_response(
    entry: InferenceConfigEntry, *, source: Literal["db", "env"]
) -> InferenceConfigResponse:
    return InferenceConfigResponse(
        source=source,
        adapter=entry.adapter,
        base_url=entry.base_url,
        default_model=entry.default_model,
        api_key_set=bool(entry.api_key),
    )


@router.get("")
async def get_inference_config(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> InferenceConfigResponse:
    """The saved row when present; otherwise the env bootstrap config
    (shape-identical, ``source: "env"``)."""
    entry = await InferenceConfigStore(session).get()
    if entry is not None:
        return _to_response(entry, source="db")
    env = InferenceSettings()
    return InferenceConfigResponse(
        source="env",
        adapter=env.adapter,
        base_url=env.base_url,
        default_model=env.default_model,
        api_key_set=bool(env.api_key),
    )


@router.get("/adapters")
async def list_adapters(
    user: Annotated[User, Depends(get_current_user)],
) -> AdapterListResponse:
    """Registered adapter names for the dropdown (read-only, no secrets)."""
    return AdapterListResponse(adapters=default_registry.names())


def _swap_adapter(request: Request, config: AdapterConfig) -> InferenceAdapter:
    """Publish a fresh adapter built from the saved config; RETIRE (never
    close) the previous one — in-flight turns/sockets hold it and must
    finish on their engine. ``inference_lifespan`` closes retired adapters
    at shutdown (spec §Hot-Swap Mechanics)."""
    new_adapter = default_registry.create(config)
    previous = getattr(request.app.state, "inference_adapter", None)
    request.app.state.inference_adapter = new_adapter
    request.app.state.inference_adapter_name = config.adapter
    if previous is not None:
        retired = getattr(request.app.state, "inference_adapter_retired", None)
        if retired is None:
            retired = []
            request.app.state.inference_adapter_retired = retired
        retired.append(previous)
    return new_adapter


async def _run_probe(
    request: Request, session: AsyncSession, models: list[ModelInfo] | None = None
) -> tuple[bool, int]:
    """Best-effort capability probe (spec #189 D4): returns
    ``(tags_probed, tags_derived_for)``. Never raises; partial writes are
    rolled back. ``models``: reuse a fetched list (refresh path) or fetch
    through the live adapter (save path)."""
    adapter = getattr(request.app.state, "inference_adapter", None)
    if adapter is None:
        return False, 0
    try:
        if models is None:
            models = await adapter.list_models()
        report: ProbeReport = await probe_model_tags(models, ModelTagStore(session))
        await session.commit()
        return report.ok, report.models_derived
    except (AdapterError, ModelTagConfigMissing, SQLAlchemyError):
        await session.rollback()
        logger.warning("capability probe failed", exc_info=True)
        return False, 0


@router.put("")
async def put_inference_config(
    body: UpdateInferenceConfigRequest,
    request: Request,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> InferenceConfigUpdateResponse:
    """Save the singleton config and hot-swap the live adapter.

    Adapter resolution happens BEFORE the write, so an unknown name can
    never persist (loud 400, row untouched). The capability probe runs
    best-effort after the save: a failed probe never blocks it (spec #189 D4)."""
    try:
        default_registry.resolve(body.adapter)
    except AdapterError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    entry = await InferenceConfigStore(session).upsert(
        adapter=body.adapter,
        base_url=str(body.base_url),
        default_model=body.default_model,
        api_key=body.api_key or None,
        clear_api_key=body.clear_api_key,
    )
    await session.commit()
    _swap_adapter(request, entry.to_adapter_config())
    tags_probed, tags_derived_for = await _run_probe(request, session)
    return InferenceConfigUpdateResponse(
        **_to_response(entry, source="db").model_dump(),
        tags_probed=tags_probed,
        tags_derived_for=tags_derived_for,
    )


@router.get("/models")
async def list_inference_models(
    request: Request,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> ModelListResponse:
    """Served models from the adapter built from the SAVED config — doubles
    as the connection test. Unreachable engine -> 502 (AdapterError maps at
    this boundary); no adapter on state -> 503 (summaries precedent).

    Read-with-side-effects (spec #189 §3): the fetched list feeds the
    capability probe before responding — idempotent, owner-only."""
    adapter = getattr(request.app.state, "inference_adapter", None)
    if adapter is None:
        raise HTTPException(
            status_code=503, detail="inference adapter not configured"
        )
    try:
        models = await adapter.list_models()
    except AdapterError as exc:
        raise HTTPException(
            status_code=502, detail=str(exc) or "engine unreachable"
        ) from exc
    tags_probed, tags_derived_for = await _run_probe(request, session, models)
    return ModelListResponse(
        models=[ModelOption(id=m.id, owned_by=m.owned_by) for m in models],
        tags_probed=tags_probed,
        tags_derived_for=tags_derived_for,
    )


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
    row = await ModelTagStore(session).update_tag_def(
        name, description=body.description
    )
    if row is None:
        raise HTTPException(status_code=404, detail="model tag not found")
    await session.commit()
    return ModelTagDefResponse(name=row.name, description=row.description)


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
