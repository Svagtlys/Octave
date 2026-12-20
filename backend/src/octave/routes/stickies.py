"""Stickies HTTP surface — the Now pile (Notebook UI, plan 2026-12-29).

Quick captures and delivered notices; user-scoped (view-scoping trust model:
every query carries user_id; another user's id is a 404, never a 403).
Dismiss is DELETE (hard) — the pile has no archive by design.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user
from octave.db.deps import get_db_session
from octave.db.locking import commit_writes
from octave.db.models import Sticky, User
from octave.db.sticky_store import StickyStore

__all__ = ["router"]

router = APIRouter(prefix="/stickies", tags=["stickies"])

BODY_MAX_CHARS = 500


class StickyResponse(BaseModel):
    id: str
    body: str
    source: str | None
    pos_x: int | None
    pos_y: int | None
    created_at: datetime


class CreateStickyRequest(BaseModel):
    body: str = Field(min_length=1, max_length=BODY_MAX_CHARS)
    source: str | None = Field(default=None, max_length=80)


class MoveStickyRequest(BaseModel):
    pos_x: int
    pos_y: int


def _to_response(row: Sticky) -> StickyResponse:
    return StickyResponse(
        id=row.id,
        body=row.body,
        source=row.source,
        pos_x=row.pos_x,
        pos_y=row.pos_y,
        created_at=row.created_at,
    )


@router.get("", response_model=list[StickyResponse])
async def list_stickies(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> list[StickyResponse]:
    rows = await StickyStore(session).list_for_user(user.id)
    return [_to_response(r) for r in rows]


@router.post("", status_code=201, response_model=StickyResponse)
async def create_sticky(
    body: CreateStickyRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> StickyResponse:
    text = body.body.strip()
    if not text:
        raise HTTPException(status_code=422, detail="body must not be blank")
    # Plain values only: a SQLITE_BUSY rollback inside commit_writes expires
    # ORM state, and the retry's greenlet detonates on lazy attribute loads
    # (see routes/sessions.py create_session).
    uid = user.id
    row = await commit_writes(
        session,
        lambda: StickyStore(session).create(
            user_id=uid, body=text, source=body.source
        ),
    )
    return _to_response(row)


@router.patch("/{sticky_id}", response_model=StickyResponse)
async def move_sticky(
    sticky_id: str,
    body: MoveStickyRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> StickyResponse:
    """Persist a drag. 404 when it's gone or not the caller's. The (maybe
    no-op) UPDATE commits first; a False rowcount then rolls forward into a
    404 — committing nothing is harmless, skipping the commit is not."""
    store = StickyStore(session)
    uid = user.id
    moved = await commit_writes(
        session,
        lambda: store.move(sticky_id, uid, pos_x=body.pos_x, pos_y=body.pos_y),
    )
    if not moved:
        raise HTTPException(status_code=404, detail="sticky not found")
    rows = await store.list_for_user(user.id)
    fresh = next(r for r in rows if r.id == sticky_id)
    return _to_response(fresh)


@router.delete("/{sticky_id}", status_code=204)
async def dismiss_sticky(
    sticky_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> None:
    uid = user.id
    dismissed = await commit_writes(
        session, lambda: StickyStore(session).dismiss(sticky_id, uid)
    )
    if not dismissed:
        raise HTTPException(status_code=404, detail="sticky not found")
