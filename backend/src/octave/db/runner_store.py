"""RunnerStore — pi_runners CRUD (caller-owned transactions, VaultStore style)."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select

from octave.db.models.runners import PiRunner

__all__ = ["RunnerStore"]


class RunnerStore:
    def __init__(self, session) -> None:  # noqa: ANN001 - AsyncSession
        self._session = session

    async def get_by_name(self, name: str) -> PiRunner | None:
        return await self._session.scalar(select(PiRunner).where(PiRunner.name == name))

    async def list_rows(self) -> Sequence[PiRunner]:
        rows = await self._session.execute(select(PiRunner).order_by(PiRunner.name))
        return rows.scalars().all()

    async def create(
        self,
        *,
        name: str,
        endpoint: str,
        bearer_token: str,
        enabled: bool = True,
    ) -> PiRunner:
        """Insert one runner. Callers pre-check name collisions (409 path);
        the unique index is the backstop."""
        row = PiRunner(
            id=uuid.uuid4().hex,
            name=name,
            endpoint=endpoint,
            bearer_token=bearer_token,
            enabled=enabled,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def update(
        self,
        runner_id: str,
        *,
        name: str | None = None,
        endpoint: str | None = None,
        bearer_token: str | None = None,
        enabled: bool | None = None,
    ) -> bool:
        """Partial update; ``bearer_token=None`` keeps the stored secret."""
        row = await self._session.get(PiRunner, runner_id)
        if row is None:
            return False
        if name is not None:
            row.name = name
        if endpoint is not None:
            row.endpoint = endpoint
        if bearer_token is not None:
            row.bearer_token = bearer_token
        if enabled is not None:
            row.enabled = enabled
        await self._session.flush()
        return True

    async def delete(self, runner_id: str) -> bool:
        row = await self._session.get(PiRunner, runner_id)
        if row is None:
            return False
        await self._session.delete(row)
        await self._session.flush()
        return True
