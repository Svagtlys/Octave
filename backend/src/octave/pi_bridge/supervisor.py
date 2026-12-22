"""Per-session supervisor for pi RPC processes (ADR 0004 / plan P1-3).

Owns *liveness*: which Octave session has a live ``pi --mode rpc`` process,
when an idle one gets reaped, and what happens when one dies. Liveness is
process state, never DB state — ``agent_instances`` rows are deleted by this
swap, and the ``sessions`` table (D1-b) stays a routing/metadata index.

Key invariants:

- **Lazy spawn.** No process exists for a session until the first command.
- **Single spawn per session.** Concurrent ``get_or_spawn`` calls share one
  in-flight spawn (the spawn task itself is the mutex — no extra locking).
- **Never reap mid-turn.** Idle is measured from the last *activity*
  (event or command); a running turn emits events, so an active session
  can't look idle. The settle event is the only thing that re-arms the
  idle clock mid-life.
- **Crash = state, not restart.** A dead process transitions the session
  to ``CRASHED`` (with the stderr tail attached) and fails all in-flight
  requests via the client. We do NOT auto-restart on crash: an auto-restart
  racing a user's next message makes crash-vs-reuse ordering invisible to
  the UI. ``respawn()`` is explicit (the hub calls it when the user sends
  the next message or reconnects), preserving crash visibility.
- **Shutdown drains.** ``shutdown()`` reaps everything concurrently; the
  client's close ladder (EOF → TERM → KILL) bounds it.

This module deliberately owns no policy about *how* pi is configured —
``spawn_cmd`` is injected (P1-4 renders the per-user pi home; this just
runs argv). Same for the session↔pi-session mapping (P1-5).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .client import PiRpcClient, PiRpcError
from .transport import PiTransport

log = logging.getLogger(__name__)

_DEBUG_STDERR = bool(os.environ.get("OCTAVE_PI_DEBUG_STDERR"))

StateChangeCallback = Callable[["SupervisedSession"], None]
SessionEventCallback = Callable[[str, dict[str, Any]], None]
TransportFactory = Callable[[str], "PiTransport | Awaitable[PiTransport]"]


class SessionLiveness(StrEnum):
    STOPPED = "stopped"  # never spawned, or intentionally reaped
    SPAWNING = "spawning"
    LIVE = "live"
    CRASHED = "crashed"  # process died uncleanly; respawn() to revive
    FAILED = "failed"  # spawn itself failed (bad argv, missing pi)


@dataclass
class SupervisedSession:
    """Public read-model of one supervised Octave session's process."""

    session_id: str
    liveness: SessionLiveness = SessionLiveness.STOPPED
    pid: int | None = None
    last_activity: float = field(default_factory=time.monotonic)
    crash_info: str = ""  # stderr tail, if crashed
    spawn_error: str = ""
    model_ready: asyncio.Future | None = None
    """Spawn-time background retryer applying OCTAVE_PI_DEFAULT_MODEL
    (extension discovery can lag pi's readiness by minutes). The first
    prompt joins it."""

    @property
    def idle_seconds(self) -> float:
        return max(0.0, time.monotonic() - self.last_activity)


