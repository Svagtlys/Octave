"""MCP server lifecycle manager — supervision, auto-restart, health.

Role (design spec): the manager owns one ``McpClient`` per registered server
plus a supervisor task that is the **sole caller** of that client's lifecycle
methods — ``McpClient.restart()``'s single-caller contract enforced by
construction. Consumers read state via ``status()``/``status_of()`` and call
tools through ``get_client()``; restarts are transparent (same client
instance, config retained client-side).

Never imports the ``mcp`` SDK: clients are built through ``client_factory``
(see the quarantine rule in ``client.py``). ``start_all``/``stop_all`` must be
called from the same task (the lifespan task) — the task group is entered
manually so it outlives the call.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

import anyio
from anyio.abc import TaskGroup

from octave.mcp.client import McpClient
from octave.mcp.config import McpSettings, ServerConfig, StdioConfig
from octave.mcp.errors import McpConfigError, McpError, McpNotConnectedError

__all__ = ["ClientFactory", "McpServerManager", "ServerState", "ServerStatus"]

logger = logging.getLogger(__name__)

ServerState = Literal["stopped", "starting", "connected", "restarting", "crashed"]
"""Server lifecycle states (spec state machine)."""


@dataclass(frozen=True)
class ServerStatus:
    """Point-in-time snapshot of one managed server."""

    id: str
    name: str
    state: ServerState
    transport: str
    """``"stdio" | "http"`` — display metadata derived from the config type."""

    restart_count: int
    """Successful auto-restart cycles since registration."""

    consecutive_failures: int
    """Current backoff streak; reset by stabilization or manual restart."""

    last_error: str | None
    """Most recent failure reason (Octave exception message — already redacted)."""

    last_state_change: datetime


ClientFactory = Callable[[Callable[[str], None]], McpClient]
"""Builds a client wired to the manager's ``on_lost(reason)`` hook."""


@dataclass
class _ManagedServer:
    """Internal bookkeeping for one registered server."""

    id: str
    name: str
    config: ServerConfig
    client: McpClient
    state: ServerState = "stopped"
    restart_count: int = 0
    consecutive_failures: int = 0
    last_error: str | None = None
    last_state_change: datetime = field(default_factory=lambda: datetime.now(UTC))
    wake: anyio.Event = field(default_factory=anyio.Event)
    reason: str | None = None
    """Latest on_lost signal: ``"death"`` wins over ``"timeout"``."""

    cmd_restart: bool = False
    stop_requested: bool = False
    """Cooperative stop flag; checked at every park point and loop head."""

    spawned: bool = False
    """True once ``start()`` has scheduled the supervisor; retire of a
    never-spawned record removes it without awaiting a dead event."""

    stopped: anyio.Event = field(default_factory=anyio.Event)
    """Set by ``_supervise``'s finally; ``retire()`` awaits it so removal
    happens only after the client's ``aclose()`` completed."""

    stable_deadline: float = 0.0
    """anyio clock time after which the failure counter may reset."""


