"""Inference engine settings HTTP surface (issue #57).

GET is readable by any authenticated user; writes and model fetching are
owner-only (instance-wide infrastructure — the auth spec's "uniform feature
access" does not extend to engine control). The stored API key never leaves
the backend: responses carry ``api_key_set`` + a last-4 ``api_key_hint``.
Routes own commits (deps compose ``get_db_session``).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user
from octave.db.deps import get_db_session
from octave.db.models import User
from octave.inference.config import InferenceSettings
from octave.inference.config_store import InferenceConfigEntry, InferenceConfigStore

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
    from octave.inference.registry import default_registry

    return AdapterListResponse(adapters=default_registry.names())
