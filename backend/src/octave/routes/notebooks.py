"""Notebook shelving HTTP surface (Notebook UI, plan 2026-12-29).

GET /notebooks returns the table of contents: every notebook of the caller
with its page count and the 3 most-recently-active pages. Creating a
notebook is one field (name); rename via PATCH; DELETE only while empty
(page moves/ownership are view-scoped per the AGENTS trust model).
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
from octave.db.models import User
from octave.db.notebook_store import NotebookRow, NotebookStore, PageRow

__all__ = ["router"]

router = APIRouter(prefix="/notebooks", tags=["notebooks"])


class PageResponse(BaseModel):
    id: str
    title: str | None
    pinned: bool
    created_at: datetime
    last_activity: datetime


class NotebookResponse(BaseModel):
    id: str
    name: str
    page_count: int
    recent_pages: list[PageResponse]


class NotebookDetailResponse(BaseModel):
    id: str
    name: str
    pages: list[PageResponse]


class CreateNotebookRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class RenameNotebookRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)


def _page(p: PageRow) -> PageResponse:
    return PageResponse(
        id=p.id,
        title=p.title,
        pinned=p.pinned,
        created_at=p.created_at,
        last_activity=p.last_activity,
    )


def _notebook(row: NotebookRow) -> NotebookResponse:
    return NotebookResponse(
        id=row.id,
        name=row.name,
        page_count=row.page_count,
        recent_pages=[_page(p) for p in row.recent_pages],
    )


@router.get("", response_model=list[NotebookResponse])
async def list_notebooks(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> list[NotebookResponse]:
    rows = await NotebookStore(session).list_for_user(user.id)
    return [_notebook(r) for r in rows]


@router.post("", status_code=201, response_model=NotebookResponse)
async def create_notebook(
    body: CreateNotebookRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> NotebookResponse:
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="name must not be blank")
    uid = user.id  # plain value (commit_writes rollback expires ORM state)
    nb = await commit_writes(
        session,
        lambda: NotebookStore(session).create(owner_user_id=uid, name=name),
    )
    return NotebookResponse(
        id=nb.id, name=nb.name, page_count=0, recent_pages=[]
    )


@router.get("/{notebook_id}", response_model=NotebookDetailResponse)
async def get_notebook(
    notebook_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> NotebookDetailResponse:
    store = NotebookStore(session)
    nb = await store.get_for_user(notebook_id, user.id)
    if nb is None:
        raise HTTPException(status_code=404, detail="notebook not found")
    pages = await store.pages(notebook_id)
    return NotebookDetailResponse(
        id=nb.id, name=nb.name, pages=[_page(p) for p in pages]
    )


@router.patch("/{notebook_id}", response_model=NotebookResponse)
async def rename_notebook(
    notebook_id: str,
    body: RenameNotebookRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> NotebookResponse:
    store = NotebookStore(session)
    nb = await store.get_for_user(notebook_id, user.id)
    if nb is None:
        raise HTTPException(status_code=404, detail="notebook not found")
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="name must not be blank")
    await commit_writes(session, lambda: store.rename(notebook_id, name))
    # NOT list_for_user: get_for_user cached the entity and
    # expire_on_commit=False keeps it stale after a bulk UPDATE. The name is
    # known; count + pages are fresh Core-level queries.
    pages = await store.pages(notebook_id, limit=3)
    return NotebookResponse(
        id=notebook_id,
        name=name,
        page_count=await store.count_pages(notebook_id),
        recent_pages=[_page(p) for p in pages],
    )


@router.delete("/{notebook_id}", status_code=204)
async def delete_notebook(
    notebook_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> None:
    store = NotebookStore(session)
    nb = await store.get_for_user(notebook_id, user.id)
    if nb is None:
        raise HTTPException(status_code=404, detail="notebook not found")
    if await store.count_pages(notebook_id) > 0:
        raise HTTPException(
            status_code=409, detail="notebook still holds pages; move them first"
        )
    await commit_writes(session, lambda: store.delete(notebook_id))
