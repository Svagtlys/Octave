"""NotebookStore: shelves over pages (sessions). Never commits (convention).

The ToC shape the frontend needs: every notebook with its total page count
and the N most-recently-active pages; the notebook detail view wants the
full list. Recency mirrors ``SessionStore.list_sessions`` (COALESCE over
events, tie-break id desc) so both surfaces agree on "most recent".
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import Event, Notebook, Session

__all__ = ["NotebookRow", "NotebookStore", "PageRow"]

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class PageRow:
    """One page (session) as shelved: enough for a ToC line or a full list."""

    id: str
    title: str | None
    pinned: bool
    created_at: datetime
    last_activity: datetime


@dataclass(frozen=True)
class NotebookRow:
    id: str
    name: str
    page_count: int
    recent_pages: tuple[PageRow, ...]


def _last_activity_expr() -> Any:
    return func.coalesce(
        select(func.max(Event.created_at))
        .where(Event.session_id == Session.id)
        .correlate(Session)
        .scalar_subquery(),
        Session.created_at,
    )


def _to_page(row: Any) -> PageRow:
    return PageRow(
        id=row.id,
        title=row.title,
        pinned=bool(row.pinned),
        created_at=row.created_at,
        last_activity=row.last_activity,
    )


class NotebookStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, *, owner_user_id: str, name: str) -> Notebook:
        row = Notebook(
            id=uuid.uuid4().hex, name=name, created_by_user_id=owner_user_id
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def get(self, notebook_id: str) -> Notebook | None:
        return await self._session.get(Notebook, notebook_id)

    async def get_for_user(self, notebook_id: str, user_id: str) -> Notebook | None:
        """Owner-visible fetch — the route maps None to 404 (no existence leak)."""
        result = await self._session.execute(
            select(Notebook).where(
                Notebook.id == notebook_id, Notebook.created_by_user_id == user_id
            )
        )
        return result.scalars().first()

    async def rename(self, notebook_id: str, name: str) -> None:
        await self._session.execute(
            Notebook.__table__.update()
            .where(Notebook.id == notebook_id)
            .values(name=name)
        )

    async def count_pages(self, notebook_id: str) -> int:
        return int(
            await self._session.scalar(
                select(func.count())
                .select_from(Session)
                .where(
                    Session.notebook_id == notebook_id,
                    Session.deleted_at.is_(None),
                )
            )
            or 0
        )

    async def delete(self, notebook_id: str) -> None:
        await self._session.execute(
            Notebook.__table__.delete().where(Notebook.id == notebook_id)
        )

    async def default_for_user(
        self, user_id: str, *, name: str
    ) -> Notebook:
        """The user's default shelf: oldest ``Loose pages`` notebook, creating
        one if they have none. Idempotent per call; routes own the commit."""
        from octave.db.models.notebooks import DEFAULT_NOTEBOOK_NAME

        result = await self._session.execute(
            select(Notebook)
            .where(
                Notebook.created_by_user_id == user_id,
                Notebook.name == DEFAULT_NOTEBOOK_NAME,
            )
            .order_by(Notebook.created_at)
        )
        existing = result.scalars().first()
        if existing is not None:
            return existing
        return await self.create(owner_user_id=user_id, name=name)

    async def pages(
        self, notebook_id: str, *, limit: int | None = None
    ) -> list[PageRow]:
        last_activity = _last_activity_expr().label("last_activity")
        stmt = (
            select(
                Session.id,
                Session.title,
                Session.pinned,
                Session.created_at,
                last_activity,
            )
            .where(
                Session.notebook_id == notebook_id,
                Session.deleted_at.is_(None),
            )
            .order_by(last_activity.desc(), Session.id.desc())
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        rows = await self._session.execute(stmt)
        return [_to_page(r) for r in rows]

    async def list_for_user(
        self, user_id: str, *, recent_limit: int = 3
    ) -> list[NotebookRow]:
        """Notebooks newest-activity-first, each with its top ``recent_limit``
        pages. (User-scoped: view-scoping, not isolation — AGENTS trust model.)"""
        notebooks = (
            (
                await self._session.execute(
                    select(Notebook)
                    .where(Notebook.created_by_user_id == user_id)
                    .order_by(Notebook.created_at)
                )
            )
            .scalars()
            .all()
        )
        out: list[NotebookRow] = []
        for nb in notebooks:
            pages = await self.pages(nb.id, limit=recent_limit)
            count = await self.count_pages(nb.id)
            out.append(
                NotebookRow(
                    id=nb.id,
                    name=nb.name,
                    page_count=count,
                    recent_pages=tuple(pages),
                )
            )
        out.sort(
            key=lambda n: max(
                (p.last_activity for p in n.recent_pages), default=_EPOCH
            ),
            reverse=True,
        )
        return out
