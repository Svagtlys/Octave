"""Inference engine settings HTTP surface (issue #57).

GET is readable by any authenticated user; writes and model fetching are
owner-only (instance-wide infrastructure — the auth spec's "uniform feature
access" does not extend to engine control). The stored API key never leaves
the backend: responses carry ``api_key_set`` + a last-4 ``api_key_hint``.
Routes own commits (deps compose ``get_db_session``).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, HttpUrl
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.db.deps import get_db_session
from octave.db.models import User
from octave.inference.config import AdapterConfig, InferenceSettings
from octave.inference.config_store import InferenceConfigEntry, InferenceConfigStore
from octave.inference.errors import AdapterError
from octave.inference.registry import default_registry

__all__ = ["router"]

router = APIRouter(prefix="/settings/inference", tags=["settings"])


class InferenceConfigResponse(BaseModel):
    source: Literal["db", "env"]
    adapter: str
    base_url: str
    default_model: str | None
    api_key_set: bool
    api_key_hint: str | None


class AdapterListResponse(BaseModel):
    adapters: list[str]


class ModelOption(BaseModel):
    id: str
    owned_by: str | None = None


class ModelListResponse(BaseModel):
    models: list[ModelOption]


class UpdateInferenceConfigRequest(BaseModel):
    adapter: str
    base_url: HttpUrl
    default_model: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False


def _key_hint(api_key: str) -> str | None:
    """Last 4 chars for the UI's "Saved (••••1234)" affordance; None when
    unset. Never the key itself."""
    return api_key[-4:] if api_key else None


def _to_response(entry: InferenceConfigEntry, *, source: Literal["db", "env"]) -> InferenceConfigResponse:
    return InferenceConfigResponse(
        source=source,
        adapter=entry.adapter,
        base_url=entry.base_url,
        default_model=entry.default_model,
        api_key_set=bool(entry.api_key),
        api_key_hint=_key_hint(entry.api_key),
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
        api_key_hint=_key_hint(env.api_key),
    )


@router.get("/adapters")
async def list_adapters(
    user: Annotated[User, Depends(get_current_user)],
) -> AdapterListResponse:
    """Registered adapter names for the dropdown (read-only, no secrets)."""
    return AdapterListResponse(adapters=default_registry.names())


def _swap_adapter(request: Request, config: AdapterConfig) -> None:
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


@router.put("")
async def put_inference_config(
    body: UpdateInferenceConfigRequest,
    request: Request,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> InferenceConfigResponse:
    """Save the singleton config and hot-swap the live adapter.

    Adapter resolution happens BEFORE the write, so an unknown name can
    never persist (loud 400, row untouched)."""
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
    return _to_response(entry, source="db")


@router.get("/models")
async def list_inference_models(
    request: Request,
    user: Annotated[User, Depends(require_owner)],
) -> ModelListResponse:
    """Served models from the adapter built from the SAVED config — doubles
    as the connection test. Unreachable engine -> 502 (AdapterError maps at
    this boundary); no adapter on state -> 503 (summaries precedent)."""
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
    return ModelListResponse(
        models=[ModelOption(id=m.id, owned_by=m.owned_by) for m in models]
    )
