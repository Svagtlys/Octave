"""Tests for octave.pi_bridge.supervisor over fake transports (ADR 0005).

No processes or sockets: a scripted in-memory transport proves the
liveness state machine — lazy spawn, dedup, sticky crash, explicit
respawn, reaping policy, shutdown drain. Transport-specific behavior is
covered by test_pi_bridge_client.py (subprocess) and
test_pi_host_loopback.py (ws).
"""

import asyncio

import pytest

from octave.pi_bridge.client import PiRpcError
from octave.pi_bridge.supervisor import (
    PiSupervisor,
    SessionLiveness,
    SupervisedSession,
)


class FakeTransport:
    """In-memory PiTransport; scripted by the test via emit/kill."""

    def __init__(self, *, fail_start: bool = False) -> None:
        self.fail_start = fail_start
        self.on_line = lambda line: None
        self.on_exit = lambda rc: None
        self.started = False
        self._alive = False
        self._exited = False
        self.written: list[dict] = []
        self.closed = False
        self._stderr: tuple[str, ...] = ()
        self._pid = id(self) % 100000

    async def start(self) -> None:
        if self.fail_start:
            raise RuntimeError("simulated spawn failure")
        self.started = True
        self._alive = True

    def set_callbacks(self, *, on_line, on_exit) -> None:
        self.on_line = on_line
        self.on_exit = on_exit

    def write(self, record: dict) -> None:
        self.written.append(record)
        if record.get("type") == "get_state":
            self.emit(
                {
                    "id": record.get("id"),
                    "type": "response",
                    "command": "get_state",
                    "success": True,
                    "data": {"model": {"id": "fake-model"}},
                }
            )

    def emit(self, record: dict) -> None:
        import json

        self.on_line(json.dumps(record))

    async def kill(self, code: int = 1, stderr: tuple[str, ...] = ()) -> None:
        """Unclean death: exit callback fires with the given code."""
        self._alive = False
        self._exited = True
        self._stderr = stderr
        self.on_exit(code)

    async def close(self, grace: float = 30.0) -> None:
        self.closed = True
        self._alive = False  # intentional: on_exit NOT fired

    @property
    def alive(self) -> bool:
        return self._alive

    @property
    def pid(self) -> int | None:
        return self._pid if self._alive else None

    @property
    def stderr_tail(self) -> tuple[str, ...]:
        return self._stderr

    def describe(self) -> str:
        return "fake:" + hex(id(self))


def make_supervisor(**kw):
    created: list[FakeTransport] = []
    fail_start = kw.pop("fail_start", False)

    def factory(session_id: str) -> FakeTransport:
        t = FakeTransport(fail_start=fail_start)
        created.append(t)
        return t

    events: list[SupervisedSession] = []
    sup = PiSupervisor(
        transport_factory=factory,
        on_state_change=lambda s: events.append(
            SupervisedSession(
                session_id=s.session_id,
                liveness=s.liveness,
                pid=s.pid,
                crash_info=s.crash_info,
                spawn_error=s.spawn_error,
            )
        ),
        **kw,
    )
    return sup, created, events


async def test_lazy_spawn_and_live_state() -> None:
    sup, created, events = make_supervisor()
    assert sup.status("s1") is None
    sess = await sup.get_or_spawn("s1")
    assert sess.liveness is SessionLiveness.LIVE
    assert len(created) == 1
    assert events[0].liveness is SessionLiveness.SPAWNING
    assert events[-1].liveness is SessionLiveness.LIVE
    await sup.shutdown()


async def test_concurrent_get_or_spawn_spawns_once() -> None:
    sup, created, _ = make_supervisor()
    results = await asyncio.gather(
        *(sup.get_or_spawn("s1") for _ in range(5))
    )
    assert len(created) == 1
    assert all(r.liveness is SessionLiveness.LIVE for r in results)
    await sup.shutdown()


async def test_command_passthrough() -> None:
    sup, created, _ = make_supervisor()
    await sup.get_or_spawn("s1")
    data = await sup.command("s1", "get_state")
    assert data == {"model": {"id": "fake-model"}}
    assert any(r["type"] == "get_state" for r in created[0].written)
    await sup.shutdown()


