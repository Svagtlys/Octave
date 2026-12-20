"""StickyStore: the Now pile. User-scoped rows; never commits."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import Sticky

__all__ = ["StickyStore"]


class StickyStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_for_user(self, user_id: str) -> list[Sticky]:
        result = await self._session.execute(
            select(Sticky)
            .where(Sticky.user_id == user_id)
            .order_by(Sticky.created_at, Sticky.id)
        )
        return list(result.scalars().all())

    async def create(
        self, *, user_id: str, body: str, source: str | None = None
    ) -> Sticky:
        row = Sticky(id=uuid.uuid4().hex, user_id=user_id, body=body, source=source)
        self._session.add(row)
        await self._session.flush()
        return row

    async def move(
        self, sticky_id: str, user_id: str, *, pos_x: int, pos_y: int
    ) -> bool:
        """User-scoped UPDATE; False = not yours (or gone)."""
        result = await self._session.execute(
            Sticky.__table__.update()
            .where(Sticky.id == sticky_id, Sticky.user_id == user_id)
            .values(pos_x=pos_x, pos_y=pos_y)
        )
        return result.rowcount > 0

    async def dismiss(self, sticky_id: str, user_id: str) -> bool:
        result = await self._session.execute(
            Sticky.__table__.delete().where(
                Sticky.id == sticky_id, Sticky.user_id == user_id
            )
        )
        return result.rowcount > 0