class McpServerManager:
    """Registry + supervisor for a fleet of MCP server connections."""

    def __init__(
        self,
        *,
        settings: McpSettings | None = None,
        client_factory: ClientFactory | None = None,
    ) -> None:
        self._settings = settings or McpSettings()
        # Default factory reads self._settings at BUILD time (issue #58) so a
        # later update_settings() reaches servers added after the change. An
        # explicitly injected factory (tests) is left untouched.
        self._client_factory = client_factory or self._default_client_factory()
        self._servers: dict[str, _ManagedServer] = {}
        self._task_group: TaskGroup | None = None

    def _default_client_factory(self) -> ClientFactory:
        def build(on_lost: Callable[[str], None]) -> McpClient:
            return McpClient(settings=self._settings, on_lost=on_lost)

        return build

    @property
    def settings(self) -> McpSettings:
        """The manager's current global settings (read-only view)."""
        return self._settings

    def update_settings(self, settings: McpSettings) -> None:
        """Swap the global settings (issue #58, lazy apply).

        Servers added from now on build clients with the new values via the
        lazy factory; already-managed clients adopt them at their next
        reconnect (``_attempt_connect`` pushes). No forced restarts.
        """
        self._settings = settings

    def register(self, *, id: str, name: str, config: ServerConfig) -> None:
        """Add a server. Allowed only before ``start_all()``.

        Raises ``McpConfigError`` on duplicate id, ``McpError`` after start.
        """
        if self._task_group is not None:
            raise McpError("cannot register after start_all()")
        if id in self._servers:
            raise McpConfigError(f"duplicate server id: {id}")

        def hook(reason: str) -> None:
            self._on_lost(id, reason)

        self._servers[id] = _ManagedServer(
            id=id,
            name=name,
            config=config,
            client=self._client_factory(hook),
        )

    async def add(self, *, id: str, name: str, config: ServerConfig) -> None:
        """Runtime twin of ``register()`` — allowed after ``start_all()``.

        Builds the record and spawns its supervisor on the live task group
        (#172). ``register()`` stays frozen: boot-time registration order
        and the manual task-group entry convention are untouched.
        """
        if self._task_group is None:
            raise McpError("manager not started — call start_all() first")
        if id in self._servers:
            raise McpConfigError(f"duplicate server id: {id}")

        def hook(reason: str) -> None:
            self._on_lost(id, reason)

        self._servers[id] = _ManagedServer(
            id=id,
            name=name,
            config=config,
            client=self._client_factory(hook),
        )
        await self.start(id)

    def _on_lost(self, id: str, reason: str) -> None:
        """Client hook: record the signal, wake the supervisor.

        Synchronous; safe to call from any task (SDK receive loop or caller).
        """
        rec = self._servers[id]
        if reason == "death" or rec.reason is None:
            rec.reason = reason
        rec.wake.set()

    def get_client(self, id: str) -> McpClient:
        """The client for ``id`` — same instance across restarts."""
        return self._require(id).client

    def status(self) -> list[ServerStatus]:
        """Snapshot of every registered server, registration order."""
        return [self._status_of(rec) for rec in self._servers.values()]

    def status_of(self, id: str) -> ServerStatus:
        """Snapshot of one server."""
        return self._status_of(self._require(id))

    def rename(self, id: str, name: str) -> None:
        """In-place display-name update for name-only config edits (#172).

        No state transition, no reconnect — the supervisor never learns.
        """
        rec = self._require(id)
        rec.name = name

    def fleet_configs(self) -> dict[str, ServerConfig]:
        """id→config snapshot for the runtime sync diff (#172).

        mcp-plane internal only: configs carry ``env``/``headers`` secrets
        and must never be serialized to HTTP.
        """
        return {rec.id: rec.config for rec in self._servers.values()}

    def _require(self, id: str) -> _ManagedServer:
        rec = self._servers.get(id)
        if rec is None:
            raise McpConfigError(f"unknown server id: {id}")
        return rec

    def _status_of(self, rec: _ManagedServer) -> ServerStatus:
        return ServerStatus(
            id=rec.id,
            name=rec.name,
            state=rec.state,
            transport="stdio" if isinstance(rec.config, StdioConfig) else "http",
            restart_count=rec.restart_count,
            consecutive_failures=rec.consecutive_failures,
            last_error=rec.last_error,
            last_state_change=rec.last_state_change,
        )

    def _set_state(self, rec: _ManagedServer, state: ServerState) -> None:
        rec.state = state
        rec.last_state_change = datetime.now(UTC)
        logger.info("MCP server state | id=%s state=%s", rec.id, state)

    async def start_all(self) -> None:
        """Enter the task group and spawn one supervisor per server.

        Returns once supervisors are spawned — not once servers are healthy;
        observe readiness via ``status()``. Must be called from the same task
        as ``stop_all()`` (the task group is entered manually).
        """
        if self._task_group is not None:
            raise McpError("start_all() already called")
        self._task_group = anyio.create_task_group()
        await self._task_group.__aenter__()
        for rec in self._servers.values():
            if rec.state == "stopped":
                await self.start(rec.id)

    async def stop_all(self) -> None:
        """Request stop on every supervisor and await teardown.

        Each supervisor unwinds at its next checkpoint (park, backoff
        boundary, or loop head); the awaited task-group exit guarantees
        every ``aclose()`` finished before returning.
        """
        if self._task_group is None:
            return
        for rec in self._servers.values():
            rec.stop_requested = True
            rec.wake.set()
        task_group, self._task_group = self._task_group, None
        await task_group.__aexit__(None, None, None)

    async def start(self, id: str) -> None:
        """Spawn a stopped server's supervisor."""
        if self._task_group is None:
            raise McpError("manager not started — call start_all() first")
        rec = self._require(id)
        if rec.state != "stopped":
            raise McpError(f"server {id} already started (state={rec.state})")
        rec.stop_requested = False
        rec.wake = anyio.Event()  # drop any wake signal from a prior run
        rec.stopped = anyio.Event()  # fresh per supervisor run
        rec.spawned = True
        self._task_group.start_soon(self._supervise, rec)

    async def stop(self, id: str) -> None:
        """Request a supervisor stop; its ``finally`` block closes the client.

        Cooperative rather than cancellation-based: a live connection holds
        SDK cancel scopes opened in the supervisor task (transport and
        session), and cross-task cancellation delivered into that nesting
        corrupts anyio's per-task scope stack on teardown. The flag + wake
        give the same observable semantics: the supervisor unwinds at its
        next checkpoint and awaited joins happen via ``stop_all``. Stop
        wins over a concurrent ``restart`` (checked first on wake).
        """
        rec = self._require(id)
        rec.stop_requested = True
        rec.wake.set()

    async def retire(self, id: str) -> None:
        """Cooperative stop, AWAITED, then removal of the record (#172).

        Same cooperative mechanism as ``stop()`` — no cross-task
        cancellation. Unlike ``stop()``, this awaits the supervisor's
        teardown (the ``stopped`` event its ``finally`` sets) before
        deleting the record, so afterwards ``get_client``/``status_of``
        raise ``McpConfigError`` and the id is free for ``add()``.
        """
        rec = self._require(id)
        rec.stop_requested = True
        rec.wake.set()
        if rec.spawned:
            await rec.stopped.wait()
        del self._servers[id]

    async def restart(self, id: str) -> None:
        """Supervisor-driven restart cycle; resets the failure counter.

        The only exit from ``crashed``. From ``stopped`` →
        ``McpNotConnectedError``.
        """
        rec = self._require(id)
        if rec.state == "stopped":
            raise McpNotConnectedError(f"cannot restart {id}: not started")
        rec.cmd_restart = True
        rec.wake.set()

    async def _supervise(self, rec: _ManagedServer) -> None:
        """Task body wrapper: the ``finally`` teardown is the stop mechanism.

        ``aclose()`` must run **unshielded**: a live connection owns SDK
        cancel scopes entered by ``connect()`` in this task, and wrapping
        the teardown in any new scope (e.g. a shield) would violate
        anyio's LIFO scope nesting when the exit stack unwinds them.
        Stopping is cooperative (flag + wake), so nothing cancels this
        task mid-teardown in normal operation; task-group-level
        cancellation (app shutdown) simply propagates and the event loop
        reaps the subprocess.
        """
        try:
            await self._run_server_loop(rec)
        finally:
            try:
                await rec.client.aclose()
            except Exception:
                logger.exception("MCP teardown failed | id=%s", rec.id)
            self._set_state(rec, "stopped")
            rec.stopped.set()

    async def _run_server_loop(self, rec: _ManagedServer) -> None:
        """Supervision loop — the sole caller of rec.client lifecycle methods.

        Phases (spec state machine): initial connect → park on ``wake`` →
        restart cycles with exponential backoff → ``crashed`` parks until
        manual ``restart()``. Any unexpected exception is contained: logged,
        ``crashed``, parked — one server's bug never kills another's
        supervision and never loops silently.

        Backoff sleeps are wake-interruptible (#172): a set ``wake`` means
        "someone wants me to re-check now" (stop/restart); the durable
        ``stop_requested``/``cmd_restart`` flags are checked at the loop
        head, so consuming the doorbell here is safe. Without the re-arm,
        one stale wake would fire all remaining retries undelayed. Side
        benefit: ``stop_all()`` shutdown no longer waits out backoff delays.
        """
        started = False
        cmd = False
        while True:
            if rec.stop_requested:
                break
            try:
                if not started:
                    started = True
                    self._set_state(rec, "starting")
                    if await self._attempt_connect(rec):
                        self._mark_connected(rec, count_restart=False)
                        continue  # healthy: park on wake, not the restart path
                    self._set_state(rec, "restarting")
                elif rec.state in ("connected", "crashed"):
                    await rec.wake.wait()
                    rec.wake = anyio.Event()
                    if rec.stop_requested:
                        break
                    reason, cmd = rec.reason, rec.cmd_restart
                    rec.reason, rec.cmd_restart = None, False
                    if rec.state == "connected":
                        if anyio.current_time() >= rec.stable_deadline:
                            rec.consecutive_failures = 0
                        if reason == "timeout" and not cmd:
                            if await self._probe_ok(rec):
                                continue  # healthy-but-slow: keep serving
                    if cmd:
                        rec.consecutive_failures = 0
                    self._set_state(rec, "restarting")
                await rec.client.aclose()
                while rec.consecutive_failures < self._settings.restart_max_attempts:
                    if rec.stop_requested:
                        break  # stop wins over retrying; skips the else
                    rec.consecutive_failures += 1
                    delay = min(
                        self._settings.restart_base_delay_seconds
                        * 2 ** (rec.consecutive_failures - 1),
                        self._settings.restart_max_delay_seconds,
                    )
                    logger.warning(
                        "restarting MCP server | id=%s attempt=%s delay=%.2fs",
                        rec.id,
                        rec.consecutive_failures,
                        delay,
                    )
                    with anyio.move_on_after(delay):
                        await rec.wake.wait()
                    rec.wake = anyio.Event()
                    if await self._attempt_connect(rec):
                        if cmd:
                            # Manual restart fully resets the failure
                            # streak (spec: restart(id) resets the counter).
                            rec.consecutive_failures = 0
                        self._mark_connected(rec, count_restart=True)
                        break
                else:
                    logger.error(
                        "MCP server crashed | id=%s attempts=%s last_error=%s",
                        rec.id,
                        self._settings.restart_max_attempts,
                        rec.last_error,
                    )
                    self._set_state(rec, "crashed")
            except Exception:
                logger.exception(
                    "MCP supervisor failure contained | id=%s", rec.id
                )
                self._set_state(rec, "crashed")

    async def _attempt_connect(self, rec: _ManagedServer) -> bool:
        """One connect try; McpError failures recorded, never raised to the loop.

        Pushes the manager's current settings into the client first (issue #58)
        so reconnects adopt saved tuning without a forced restart.
        """
        rec.client.update_settings(self._settings)
        try:
            await rec.client.connect(rec.config)
        except McpError as exc:
            rec.last_error = str(exc)
            logger.warning("MCP connect failed | id=%s error=%s", rec.id, exc)
            return False
        return True

    async def _probe_ok(self, rec: _ManagedServer) -> bool:
        """Confirming ping within ``probe_timeout_seconds`` (spec: probe
        budget). True only if the server answered in budget."""
        try:
            with anyio.fail_after(self._settings.probe_timeout_seconds):
                return await rec.client.ping()
        except (TimeoutError, McpError):
            return False

    def _mark_connected(self, rec: _ManagedServer, *, count_restart: bool) -> None:
        if count_restart:
            rec.restart_count += 1
        rec.stable_deadline = (
            anyio.current_time() + self._settings.stabilization_seconds
        )
        self._set_state(rec, "connected")