async def test_crash_is_sticky_state_then_explicit_respawn() -> None:
    sup, created, events = make_supervisor()
    await sup.get_or_spawn("s1")
    await created[0].kill(code=137, stderr=("segfaulted",))
    sess = sup.status("s1")
    assert sess.liveness is SessionLiveness.CRASHED
    assert "137" in sess.crash_info and "segfaulted" in sess.crash_info

    # Commands must not silently revive a crashed session.
    with pytest.raises(PiRpcError, match="crashed"):
        await sup.command("s1", "get_state")
    assert len(created) == 1

    revived = await sup.respawn("s1")
    assert revived.liveness is SessionLiveness.LIVE
    assert len(created) == 2
    await sup.shutdown()


async def test_stop_is_clean_not_crash() -> None:
    sup, created, events = make_supervisor()
    await sup.get_or_spawn("s1")
    await sup.stop("s1")
    sess = sup.status("s1")
    assert sess.liveness is SessionLiveness.STOPPED
    assert created[0].closed
    assert all(e.liveness is not SessionLiveness.CRASHED for e in events)
    # Stop is idempotent.
    await sup.stop("s1")
    await sup.shutdown()


async def test_reaper_reaps_idle_but_not_busy() -> None:
    sup, created, _ = make_supervisor(idle_timeout=0.25, reap_interval=0.05)
    sup.start_reaper()
    await sup.get_or_spawn("s1")

    # Activity refreshes the idle clock.
    await asyncio.sleep(0.15)
    created[0].emit({"type": "message_update", "assistantMessageEvent": {}})
    await asyncio.sleep(0.15)
    assert sup.status("s1").liveness is SessionLiveness.LIVE

    # Silence past the timeout: reaped.
    await asyncio.sleep(0.3)
    assert sup.status("s1").liveness is SessionLiveness.STOPPED
    assert created[0].closed
    await sup.shutdown()


async def test_spawn_failure_is_failed_state() -> None:
    sup, _created, _events = make_supervisor(fail_start=True)
    with pytest.raises(PiRpcError, match="spawn failed"):
        await sup.get_or_spawn("s1")
    sess = sup.status("s1")
    assert sess.liveness is SessionLiveness.FAILED
    assert "simulated spawn failure" in sess.spawn_error
    # Sticky until respawn, which will fail again here — but reachably.
    with pytest.raises(PiRpcError):
        await sup.command("s1", "get_state")
    with pytest.raises(PiRpcError, match="spawn failed"):
        await sup.respawn("s1")
    await sup.shutdown()


async def test_events_update_activity_and_pass_through_supervisor_only() -> None:
    sup, created, _ = make_supervisor()
    await sup.get_or_spawn("s1")
    before = sup.status("s1").last_activity
    await asyncio.sleep(0.02)
    created[0].emit({"type": "agent_settled"})
    assert sup.status("s1").last_activity > before
    await sup.shutdown()


async def test_shutdown_drains_all_sessions() -> None:
    sup, created, _ = make_supervisor()
    await sup.get_or_spawn("s1")
    await sup.get_or_spawn("s2")
    assert len(sup.live_sessions()) == 2
    await sup.shutdown()
    assert sup.live_sessions() == []
    assert all(t.closed for t in created)
    with pytest.raises(PiRpcError, match="shutting down"):
        await sup.get_or_spawn("s3")


async def test_async_transport_factory_supported() -> None:
    """Composition (P1-7) resolves per-session config from the DB: the
    factory may be a coroutine function."""
    created: list[FakeTransport] = []

    async def factory(session_id: str) -> FakeTransport:
        await asyncio.sleep(0.01)  # simulate DB read
        t = FakeTransport()
        created.append(t)
        return t

    sup = PiSupervisor(transport_factory=factory)
    sess = await sup.get_or_spawn("s1")
    assert sess.liveness is SessionLiveness.LIVE
    assert len(created) == 1
    await sup.shutdown()


async def test_async_factory_failure_marks_failed() -> None:
    async def factory(session_id: str) -> FakeTransport:
        raise RuntimeError("no such runner")

    sup = PiSupervisor(transport_factory=factory)
    with pytest.raises(PiRpcError, match="spawn failed"):
        await sup.get_or_spawn("s1")
    assert sup.status("s1").liveness is SessionLiveness.FAILED
    assert "no such runner" in sup.status("s1").spawn_error
    await sup.shutdown()