class PiSupervisor:
    """Supervises one pi RPC process per active session.

    Parameters
    ----------
    transport_factory:
        Builds a fresh :class:`PiTransport` for a session (``(session_id)
        -> transport``). Called once per spawn, so config changes land on
        respawn by construction. Sandbox mode: ``SubprocessTransport``
        argv; personal-PC mode: ws transport to a pi-host daemon
        (ADR 0005).
    idle_timeout / reap_interval:
        Reaping policy. ``idle_timeout <= 0`` disables the reaper.
    on_state_change:
        Fired on every liveness transition with the read-model. Synchronous,
        must not block — the hub enqueues from it.
    """

    def __init__(
        self,
        *,
        transport_factory: TransportFactory,
        idle_timeout: float = 900.0,
        reap_interval: float = 30.0,
        ready_timeout: float = 120.0,
        on_state_change: StateChangeCallback = lambda s: None,
        on_event: SessionEventCallback = lambda sid, ev: None,
        default_model: tuple[str, str] | None = None,
        model_resolver: (
            "Callable[[str], Awaitable[tuple[str, str] | None]] | None"
        ) = None,
        default_model_provider: (
            Callable[[], Awaitable[tuple[str, str] | None]] | None
        ) = None,
    ) -> None:
        self._default_model = default_model
        self._model_resolver = model_resolver
        # Async fallback when OCTAVE_PI_DEFAULT_MODEL is unset: read the
        # saved InferenceConfig so a configured engine's default_model is
        # actually used instead of pi silently picking catalog position 0.
        self._default_model_provider = default_model_provider
        self._transport_factory = transport_factory
        self._on_event_sink = on_event
        self._idle_timeout = idle_timeout
        self._reap_interval = reap_interval
        self._ready_timeout = ready_timeout
        self._on_state_change = on_state_change

        self._sessions: dict[str, SupervisedSession] = {}
        self._clients: dict[str, PiRpcClient] = {}
        self._spawns: dict[str, asyncio.Task[None]] = {}
        self._reaper_task: asyncio.Task[None] | None = None
        self._shutting_down = False

    # -- queries -----------------------------------------------------------

    def status(self, session_id: str) -> SupervisedSession | None:
        return self._sessions.get(session_id)

    def client(self, session_id: str) -> PiRpcClient | None:
        """The session's live client, or None (supervisor owns the dict)."""
        return self._clients.get(session_id)

    def live_sessions(self) -> list[SupervisedSession]:
        return [
            s
            for s in self._sessions.values()
            if s.liveness is not SessionLiveness.STOPPED
        ]

    # -- lifecycle ----------------------------------------------------------

    async def get_or_spawn(self, session_id: str) -> SupervisedSession:
        """Return the session's process, spawning lazily (dedup'd).

        CRASHED/FAILED are sticky: this never revives them (crash stays
        visible to the UI) — call :meth:`respawn` explicitly.
        """
        if self._shutting_down:
            raise PiRpcError("supervisor is shutting down")
        sess = self._sessions.get(session_id)
        if sess is None:
            sess = SupervisedSession(session_id=session_id)
            self._sessions[session_id] = sess

        if sess.liveness is SessionLiveness.LIVE:
            return sess
        if sess.liveness in (SessionLiveness.CRASHED, SessionLiveness.FAILED):
            raise PiRpcError(
                f"session {session_id!r} is {sess.liveness.lower()}: "
                "crash_info=" + (sess.crash_info or sess.spawn_error or "?")
            )

        # Lazy-spawn task-as-mutex: concurrent callers share one spawn.
        task = self._spawns.get(session_id)
        if task is None or task.done():
            task = asyncio.create_task(self._spawn(session_id))
            self._spawns[session_id] = task
        await asyncio.shield(task)
        return sess

    async def respawn(self, session_id: str) -> SupervisedSession:
        """Explicit revival after CRASHED/FAILED (hub-driven, see invariants)."""
        sess = self._sessions.get(session_id)
        if sess is not None and sess.liveness in (
            SessionLiveness.CRASHED,
            SessionLiveness.FAILED,
        ):
            await self._teardown(session_id, mark_stopped=False)
            sess.liveness = SessionLiveness.STOPPED
        return await self.get_or_spawn(session_id)

    async def stop(self, session_id: str) -> None:
        """Intentional stop (session closed/deleted). Entry becomes STOPPED."""
        await self._teardown(session_id, mark_stopped=True)

    async def shutdown(self) -> None:
        """Drain everything (app shutdown)."""
        self._shutting_down = True
        if self._reaper_task is not None:
            self._reaper_task.cancel()
            try:
                await self._reaper_task
            except asyncio.CancelledError:
                pass
            self._reaper_task = None
        await asyncio.gather(
            *(self._teardown(sid, mark_stopped=True) for sid in list(self._sessions)),
            return_exceptions=True,
        )

    # -- command pass-through -------------------------------------------------

    async def command(
        self,
        session_id: str,
        name: str,
        *,
        timeout: float = 120.0,
        **fields: Any,
    ) -> dict[str, Any] | None:
        sess = await self.get_or_spawn(session_id)
        client = self._clients.get(session_id)
        if client is None or not client.alive:
            raise PiRpcError(f"session {session_id!r} has no live process")
        if name == "prompt" and sess.model_ready is not None:
            # The user is here NOW; don't let the first prompt answer from
            # an "unknown" model just because discovery was slow. Join the
            # spawn-time retryer (it will have given up long before this
            # deadline) with a short hard cap.
            task = sess.model_ready
            if task is not None and not task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=20.0)
                except (TimeoutError, asyncio.CancelledError):
                    log.warning(
                        "prompt waited out the default-model retryer for %s",
                        session_id,
                    )
        try:
            data = await client.request(name, timeout=timeout, **fields)
        except PiRpcError:
            sess.last_activity = time.monotonic()  # the attempt is activity too
            raise
        sess.last_activity = time.monotonic()
        return data

    # -- internals --------------------------------------------------------------

    async def _spawn(self, session_id: str) -> None:
        sess = self._sessions[session_id]
        sess.liveness = SessionLiveness.SPAWNING
        sess.crash_info = ""
        sess.spawn_error = ""
        self._notify(sess)
        client: PiRpcClient | None = None
        try:
            # Factory failures (unknown runner, DB hiccup) are spawn
            # failures too — inside the try so no session sticks SPAWNING.
            client = PiRpcClient(
                await self._resolve_transport(session_id),
                on_event=lambda ev: self._on_event(session_id, ev),
                on_transport_exit=lambda rc: self._on_exit(session_id, rc),
            )
            state = await client.start(ready_timeout=self._ready_timeout)
            model = await self._resolve_default_model(session_id)
            if model is not None:
                # Determinism for FRESH homes (paired devices have no
                # remembered model; a warm local home only looks fine).
                # NOT awaited: extension discovery can take minutes when
                # the inference server is mid-reload, and blocking here
                # would hold the session SPAWNING for all of it. The
                # prompt path (below) closes any remaining race.
                sess.model_ready = asyncio.create_task(
                    self._apply_default_model(session_id, client, model, attempts=20)
                )
        except Exception as exc:  # noqa: BLE001 - spawn boundary, report all
            if client is not None:
                await client.close(grace=2.0)
            if self._shutting_down:
                sess.liveness = SessionLiveness.STOPPED
            else:
                sess.liveness = SessionLiveness.FAILED
                sess.spawn_error = str(exc)
                log.exception("pi spawn failed for session %s", session_id)
            self._notify(sess)
            raise PiRpcError(f"spawn failed for session {session_id!r}: {exc}") from exc
        self._clients[session_id] = client
        sess.pid = client.pid
        sess.liveness = SessionLiveness.LIVE
        sess.last_activity = time.monotonic()
        log.info(
            "pi live for session %s (pid %s): %s",
            session_id,
            client.pid,
            _state_label(state),
        )
        self._notify(sess)

    def alive_client(self, session_id: str) -> PiRpcClient | None:
        """The live client for a session, or None (never spawns)."""
        client = self._clients.get(session_id)
        return client if client is not None and client.alive else None

    async def _resolve_default_model(
        self, session_id: str
    ) -> tuple[str, str] | None:
        """Effective model for this spawn: the session's agent binding
        wins; else env/settings default; else the async provider (DB
        InferenceConfig); else None. A provider that
        raises is treated as None — a session without a forced default is
        degraded, not failed."""
        if self._model_resolver is not None:
            try:
                bound = await self._model_resolver(session_id)
            except Exception:  # noqa: BLE001 — same degraded-not-failed rule
                log.warning("model_resolver raised; falling through to default",
                            exc_info=True)
                bound = None
            if bound is not None:
                return bound
        if self._default_model is not None:
            return self._default_model
        if self._default_model_provider is None:
            return None
        try:
            return await self._default_model_provider()
        except Exception:  # noqa: BLE001 - provider is best-effort by design
            log.warning(
                "default_model_provider raised; no default forced", exc_info=True
            )
            return None

    async def _apply_default_model(
        self,
        session_id: str,
        client: PiRpcClient,
        model: tuple[str, str],
        *,
        attempts: int,
    ) -> None:
        """Best-effort set_model across extension registration latency.

        Discovery of local-model providers can be arbitrarily slow when
        the inference server is busy, so this runs as a background task
        on spawn AND is joined (again, quickly) before the first prompt.
        Never raises: a session without the default model is degraded,
        not failed — pi can still answer with whatever it resolved."""
        provider, model_id = model
        delay = 1.0
        for attempt in range(attempts):
            sess = self._sessions.get(session_id)
            if sess is None or self._clients.get(session_id) is not client:
                return  # session torn down or respawned; stale task
            try:
                await client.request(
                    "set_model",
                    provider=provider,
                    modelId=model_id,
                    timeout=10.0,
                )
                log.info(
                    "default model set: %s/%s (attempt %d)",
                    provider,
                    model_id,
                    attempt + 1,
                )
                return
            except PiRpcError as exc:
                if attempt == attempts - 1:
                    log.warning(
                        "set_model(%s/%s) failed after %d attempts: %s",
                        provider,
                        model_id,
                        attempts,
                        exc,
                    )
                    return
                await asyncio.sleep(delay)
                delay = min(delay * 2, 8.0)

    async def _resolve_transport(self, session_id: str) -> PiTransport:
        transport = self._transport_factory(session_id)
        if inspect.isawaitable(transport):
            transport = await transport
        return transport

    def _on_event(self, session_id: str, ev: dict[str, Any]) -> None:
        if _DEBUG_STDERR:
            log.warning("evt[%s]: %s", session_id[:8], str(ev)[:120])
        sess = self._sessions.get(session_id)
        if sess is not None:
            sess.last_activity = time.monotonic()
        # Hub translation (P1-6/P1-7) subscribes via the sink; it must not
        # break liveness, same rule as on_state_change.
        try:
            self._on_event_sink(session_id, ev)
        except Exception:  # noqa: BLE001
            log.exception("supervisor on_event sink failed")

    def _on_exit(self, session_id: str, returncode: int | None) -> None:
        sess = self._sessions.get(session_id)
        # Only a client we still consider ours means an UNCLEAN exit:
        # _teardown() pops the client (and marks state) before awaiting
        # close, so intentional reap/stop/shutdown never lands here.
        client = self._clients.get(session_id)
        if sess is None or client is None or self._shutting_down:
            return
        self._clients.pop(session_id, None)
        tail = " | ".join(client.stderr_tail[-3:]) if client else ""
        sig = getattr(client, "exit_signal", None)
        if sig:
            tail = f"signal={sig} | " + tail
        sess.liveness = SessionLiveness.CRASHED
        sess.crash_info = f"exit={returncode} {tail}".strip()
        sess.pid = None
        log.warning("pi crashed for session %s: %s", session_id, sess.crash_info)
        self._notify(sess)

    async def _teardown(self, session_id: str, *, mark_stopped: bool) -> None:
        client = self._clients.pop(session_id, None)
        sess = self._sessions.get(session_id)
        if sess is not None:
            # Mark before awaiting close so _on_exit stays quiet for
            # intentional shutdowns (it only reports unclean death).
            if mark_stopped:
                sess.liveness = SessionLiveness.STOPPED
                sess.pid = None
            self._spawns.pop(session_id, None)
        if client is not None:
            await client.close()
        if sess is not None and mark_stopped:
            self._notify(sess)

    async def _reap_loop(self) -> None:
        while True:
            await asyncio.sleep(self._reap_interval)
            now = time.monotonic()
            for sid, sess in list(self._sessions.items()):
                if (
                    sess.liveness is SessionLiveness.LIVE
                    and (now - sess.last_activity) >= self._idle_timeout
                ):
                    log.info(
                        "reaping idle pi for session %s (%.0fs idle)",
                        sid,
                        now - sess.last_activity,
                    )
                    await self._teardown(sid, mark_stopped=True)

    def start_reaper(self) -> None:
        if self._idle_timeout <= 0 or self._reaper_task is not None:
            return
        self._reaper_task = asyncio.create_task(self._reap_loop())

    def _notify(self, sess: SupervisedSession) -> None:
        try:
            self._on_state_change(sess)
        except Exception:  # noqa: BLE001 - callbacks must not break liveness
            log.exception("on_state_change callback failed")


def _state_label(state: dict[str, Any] | None) -> str:
    if not state:
        return "?"
    model = state.get("model") or {}
    return str(model.get("id", "?"))
