"""DB access for automations + their runs (C2).

Same conventions as the other stores: never commit (the caller owns the
transaction), plain dict/None returns, no existence-leak games here (the
route layers those on top of the owner check).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models.automations import Automation, AutomationRun
from octave.db.models.base import utcnow


class AutomationStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- automations ---------------------------------------------------------

    async def create(
        self,
        *,
        owner_user_id: str,
        name: str,
        prompt: str,
        notebook_id: str | None = None,
        max_wall_seconds: int = 300,
        agent_id: str | None = None,
        runtime_host: str = "local",
        target_session_id: str | None = None,
    ) -> Automation:
        row = Automation(
            id=uuid.uuid4().hex,
            created_by_user_id=owner_user_id,
            name=name,
            prompt=prompt,
            notebook_id=notebook_id,
            max_wall_seconds=max_wall_seconds,
            agent_id=agent_id,
            runtime_host=runtime_host,
            target_session_id=target_session_id,
        )
        self._session.add(row)
        return row

    async def get(self, automation_id: str) -> Automation | None:
        return await self._session.get(Automation, automation_id)

    async def list_for_owner(self, owner_user_id: str) -> list[Automation]:
        rows = (
            await self._session.execute(
                select(Automation)
                .where(Automation.created_by_user_id == owner_user_id)
                .order_by(Automation.created_at.desc())
            )
        ).scalars()
        return list(rows)

    async def update(self, automation_id: str, **values: Any) -> None:
        if values:
            await self._session.execute(
                Automation.__table__.update()
                .where(Automation.id == automation_id)
                .values(**values)
            )

    async def delete(self, automation_id: str) -> None:
        row = await self.get(automation_id)
        if row is not None:
            await self._session.delete(row)

    # -- runs ----------------------------------------------------------------

    async def create_run(
        self, *, automation_id: str, session_id: str | None, trigger: str
    ) -> AutomationRun:
        row = AutomationRun(
            id=uuid.uuid4().hex,
            automation_id=automation_id,
            session_id=session_id,
            trigger=trigger,
            status="running",
        )
        self._session.add(row)
        return row

    async def finish_run(
        self, run_id: str, *, status: str, error: str | None = None
    ) -> None:
        await self._session.execute(
            update(AutomationRun)
            .where(AutomationRun.id == run_id)
            .values(status=status, error=error, finished_at=utcnow())
        )

    async def has_running(self, automation_id: str) -> bool:
        row = (
            await self._session.execute(
                select(AutomationRun.id)
                .where(
                    AutomationRun.automation_id == automation_id,
                    AutomationRun.status == "running",
                )
                .limit(1)
            )
        ).first()
        return row is not None

    async def list_runs(
        self, automation_id: str, limit: int = 20
    ) -> list[AutomationRun]:
        rows = (
            await self._session.execute(
                select(AutomationRun)
                .where(AutomationRun.automation_id == automation_id)
                .order_by(AutomationRun.started_at.desc())
                .limit(limit)
            )
        ).scalars()
        return list(rows)
