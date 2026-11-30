"""FleetSynchronizer — real manager (FakeFactory) + real registry.

Rows are in-memory ``McpServer`` ORM objects (never session-attached;
``to_server_config`` only reads attributes). Full-reconciliation posture:
the row set is the sole source of truth (issue #172 spec).
"""

import anyio

from octave.db.models import McpServer
from octave.mcp.config import StdioConfig
from octave.mcp.errors import McpError
from octave.mcp.manager import McpServerManager
from octave.mcp.registry import ToolRegistry
from octave.mcp.sync import FleetSynchronizer, SyncReport
from tests.mcp.test_manager import _CONFIG, FAST, FakeFactory, wait_for


def _row(
    id: str, *, name: str = "srv", enabled: bool = True, command: str = "fake-server"
) -> McpServer:
    return McpServer(
        id=id,
        name=name,
        enabled=enabled,
        transport="stdio",
        command=command,
        args=[],
        env={},
        url=None,
        headers=None,
    )


class Harness:
    """Boot a fleet with `ids` (name 'srv' each), yield sync + handles."""

    def __init__(self, ids: tuple[str, ...] = ()) -> None:
        self.factory = FakeFactory()
        self.manager = McpServerManager(settings=FAST, client_factory=self.factory)
        self.registry = ToolRegistry(manager=self.manager)
        self.sync = FleetSynchronizer(manager=self.manager, registry=self.registry)
        self.ids = ids

    async def __aenter__(self) -> "Harness":
        for server_id in self.ids:
            self.manager.register(id=server_id, name="srv", config=_CONFIG)
        await self.manager.start_all()
        await self.registry.start()
        for server_id in self.ids:
            await wait_for(self.manager, server_id, lambda s: s.state == "connected")
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.registry.stop()
        await self.manager.stop_all()


async def test_add_new_server() -> None:
    async with Harness() as h:
        report = await h.sync.sync_rows([_row("x", name="X")])
        assert report.started == ("x",)
        assert report.failed == ()
        status = await _wait_state(h.manager, "x", "connected")
        assert status.name == "X"
        inventory = await h.registry.inventory()
        assert [i.server_id for i in inventory] == ["x"]


async def test_stop_removed_server() -> None:
    async with Harness(("a",)) as h:
        report = await h.sync.sync_rows([])
        assert report.stopped == ("a",)
        assert h.manager.status() == []


async def test_stop_disabled_row() -> None:
    async with Harness(("a",)) as h:
        report = await h.sync.sync_rows([_row("a", enabled=False)])
        assert report.stopped == ("a",)
        assert h.manager.status() == []


async def test_replace_on_config_change() -> None:
    async with Harness(("a",)) as h:
        report = await h.sync.sync_rows([_row("a", command="new-binary")])
        assert report.replaced == ("a",)
        assert len(h.factory.clients) == 2  # a fresh client was built
        assert h.factory.clients[0].aclose_calls >= 1  # old one closed
        await _wait_state(h.manager, "a", "connected")
        assert h.manager.fleet_configs()["a"] == StdioConfig(command="new-binary")


async def test_rename_only_no_reconnect() -> None:
    async with Harness(("a",)) as h:
        report = await h.sync.sync_rows([_row("a", name="Renamed")])
        assert report.renamed == ("a",)
        assert h.manager.status_of("a").name == "Renamed"
        assert h.factory.clients[0].aclose_calls == 0


async def test_equal_row_unchanged() -> None:
    async with Harness(("a",)) as h:
        report = await h.sync.sync_rows([_row("a", name="srv")])
        assert report.unchanged == ("a",)
        assert (report.started, report.stopped, report.replaced, report.renamed) == (
            (), (), (), (),
        )


async def test_second_sync_is_all_unchanged() -> None:
    async with Harness(("a",)) as h:
        rows = [_row("a", name="srv"), _row("b", name="B")]
        await h.sync.sync_rows(rows)
        report = await h.sync.sync_rows(rows)
        assert report.unchanged == ("a", "b")


