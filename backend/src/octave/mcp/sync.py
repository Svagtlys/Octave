"""Runtime reconciliation of persisted MCP config to the live fleet (#172).

Role (design spec): the composition-layer service that diffs
``McpConfigStore`` rows (the sole source of truth — full reconciliation:
fleet entries without a DB row are retired too) against the running
``McpServerManager`` and drives the mutation verbs: ``add``/``retire``/
``rename`` on the manager, ``attach``/``detach`` on the registry.

Posture: per-row corrupt skip (boot's posture, decision #21 extended to
sync); per-operation failure containment (one bad server never aborts the
fleet); one ``anyio.Lock`` serializes concurrent syncs. Reports carry ids
only — configs hold secrets and never leave the mcp plane.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

import anyio

from octave.db.models import McpServer
from octave.mcp.config_store import McpServerEntry, to_server_config
from octave.mcp.errors import McpConfigError
from octave.mcp.manager import McpServerManager
from octave.mcp.registry import ToolRegistry

__all__ = ["FleetSynchronizer", "SyncReport"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncReport:
    """Outcome of one reconciliation pass — ids only, never configs."""

    started: tuple[str, ...] = ()
    stopped: tuple[str, ...] = ()
    replaced: tuple[str, ...] = ()
    renamed: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()


class FleetSynchronizer:
    """Diff persisted MCP server config against the live fleet, apply."""

    def __init__(self, *, manager: McpServerManager, registry: ToolRegistry) -> None:
        self._manager = manager
        self._registry = registry
        self._lock = anyio.Lock()

    async def sync_rows(self, rows: Sequence[McpServer]) -> SyncReport:
        """Reconcile the fleet to ``rows`` (ALL rows; ``enabled=False``
        means "must not run"). Serialized against concurrent syncs."""
        async with self._lock:
            return await self._sync_locked(rows)

    async def _sync_locked(self, rows: Sequence[McpServer]) -> SyncReport:
        desired: dict[str, McpServerEntry] = {}
        skipped: list[str] = []
        for row in rows:
            try:
                config = to_server_config(row)
            except McpConfigError as exc:
                logger.error("MCP sync: skipping corrupt row id=%s: %s", row.id, exc)
                skipped.append(row.id)
                continue
            desired[row.id] = McpServerEntry(
                id=row.id, name=row.name, enabled=row.enabled, config=config
            )

        live = {status.id: status for status in self._manager.status()}
        live_configs = self._manager.fleet_configs()

        to_stop = [i for i in live if i not in desired or not desired[i].enabled]
        to_replace = [
            i
            for i, e in desired.items()
            if e.enabled and i in live and live_configs[i] != e.config
        ]
        to_add = [i for i, e in desired.items() if e.enabled and i not in live]
        to_rename = [
            i
            for i, e in desired.items()
            if e.enabled
            and i in live
            and i not in to_replace
            and live[i].name != e.name
        ]
        touched = set(to_stop) | set(to_replace) | set(to_add) | set(to_rename)
        unchanged = [i for i in live if i not in touched]

        started: list[str] = []
        stopped: list[str] = []
        replaced: list[str] = []
        renamed: list[str] = []
        failed: list[str] = []

        # Stops first, then replaces, renames, adds — deterministic order.
        for id in to_stop:
            try:
                self._registry.detach(id)
                await self._manager.retire(id)
                stopped.append(id)
            except Exception:
                logger.exception("MCP sync: failed to stop id=%s", id)
                failed.append(id)
        for id in to_replace:
            try:
                self._registry.detach(id)
                await self._manager.retire(id)
                entry = desired[id]
                await self._manager.add(id=id, name=entry.name, config=entry.config)
                self._registry.attach(id)
                replaced.append(id)
            except Exception:
                logger.exception("MCP sync: failed to replace id=%s", id)
                failed.append(id)
        for id in to_rename:
            try:
                self._manager.rename(id, desired[id].name)
                renamed.append(id)
            except Exception:
                logger.exception("MCP sync: failed to rename id=%s", id)
                failed.append(id)
        for id in to_add:
            try:
                entry = desired[id]
                await self._manager.add(id=id, name=entry.name, config=entry.config)
                self._registry.attach(id)
                started.append(id)
            except Exception:
                logger.exception("MCP sync: failed to start id=%s", id)
                failed.append(id)

        return SyncReport(
            started=tuple(started),
            stopped=tuple(stopped),
            replaced=tuple(replaced),
            renamed=tuple(renamed),
            unchanged=tuple(unchanged),
            skipped=tuple(skipped),
            failed=tuple(failed),
        )
