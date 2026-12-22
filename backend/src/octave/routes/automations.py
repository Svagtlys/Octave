"""Automations API (C2): stored headless prompts + manual triggers.

Owner-scoped CRUD over /api/automations, plus POST /{id}/run which fires
a run in the background (202) and GET /{id}/runs for history. v1 triggers
are manual (UI/curl — a scheduler authenticates as the owner); the
schedule/webhook trigger values exist in the schema for the cron loop.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user
from octave.automations.runner import runner_from_state
from octave.db.automation_store import AutomationStore
from octave.db.deps import get_db_session
from octave.db.locking import commit_writes
from octave.db.models import User
from octave.db.models.automations import Automation

router = APIRouter(prefix="/automations", tags=["automations"])


class AutomationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=20000)
    notebook_id: str | None = None
    max_wall_seconds: int = Field(default=300, ge=10, le=3600)
    agent_id: str | None = None
    runtime_host: str = "local"
    target_session_id: str | None = None


class AutomationPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    prompt: str | None = Field(default=None, min_length=1, max_length=20000)
    notebook_id: str | None = None
    enabled: bool | None = None
    max_wall_seconds: int | None = Field(default=None, ge=10, le=3600)
    agent_id: str | None = None
    runtime_host: str | None = None
    target_session_id: str | None = None


def _shape(row: Automation) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "prompt": row.prompt,
        "notebook_id": row.notebook_id,
        "agent_id": row.agent_id,
        "runtime_host": row.runtime_host,
        "target_session_id": row.target_session_id,
        "enabled": row.enabled,
        "max_wall_seconds": row.max_wall_seconds,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


async def _validate_knobs(
    request: Request,
    user: User,
    *,
    agent_id: str | None = ...,
    runtime_host: str | None = ...,
    target_session_id: str | None = ...,
) -> None:
    """Reject writes that can't run: unknown agent, unknown runner, a
    target conversation the caller doesn't have. ``...`` = not provided."""
    from octave.db.agent_store import AgentDefinitionStore
    from octave.db.runner_store import RunnerStore
    from octave.db.session_store import SessionStore

    async with request.app.state.db_session_factory() as db:
        if agent_id not in (..., None) and agent_id is not None:
            if await AgentDefinitionStore(db).get(agent_id) is None:
                raise HTTPException(status_code=400, detail="unknown agent_id")
        if runtime_host not in (..., None) and runtime_host not in (None, "local"):
            runner = await RunnerStore(db).get_by_name(runtime_host)
            if runner is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"no runner named {runtime_host!r} (see /api/runners)",
                )
        if target_session_id not in (..., None) and target_session_id is not None:
            verdict = await SessionStore(db).resolve_access(target_session_id, user.id)
            if verdict != "granted":
                raise HTTPException(
                    status_code=400,
                    detail="target_session_id must be one of your own pages",
                )


async def _owned(store: AutomationStore, automation_id: str, user: User) -> Automation:
    row = await store.get(automation_id)
    # 404 for both absent and foreign: no existence leak across accounts.
    if row is None or row.created_by_user_id != user.id:
        raise HTTPException(status_code=404, detail="automation not found")
    return row


@router.get("", summary="List my automations")
async def list_automations(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, list[dict[str, Any]]]:
    rows = await AutomationStore(session).list_for_owner(user.id)
    return {"items": [_shape(r) for r in rows]}


@router.post("", status_code=201, summary="Create an automation")
async def create_automation(
    body: AutomationCreate,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _validate_knobs(
        request,
        user,
        agent_id=body.agent_id,
        runtime_host=body.runtime_host,
        target_session_id=body.target_session_id,
    )
    uid = user.id  # plain value: commit_writes rollback expires ORM state
    try:
        row = await commit_writes(
            session,
            lambda: AutomationStore(session).create(
                owner_user_id=uid,
                name=body.name.strip(),
                prompt=body.prompt,
                notebook_id=body.notebook_id,
                max_wall_seconds=body.max_wall_seconds,
                agent_id=body.agent_id,
                runtime_host=body.runtime_host or "local",
                target_session_id=body.target_session_id,
            ),
        )
    except IntegrityError as exc:
        raise HTTPException(
            status_code=409, detail="you already have an automation with that name"
        ) from exc
    return _shape(row)


@router.get("/{automation_id}", summary="Fetch one automation")
async def get_automation(
    automation_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    return _shape(await _owned(AutomationStore(session), automation_id, user))


@router.patch("/{automation_id}", summary="Update an automation")
async def patch_automation(
    automation_id: str,
    body: AutomationPatch,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    store = AutomationStore(session)
    await _owned(store, automation_id, user)
    await _validate_knobs(
        request,
        user,
        agent_id=body.agent_id if "agent_id" in body.model_fields_set else ...,
        runtime_host=(
            body.runtime_host if "runtime_host" in body.model_fields_set else ...
        ),
        target_session_id=(
            body.target_session_id
            if "target_session_id" in body.model_fields_set
            else ...
        ),
    )
    fields = body.model_dump(exclude_unset=True)
    if fields.get("name"):
        fields["name"] = fields["name"].strip()
    await commit_writes(session, lambda: AutomationStore(session).update(
        automation_id, **fields
    ))
    return _shape(await AutomationStore(session).get(automation_id))


@router.delete("/{automation_id}", status_code=204, summary="Delete an automation")
async def delete_automation(
    automation_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> None:
    store = AutomationStore(session)
    await _owned(store, automation_id, user)
    if await store.has_running(automation_id):
        raise HTTPException(
            status_code=409,
            detail="automation is running — stop it (or wait) before deleting",
        )
    await commit_writes(session, lambda: AutomationStore(session).delete(automation_id))


@router.post("/{automation_id}/run", status_code=202, summary="Fire a run now")
async def run_automation(
    automation_id: str,
    request: Request,
    background: BackgroundTasks,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    store = AutomationStore(session)
    auto = await _owned(store, automation_id, user)
    if not auto.enabled:
        raise HTTPException(status_code=409, detail="automation is disabled")
    if await store.has_running(automation_id):
        raise HTTPException(
            status_code=409, detail="a run is already in flight for this automation"
        )
    build = runner_from_state(request.app.state)
    if build is None:  # pi runtime not configured — nothing to fire
        raise HTTPException(status_code=503, detail="automation runtime unavailable")
    # The run-row insert happens inside the runner (async) — the guard race
    # window (two runs racing has_running) is closed by the unique partial
    # index: the loser's create_run hits IntegrityError and fails loudly.
    background.add_task(build().execute, automation_id)
    return {"automation_id": automation_id, "status": "started"}


@router.get("/{automation_id}/runs", summary="Run history")
async def list_runs(
    automation_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, list[dict[str, Any]]]:
    store = AutomationStore(session)
    await _owned(store, automation_id, user)
    runs = await store.list_runs(automation_id)
    return {
        "items": [
            {
                "id": r.id,
                "session_id": r.session_id,
                "status": r.status,
                "trigger": r.trigger,
                "error": r.error,
                "started_at": r.started_at.isoformat(),
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
            for r in runs
        ]
    }