async def test_corrupt_row_skipped() -> None:
    bad = _row("bad")
    bad.transport = "carrier-pigeon"  # bypasses write-side validation
    async with Harness() as h:
        report = await h.sync.sync_rows([bad, _row("ok", name="Ok")])
        assert report.skipped == ("bad",)
        assert report.started == ("ok",)


async def test_failure_in_one_op_does_not_abort_sync() -> None:
    class ExplodingAdd(McpServerManager):
        async def add(self, *, id: str, name: str, config: object) -> None:
            if id == "boom":
                raise McpError("kaboom")
            await super().add(id=id, name=name, config=config)  # type: ignore[arg-type]

    factory = FakeFactory()
    manager = ExplodingAdd(settings=FAST, client_factory=factory)
    registry = ToolRegistry(manager=manager)
    sync = FleetSynchronizer(manager=manager, registry=registry)
    await manager.start_all()
    await registry.start()
    try:
        report = await sync.sync_rows([_row("boom"), _row("ok", name="Ok")])
        assert report.failed == ("boom",)
        assert report.started == ("ok",)
    finally:
        await registry.stop()
        await manager.stop_all()


async def test_sync_report_defaults_empty() -> None:
    assert SyncReport() == SyncReport((), (), (), (), (), (), ())


# --- apply_row / remove_row: single-server verbs (issue #48) ---


async def test_apply_row_starts_absent_server() -> None:
    async with Harness() as h:
        await h.sync.apply_row(_row("x", name="X"))
        await _wait_state(h.manager, "x", "connected")
        inventory = await h.registry.inventory()
        assert [i.server_id for i in inventory] == ["x"]


async def test_apply_row_replaces_on_config_change() -> None:
    async with Harness(("a",)) as h:
        await h.sync.apply_row(_row("a", command="new-binary"))
        assert len(h.factory.clients) == 2
        assert h.factory.clients[0].aclose_calls >= 1
        await _wait_state(h.manager, "a", "connected")
        assert h.manager.fleet_configs()["a"].command == "new-binary"


async def test_apply_row_renames_in_place() -> None:
    async with Harness(("a",)) as h:
        await h.sync.apply_row(_row("a", name="Renamed"))
        assert h.manager.status_of("a").name == "Renamed"
        assert h.factory.clients[0].aclose_calls == 0


async def test_apply_row_equal_row_is_noop() -> None:
    async with Harness(("a",)) as h:
        clients_before = len(h.factory.clients)
        await h.sync.apply_row(_row("a", name="srv"))
        assert len(h.factory.clients) == clients_before


async def test_apply_row_disabled_stops_running_server() -> None:
    async with Harness(("a",)) as h:
        await h.sync.apply_row(_row("a", enabled=False))
        assert h.manager.status() == []


async def test_apply_row_disabled_absent_is_noop() -> None:
    async with Harness() as h:
        await h.sync.apply_row(_row("ghost", enabled=False))
        assert h.manager.status() == []


async def test_remove_row_stops_and_forgets() -> None:
    async with Harness(("a",)) as h:
        await h.sync.remove_row("a")
        assert h.manager.status() == []


async def test_remove_row_absent_is_noop() -> None:
    async with Harness() as h:
        await h.sync.remove_row("ghost")  # must not raise


async def test_apply_row_serializes_against_full_sync() -> None:
    """Concurrent apply_row + sync_rows never double-starts a server."""
    async with Harness() as h:
        async with anyio.create_task_group() as tg:
            tg.start_soon(h.sync.apply_row, _row("x", name="X"))
            tg.start_soon(h.sync.sync_rows, [_row("x", name="X")])
        await _wait_state(h.manager, "x", "connected")
        # Exactly one supervisor entry for "x", whichever order won.
        assert [s.id for s in h.manager.status() if s.id == "x"] == ["x"]
        assert len(h.factory.clients) == 1


async def _wait_state(
    manager: McpServerManager, server_id: str, state: str
) -> object:
    with anyio.fail_after(2.0):
        while True:
            try:
                status = manager.status_of(server_id)
            except Exception:
                await anyio.sleep(0.01)
                continue
            if status.state == state:
                return status
            await anyio.sleep(0.01)
