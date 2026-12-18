"""pi runner registry HTTP surface (Phase 2, ADR 0005).

Owner-only: runners are instance-wide infrastructure (inference-settings
posture). ``bearer_token`` is write-only — response models structurally
cannot leak it (MCP redaction doctrine); presence is exposed as a bool.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import require_owner
from octave.db.deps import get_db_session
from octave.db.models import User
from octave.db.models.runners import PiRunner
from octave.db.runner_store import RunnerStore

__all__ = ["router"]

router = APIRouter(prefix="/runners", tags=["runners"])


class RunnerView(BaseModel):
    id: str
    name: str
    endpoint: str
    enabled: bool
    has_token: bool


class RunnerCreateBody(BaseModel):
    name: str
    endpoint: str
    bearer_token: str

    @field_validator("endpoint")
    @classmethod
    def _ws_url(cls, v: str) -> str:
        if not v.startswith(("ws://", "wss://")):
            raise ValueError("endpoint must be a ws:// or wss:// URL")
        return v


class RunnerUpdateBody(BaseModel):
    name: str | None = None
    endpoint: str | None = None
    bearer_token: str | None = None
    enabled: bool | None = None

    @field_validator("endpoint")
    @classmethod
    def _ws_url(cls, v: str | None) -> str | None:
        if v is not None and not v.startswith(("ws://", "wss://")):
            raise ValueError("endpoint must be a ws:// or wss:// URL")
        return v


def _view(row) -> RunnerView:  # noqa: ANN001
    return RunnerView(
        id=row.id,
        name=row.name,
        endpoint=row.endpoint,
        enabled=row.enabled,
        has_token=bool(row.bearer_token),
    )


@router.get("")
async def list_runners(
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, list[RunnerView]]:
    rows = await RunnerStore(session).list_rows()
    return {"items": [_view(r) for r in rows]}


@router.post("", status_code=201)
async def create_runner(
    body: RunnerCreateBody,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> RunnerView:
    store = RunnerStore(session)
    if await store.get_by_name(body.name) is not None:
        raise HTTPException(
            status_code=409, detail=f"a runner named {body.name!r} exists"
        )
    try:
        row = await store.create(
            name=body.name, endpoint=body.endpoint, bearer_token=body.bearer_token
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=409, detail=f"a runner named {body.name!r} exists"
        ) from None
    return _view(row)


@router.put("/{runner_id}")
async def update_runner(
    runner_id: str,
    body: RunnerUpdateBody,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> RunnerView:
    store = RunnerStore(session)
    if not await store.update(
        runner_id,
        name=body.name,
        endpoint=body.endpoint,
        bearer_token=body.bearer_token,
        enabled=body.enabled,
    ):
        raise HTTPException(status_code=404, detail="runner not found")
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=409, detail="runner name already taken"
        ) from None
    row = await session.get(PiRunner, runner_id)
    assert row is not None
    return _view(row)


@router.delete("/{runner_id}", status_code=204)
async def delete_runner(
    runner_id: str,
    user: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> None:
    if not await RunnerStore(session).delete(runner_id):
        raise HTTPException(status_code=404, detail="runner not found")
    await session.commit()
