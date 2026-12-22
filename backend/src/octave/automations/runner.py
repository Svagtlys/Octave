"""Headless automation runs (TODO C2): prompt a session, no browser.

The runner deliberately reuses every production seam — real Session rows,
the pi supervisor's spawn path (fleet/context/collab-profile projection
included), the turn-settled waiters — instead of a parallel "automation
mode". A run is a page: it lands in the notebook ToC, its transcript
lives in pi JSONL, and opening it later behaves exactly like any chat.

Guardrails v1: the wall-budget (abort + ``timeout`` status) and a
one-running-run-per-automation unique index (a scheduler can never
stack). Budgets in tokens/$ and a dead-man notification ride the same
rows later.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.db.automation_store import AutomationStore
from octave.db.models.base import utcnow
from octave.db.models.notebooks import DEFAULT_NOTEBOOK_NAME
from octave.db.notebook_store import NotebookStore
from octave.db.session_store import SessionStore

log = logging.getLogger(__name__)


class AutomationRunner:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        # PiRuntime protocol: wait_for_turn_end / cancel_turn_wait /
        # prompt / abort / supervisor.stop
        runtime: Any,
    ) -> None:
        self._factory = session_factory
        self._runtime = runtime

    async def execute(
        self, automation_id: str, *, trigger: str = "manual"
    ) -> str | None:
        """Run one automation end-to-end. Returns the run id, or None if
        the automation vanished. Never raises — failures are recorded on
        the run row (silent failure would be the only truly bad outcome)."""
        run_id: str | None = None
        session_id: str | None = None
        created_page = False
        status, error = "failed", "run never started"
        try:
            async with self._factory() as db:
                store = AutomationStore(db)
                auto = await store.get(automation_id)
                if auto is None:
                    return None
                owner = auto.created_by_user_id
                sess_store = SessionStore(db)
                # Existing-conversation target: verify it's still the
                # owner's; a deleted page (FK nulled) or revoked access
                # falls back to creating a fresh one — a run should
                # degrade, not die, on housekeeping.
                target = auto.target_session_id
                if target is not None and (
                    await sess_store.resolve_access(target, owner) != "granted"
                ):
                    target = None
                if target is None:
                    participant = await sess_store.get_participant_for_user(owner)
                    notebook_id = auto.notebook_id
                    if notebook_id is None:
                        notebook = await NotebookStore(db).default_for_user(
                            owner, name=DEFAULT_NOTEBOOK_NAME
                        )
                        notebook_id = notebook.id
                    title = f"{auto.name} · {utcnow():%b %d, %H:%M}"
                    sess = await sess_store.create_session(
                        owner_user_id=owner,
                        owner_participant_id=participant.id,
                        title=title,
                        notebook_id=notebook_id,
                        runtime_host=auto.runtime_host or "local",
                    )
                    target = sess.id
                    created_page = True
                else:
                    created_page = False
                run = await store.create_run(
                    automation_id=auto.id, session_id=target, trigger=trigger
                )
                run_id, session_id = run.id, target
                prompt, wall = auto.prompt, auto.max_wall_seconds
                await db.commit()

            # Register the settle-waiter BEFORE prompting: a fast model can
            # finish the turn while prompt() is still returning.
            fut = self._runtime.wait_for_turn_end(session_id)
            try:
                await self._runtime.prompt(session_id, prompt)
                try:
                    await asyncio.wait_for(fut, timeout=wall)
                    status, error = "completed", None
                except TimeoutError:
                    self._runtime.cancel_turn_wait(session_id, fut)
                    try:
                        await self._runtime.abort(session_id)
                    except Exception:  # noqa: BLE001 - best-effort kill
                        pass
                    status, error = "timeout", f"exceeded {wall}s wall budget"
            except Exception as exc:  # noqa: BLE001 - spawn/model failure: record
                self._runtime.cancel_turn_wait(session_id, fut)
                status, error = "failed", f"{type(exc).__name__}: {exc}"[:500]
        except Exception as exc:  # noqa: BLE001 - the dead-man rule
            log.exception("automation %s: unhandled failure", automation_id)
            error = f"{type(exc).__name__}: {exc}"[:500]
        finally:
            if session_id is not None and created_page:
                # Release the pi process: a fresh headless page is not a
                # chat someone is watching (the transcript survives
                # regardless). A TARGETED session is someone's live chat —
                # leave it up; the idle reaper owns it, not us.
                try:
                    await self._runtime.supervisor.stop(session_id)
                except Exception:  # noqa: BLE001 - already recording the run
                    pass
            if run_id is not None:
                async with self._factory() as db:
                    await AutomationStore(db).finish_run(
                        run_id, status=status, error=error
                    )
                    await db.commit()
            log.info(
                "automation run %s (%s): %s%s",
                run_id,
                automation_id,
                status,
                f" — {error}" if error else "",
            )
        return run_id


def runner_from_state(app_state: Any) -> Callable[..., AutomationRunner] | None:
    """Build the per-request runner factory from ``app.state``. Returns None
    when the pi runtime is not configured (routes answer 503 then)."""
    runtime = getattr(app_state, "pi_runtime", None)
    factory = getattr(app_state, "db_session_factory", None)
    if runtime is None or factory is None:
        return None

    def _build() -> AutomationRunner:
        return AutomationRunner(session_factory=factory, runtime=runtime)

    return _build
