"""MarginNoteStore: one page's margin column. Never commits (routes own)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import MarginNote

__all__ = ["MarginStore"]


class MarginStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_for_session(self, session_id: str) -> list[MarginNote]:
        result = await self._session.execute(
            select(MarginNote)
            .where(MarginNote.session_id == session_id)
            .order_by(MarginNote.created_at, MarginNote.id)
        )
        return list(result.scalars().all())

    async def create(
        self,
        *,
        session_id: str,
        author_user_id: str,
        body: str,
        kind: str = "note",
        source_seq: int | None = None,
    ) -> MarginNote:
        row = MarginNote(
            id=uuid.uuid4().hex,
            session_id=session_id,
            author_user_id=author_user_id,
            kind=kind,
            body=body.strip(),
            source_seq=source_seq,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def delete(self, note_id: str, session_id: str) -> bool:
        result = await self._session.execute(
            MarginNote.__table__.delete().where(
                MarginNote.id == note_id, MarginNote.session_id == session_id
            )
        )
        return result.rowcount > 0
