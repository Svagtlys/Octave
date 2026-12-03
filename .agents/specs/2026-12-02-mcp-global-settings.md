# MCP Global Settings Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give owners a Settings-panel card to tune MCP global defaults (default transport, request/initialize timeouts, restart backoff trio), persisted in a singleton DB row with env fallback and lazy apply to the live fleet.

**Architecture:** Mirror the #57 inference-settings precedent — a `mcp_global_config` singleton table + `McpGlobalConfigStore` (never commits), a `routes/settings_mcp.py` surface (`GET`/`PUT /api/settings/mcp`), and a `McpServerManager.update_settings()` seam so saved values flow to new servers and future reconnects without forced restarts. `mcp_lifespan` gains DB-precedent boot. Frontend adds a second Card to `SettingsView` and seeds `McpServerForm`'s transport from the saved default.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2.0 async, Alembic, Pydantic v2, pytest/pytest-asyncio; React 19, TypeScript, Vite, vitest + testing-library.

**Spec:** [`.agents/specs/2026-12-02-mcp-global-settings-design.md`](./2026-12-02-mcp-global-settings-design.md) · Branch `feature/mcp-global-settings` · Draft PR #179

**Commands (run from repo root):**
- Backend tests: `cd backend && uv run pytest <path> -v`
- Frontend tests: `cd frontend && npm run test -- <pattern>`
- Migration autogenerate (only if needed): `cd backend && uv run alembic revision` (we hand-write to control the chain).

---

## File Structure

**Backend — create:**
- `backend/src/octave/mcp/global_config_store.py` — `McpGlobalConfigEntry` + `McpGlobalConfigStore` (plane store, never commits).
- `backend/src/octave/routes/settings_mcp.py` — `GET`/`PUT /api/settings/mcp`.
- `backend/src/octave/db/migrations/versions/b4d7e2f9a1c3_mcp_global_config.py` — table create.
- `backend/tests/mcp/test_global_config_store.py`
- `backend/tests/routes/test_mcp_settings_routes.py`

**Backend — modify:**
- `backend/src/octave/db/models/mcp.py` — add `McpGlobalConfig` model.
- `backend/src/octave/db/models/__init__.py` — export `McpGlobalConfig`.
- `backend/src/octave/mcp/client.py` — add `McpClient.update_settings()`.
- `backend/src/octave/mcp/manager.py` — `settings` property, `update_settings()`, per-iteration settings read, reconnect push, lazy default factory.
- `backend/src/octave/mcp/lifespan.py` — DB-precedent settings at boot.
- `backend/src/octave/mcp/__init__.py` — export store symbols.
- `backend/src/octave/app.py` — mount `settings_mcp_router`.
- `backend/src/octave/routes/mcp_servers.py` — test-connection uses `manager.settings`.
- `backend/tests/mcp/test_manager.py` — settings-swap + reconnect-push tests.
- `backend/tests/mcp/test_client.py` — `update_settings` test.
- `backend/tests/mcp/test_lifespan.py` — DB-precedence boot tests.
- `backend/tests/db/test_models.py` — `McpGlobalConfig` shape test.

**Frontend — create:**
- `frontend/src/lib/api/mcpSettings.ts`
- `frontend/src/views/McpSettingsCard.tsx`
- `frontend/src/views/McpSettingsCard.module.css`
- `frontend/tests/mcpSettings.test.ts`
- `frontend/tests/McpSettingsCard.test.tsx`

**Frontend — modify:**
- `frontend/src/views/SettingsView.tsx` — mount `<McpSettingsCard />`.
- `frontend/src/views/McpServerForm.tsx` — seed transport from saved default in create mode.

---

## Task 1: `McpGlobalConfig` ORM model + export

**Files:**
- Modify: `backend/src/octave/db/models/mcp.py`
- Modify: `backend/src/octave/db/models/__init__.py`
- Test: `backend/tests/db/test_models.py`

- [ ] **Step 1: Write the failing test** — append to `backend/tests/db/test_models.py`

```python
def test_mcp_global_config_table_shape():
    from octave.db.models import McpGlobalConfig

    table = McpGlobalConfig.__table__
    assert table.name == "mcp_global_config"
    assert table.c.id.primary_key
    assert table.c.default_transport.nullable is False
    assert table.c.request_timeout_seconds.nullable is False
    assert table.c.initialize_timeout_seconds.nullable is False
    assert table.c.restart_base_delay_seconds.nullable is False
    assert table.c.restart_max_delay_seconds.nullable is False
    assert table.c.restart_max_attempts.nullable is False
    constraint_names = {c.name for c in table.constraints}
    assert "ck_mcp_global_config_transport" in constraint_names
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/db/test_models.py::test_mcp_global_config_table_shape -v`
Expected: FAIL — `ImportError: cannot import name 'McpGlobalConfig'`.

- [ ] **Step 3: Add the model** — append to `backend/src/octave/db/models/mcp.py` (after `McpServer`, before `McpToolTagDef` is fine; add `Float`, `Integer` to the sqlalchemy import line 9)

Change line 9 import to:
```python
from sqlalchemy import JSON, Boolean, CheckConstraint, Float, Integer, Text, UniqueConstraint
```

Change `__all__` (line 14) to:
```python
__all__ = ["McpGlobalConfig", "McpServer", "McpToolTagDef"]
```

Append the model class:
```python
class McpGlobalConfig(Base):
    """MCP plane-wide defaults (issue #58). Singleton row (id = "default"):
    existence means "saved via Settings"; absence means "fall back to
    ``McpSettings`` env". No secrets — every field is non-sensitive."""

    __tablename__ = "mcp_global_config"
    __table_args__ = (
        CheckConstraint(
            "transport IN ('stdio', 'http')",
            name="ck_mcp_global_config_transport",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    """Fixed singleton id ``"default"`` — the store never generates ids."""
    transport: Mapped[str] = mapped_column(Text, nullable=False)
    """``stdio | http`` — UI pre-selection for new servers."""
    request_timeout_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    initialize_timeout_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    restart_base_delay_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    restart_max_delay_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    restart_max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
```

> NOTE: the DB column is `transport`; the HTTP/UI field is `default_transport`. The store maps between them (Task 2).

- [ ] **Step 4: Export the model** — in `backend/src/octave/db/models/__init__.py`, change line 13 and add to the module's `__all__`

Change line 13 to:
```python
from octave.db.models.mcp import McpGlobalConfig, McpServer, McpToolTagDef
```
Add `"McpGlobalConfig"` to that file's `__all__` list (alphabetically near the other entries).

- [ ] **Step 5: Run test to verify it passes**

Run: `cd backend && uv run pytest tests/db/test_models.py::test_mcp_global_config_table_shape -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/db/models/mcp.py backend/src/octave/db/models/__init__.py backend/tests/db/test_models.py
git commit -m "feat(db): add McpGlobalConfig singleton model (#58)"
```

---

## Task 2: Alembic migration for `mcp_global_config`

**Files:**
- Create: `backend/src/octave/db/migrations/versions/b4d7e2f9a1c3_mcp_global_config.py`
- Test: `backend/tests/db/test_migrations.py`

- [ ] **Step 1: Write the failing test** — append to `backend/tests/db/test_migrations.py` (follow that file's existing upgrade fixture; inspect the created table via SQLAlchemy inspector). If the file exposes a helper that runs `upgrade()` to head against a temp DB, reuse it; otherwise use this self-contained test:

```python
async def test_mcp_global_config_migration_creates_table(tmp_path):
    from sqlalchemy import inspect
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from octave.db._bootstrap import create_sqlite_engine
    from octave.db.migrations import upgrade

    url = f"sqlite:///{tmp_path / 'mig.db'}"
    engine = create_sqlite_engine(url)
    await upgrade(url)
    async with engine.connect() as conn:
        tables = await conn.run_sync(lambda c: inspect(c).get_table_names())
    assert "mcp_global_config" in tables
    await engine.dispose()
```

> If `upgrade()` in this repo takes a session/engine rather than a URL, mirror the exact call used by existing migration tests in this file (read the top of the file first and copy the invocation form).

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/db/test_migrations.py -k mcp_global_config -v`
Expected: FAIL — table `mcp_global_config` not present.

- [ ] **Step 3: Write the migration** — create `backend/src/octave/db/migrations/versions/b4d7e2f9a1c3_mcp_global_config.py`

```python
"""mcp global config singleton table

Revision ID: b4d7e2f9a1c3
Revises: e3f7a1b9c4d6
Create Date: 2026-12-02
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'b4d7e2f9a1c3'
down_revision: str | None = 'e3f7a1b9c4d6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'mcp_global_config',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('transport', sa.Text(), nullable=False),
        sa.Column('request_timeout_seconds', sa.Float(), nullable=False),
        sa.Column('initialize_timeout_seconds', sa.Float(), nullable=False),
        sa.Column('restart_base_delay_seconds', sa.Float(), nullable=False),
        sa.Column('restart_max_delay_seconds', sa.Float(), nullable=False),
        sa.Column('restart_max_attempts', sa.Integer(), nullable=False),
        sa.Column('created_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.Column('updated_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint(
            "transport IN ('stdio', 'http')",
            name='ck_mcp_global_config_transport',
        ),
    )


def downgrade() -> None:
    op.drop_table('mcp_global_config')
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd backend && uv run pytest tests/db/test_migrations.py -k mcp_global_config -v`
Expected: PASS.

- [ ] **Step 5: Verify the chain head is single**

Run: `cd backend && uv run alembic heads`
Expected: exactly one head — `b4d7e2f9a1c3`.

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/db/migrations/versions/b4d7e2f9a1c3_mcp_global_config.py backend/tests/db/test_migrations.py
git commit -m "feat(db): migration for mcp_global_config table (#58)"
```

---

## Task 3: `McpGlobalConfigStore` + entry projection

**Files:**
- Create: `backend/src/octave/mcp/global_config_store.py`
- Modify: `backend/src/octave/mcp/__init__.py`
- Test: `backend/tests/mcp/test_global_config_store.py`

- [ ] **Step 1: Write the failing test** — create `backend/tests/mcp/test_global_config_store.py`

```python
"""McpGlobalConfigStore (issue #58): singleton get/upsert + McpSettings projection."""

import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base
from octave.mcp.config import McpSettings
from octave.mcp.global_config_store import (
    SINGLETON_ID,
    McpGlobalConfigEntry,
    McpGlobalConfigStore,
)

FIELDS = dict(
    default_transport="http",
    request_timeout_seconds=12.5,
    initialize_timeout_seconds=8.0,
    restart_base_delay_seconds=2.0,
    restart_max_delay_seconds=90.0,
    restart_max_attempts=7,
)


@pytest_asyncio.fixture
async def session(tmp_path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'store.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as sess:
        yield sess
    await engine.dispose()


async def test_get_returns_none_when_absent(session):
    assert await McpGlobalConfigStore(session).get() is None


async def test_upsert_inserts_then_updates_full_replace(session):
    store = McpGlobalConfigStore(session)
    created = await store.upsert(**FIELDS)
    assert created.id == SINGLETON_ID
    assert created.default_transport == "http"
    assert created.restart_max_attempts == 7

    updated = await store.upsert(**{**FIELDS, "default_transport": "stdio"})
    assert updated.default_transport == "stdio"
    assert (await store.get()).default_transport == "stdio"


async def test_to_mcp_settings_projects_and_keeps_env_only_defaults(session):
    entry = await McpGlobalConfigStore(session).upsert(**FIELDS)
    settings = entry.to_mcp_settings()
    assert isinstance(settings, McpSettings)
    assert settings.request_timeout_seconds == 12.5
    assert settings.initialize_timeout_seconds == 8.0
    assert settings.restart_base_delay_seconds == 2.0
    assert settings.restart_max_delay_seconds == 90.0
    assert settings.restart_max_attempts == 7
    # env-only knobs untouched by the projection keep McpSettings defaults
    assert settings.list_tools_max_pages == McpSettings().list_tools_max_pages
    assert settings.probe_timeout_seconds == McpSettings().probe_timeout_seconds
    assert settings.stabilization_seconds == McpSettings().stabilization_seconds


async def test_entry_repr_has_no_secrets(session):
    entry = await McpGlobalConfigStore(session).upsert(**FIELDS)
    assert isinstance(entry, McpGlobalConfigEntry)
    assert "http" in repr(entry)  # non-sensitive, visible for debugging
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/mcp/test_global_config_store.py -v`
Expected: FAIL — `ModuleNotFoundError: octave.mcp.global_config_store`.

- [ ] **Step 3: Write the store** — create `backend/src/octave/mcp/global_config_store.py`

```python
"""MCP global config persistence — the singleton ``mcp_global_config`` row.

Plane-owned store (the InferenceConfigStore pattern, issue #58): one
``AsyncSession`` per instance, **never commits** — routes own transaction
boundaries. No secrets here; every field is a non-sensitive tuning knob.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import McpGlobalConfig
from octave.mcp.config import McpSettings

__all__ = ["SINGLETON_ID", "McpGlobalConfigEntry", "McpGlobalConfigStore"]

SINGLETON_ID = "default"
"""Fixed PK — there is exactly one global MCP config."""


@dataclass(frozen=True)
class McpGlobalConfigEntry:
    """The saved global config, ready to project into ``McpSettings``."""

    default_transport: str
    request_timeout_seconds: float
    initialize_timeout_seconds: float
    restart_base_delay_seconds: float
    restart_max_delay_seconds: float
    restart_max_attempts: int

    def to_mcp_settings(self) -> McpSettings:
        """The single projection point. The three env-only knobs
        (``list_tools_max_pages``/``probe_timeout_seconds``/
        ``stabilization_seconds``) keep their ``McpSettings`` defaults."""
        return McpSettings(
            request_timeout_seconds=self.request_timeout_seconds,
            initialize_timeout_seconds=self.initialize_timeout_seconds,
            restart_base_delay_seconds=self.restart_base_delay_seconds,
            restart_max_delay_seconds=self.restart_max_delay_seconds,
            restart_max_attempts=self.restart_max_attempts,
        )


def _to_entry(row: McpGlobalConfig) -> McpGlobalConfigEntry:
    return McpGlobalConfigEntry(
        default_transport=row.transport,
        request_timeout_seconds=row.request_timeout_seconds,
        initialize_timeout_seconds=row.initialize_timeout_seconds,
        restart_base_delay_seconds=row.restart_base_delay_seconds,
        restart_max_delay_seconds=row.restart_max_delay_seconds,
        restart_max_attempts=row.restart_max_attempts,
    )


class McpGlobalConfigStore:
    """CRUD over the singleton ``mcp_global_config`` row. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self) -> McpGlobalConfigEntry | None:
        row = await self._session.get(McpGlobalConfig, SINGLETON_ID)
        return None if row is None else _to_entry(row)

    async def upsert(
        self,
        *,
        default_transport: str,
        request_timeout_seconds: float,
        initialize_timeout_seconds: float,
        restart_base_delay_seconds: float,
        restart_max_delay_seconds: float,
        restart_max_attempts: int,
    ) -> McpGlobalConfigEntry:
        """Insert or fully replace the singleton (every field always provided)."""
        values = {
            "transport": default_transport,
            "request_timeout_seconds": request_timeout_seconds,
            "initialize_timeout_seconds": initialize_timeout_seconds,
            "restart_base_delay_seconds": restart_base_delay_seconds,
            "restart_max_delay_seconds": restart_max_delay_seconds,
            "restart_max_attempts": restart_max_attempts,
        }
        row = await self._session.get(McpGlobalConfig, SINGLETON_ID)
        if row is None:
            row = McpGlobalConfig(id=SINGLETON_ID, **values)
            self._session.add(row)
        else:
            for column, value in values.items():
                setattr(row, column, value)
        await self._session.flush()
        return _to_entry(row)
```

- [ ] **Step 4: Export from the plane package** — in `backend/src/octave/mcp/__init__.py`, add the import and `__all__` entries near the existing `config_store` import (line ~10):

```python
from octave.mcp.global_config_store import (
    McpGlobalConfigEntry,
    McpGlobalConfigStore,
)
```
Add `"McpGlobalConfigEntry"` and `"McpGlobalConfigStore"` to that file's `__all__`.

- [ ] **Step 5: Run test to verify it passes**

Run: `cd backend && uv run pytest tests/mcp/test_global_config_store.py -v`
Expected: PASS (4 tests).

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/mcp/global_config_store.py backend/src/octave/mcp/__init__.py backend/tests/mcp/test_global_config_store.py
git commit -m "feat(mcp): McpGlobalConfigStore singleton + McpSettings projection (#58)"
```

---

## Task 4: `McpClient.update_settings()`

**Files:**
- Modify: `backend/src/octave/mcp/client.py`
- Test: `backend/tests/mcp/test_client.py`

- [ ] **Step 1: Write the failing test** — append to `backend/tests/mcp/test_client.py`

```python
def test_update_settings_swaps_held_settings():
    from octave.mcp.client import McpClient
    from octave.mcp.config import McpSettings

    a = McpSettings(request_timeout_seconds=1.0)
    b = McpSettings(request_timeout_seconds=99.0)
    client = McpClient(settings=a)
    assert client._settings is a
    client.update_settings(b)
    assert client._settings is b
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/mcp/test_client.py::test_update_settings_swaps_held_settings -v`
Expected: FAIL — `AttributeError: 'McpClient' object has no attribute 'update_settings'`.

- [ ] **Step 3: Add the method** — in `backend/src/octave/mcp/client.py`, add a method to `McpClient` (place it right after `__init__`, near line 187). All timeout reads in this class already read `self._settings.<field>` per-operation (client.py:233, 300, 392, 616) — none capture the value at construction — so swapping the reference is safe:

```python
    def update_settings(self, settings: McpSettings) -> None:
        """Swap the held settings reference (issue #58, lazy apply).

        Safe because every timeout/budget read in this class goes through
        ``self._settings.<field>`` at operation time — nothing captures a
        scalar at construction. Already-in-flight operations keep the old
        budget; the next operation uses the new one.
        """
        self._settings = settings
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd backend && uv run pytest tests/mcp/test_client.py::test_update_settings_swaps_held_settings -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/mcp/client.py backend/tests/mcp/test_client.py
git commit -m "feat(mcp): McpClient.update_settings for lazy apply (#58)"
```

---

## Task 5: `McpServerManager` settings seam (property, `update_settings`, lazy factory, reconnect push)

**Files:**
- Modify: `backend/src/octave/mcp/manager.py`
- Test: `backend/tests/mcp/test_manager.py`

- [ ] **Step 1: Write the failing tests** — append to `backend/tests/mcp/test_manager.py` (reuses `FakeFactory`, `FAST`, `_CONFIG` already at top of the file)

```python
async def test_update_settings_swaps_property():
    other = McpSettings(request_timeout_seconds=42.0)
    manager = McpServerManager(settings=FAST, client_factory=FakeFactory())
    assert manager.settings is FAST
    manager.update_settings(other)
    assert manager.settings is other


async def test_reconnect_pushes_current_settings_into_client():
    """A save after boot (update_settings) reaches the existing client on its
    next reconnect — the approved lazy-apply semantics."""
    factory = FakeFactory()
    manager = McpServerManager(settings=FAST, client_factory=factory)
    manager.register(id="s1", name="S1", config=_CONFIG)
    await manager.start_all()
    try:
        await wait_for(manager, "s1", lambda s: s.state == "connected")
        other = McpSettings(request_timeout_seconds=42.0)
        manager.update_settings(other)
        client = factory.clients[0]
        assert client._settings is FAST  # not yet applied to the live client
        await manager.restart("s1")  # triggers a reconnect cycle
        await wait_for(manager, "s1", lambda s: s.state == "connected")
        assert client._settings is other  # pushed on reconnect
    finally:
        await manager.stop_all()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && uv run pytest tests/mcp/test_manager.py -k "update_settings or reconnect_pushes" -v`
Expected: FAIL — `AttributeError: 'McpServerManager' object has no attribute 'settings'`.

- [ ] **Step 3: Make the default factory lazy** — in `backend/src/octave/mcp/manager.py`, delete the module-level `_default_client_factory` (lines 96-100) and rewrite `__init__` (lines 106-117):

```python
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
```

> `Callable` is already imported in manager.py (used by the existing `_default_client_factory`). Confirm the import at the top includes `Callable`; it does (the old factory used it).

- [ ] **Step 4: Read settings per-iteration + push on connect** — in `_run_server_loop` (starts line 331):

Remove the snapshot line 347 (`settings = self._settings`) and replace every later `settings.` reference in that method with `self._settings.` (lines 378, 383-385, 407). This makes restart backoff honor a mid-flight save.

Then in `_attempt_connect` (line 417), push current settings before connecting:

```python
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
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/mcp/test_manager.py -v`
Expected: PASS (existing + 2 new). If an existing test asserted the old module-level `_default_client_factory`, update it to call `manager._default_client_factory()`; run the full file to catch this.

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/mcp/manager.py backend/tests/mcp/test_manager.py
git commit -m "feat(mcp): manager settings seam + reconnect push (#58)"
```

---

## Task 6: `routes/settings_mcp.py` (GET/PUT) + mount

**Files:**
- Create: `backend/src/octave/routes/settings_mcp.py`
- Modify: `backend/src/octave/app.py`
- Test: `backend/tests/routes/test_mcp_settings_routes.py`

- [ ] **Step 1: Write the failing test** — create `backend/tests/routes/test_mcp_settings_routes.py` (harness copied from `test_inference_settings_routes.py`; a fake manager is placed on `app.state` to assert `update_settings` is called)

```python
"""MCP global settings routes (issue #58)."""

from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, User
from octave.mcp.config import McpSettings
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.settings_mcp import router as settings_mcp_router


class RecordingManager:
    def __init__(self) -> None:
        self.calls: list[McpSettings] = []

    def update_settings(self, settings: McpSettings) -> None:
        self.calls.append(settings)


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'mcpsettings.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    app.state.mcp_manager = RecordingManager()
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(settings_mcp_router, prefix="/api")
    yield app, factory
    await engine.dispose()


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _bootstrap_owner(client: AsyncClient) -> None:
    assert (
        await client.post(
            "/api/auth/bootstrap",
            json={"username": "alice", "password": "pw", "display_name": "Alice"},
        )
    ).status_code == 201


async def _make_member(factory) -> None:
    async with factory() as session:
        session.add(
            User(
                id="u_bob",
                username="bob",
                display_name="Bob",
                role="member",
                password_hash=DummyHasher().hash("pw"),
            )
        )
        await session.commit()


async def _login(client: AsyncClient, username: str) -> None:
    assert (
        await client.post(
            "/api/auth/login", json={"username": username, "password": "pw"}
        )
    ).status_code == 200


VALID_BODY = {
    "default_transport": "http",
    "request_timeout_seconds": 20.0,
    "initialize_timeout_seconds": 15.0,
    "restart_base_delay_seconds": 2.0,
    "restart_max_delay_seconds": 45.0,
    "restart_max_attempts": 4,
}


async def test_get_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/settings/mcp")).status_code == 401


async def test_get_without_row_reports_env_source(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/mcp")
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "env"
    assert body["default_transport"] == "stdio"  # McpSettings has no transport; route default
    assert body["request_timeout_seconds"] == 30.0
    assert "list_tools_max_pages" not in body  # env-only knobs not exposed


async def test_put_persists_and_updates_manager(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put("/api/settings/mcp", json=VALID_BODY)
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "db"
    assert body["default_transport"] == "http"
    assert body["restart_max_attempts"] == 4
    manager = app.state.mcp_manager
    assert len(manager.calls) == 1
    assert manager.calls[0].request_timeout_seconds == 20.0


async def test_put_member_forbidden(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        assert (await client.put("/api/settings/mcp", json=VALID_BODY)).status_code == 403


async def test_put_rejects_inverted_delays(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/mcp",
            json={**VALID_BODY, "restart_max_delay_seconds": 0.5},
        )
    assert response.status_code == 422


async def test_put_rejects_non_positive_timeout(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/mcp",
            json={**VALID_BODY, "request_timeout_seconds": 0},
        )
    assert response.status_code == 422


async def test_put_rejects_bad_transport(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/mcp", json={**VALID_BODY, "default_transport": "grpc"}
        )
    assert response.status_code == 422


async def test_put_without_manager_still_persists(app_and_factory) -> None:
    app, _ = app_and_factory
    del app.state.mcp_manager
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put("/api/settings/mcp", json=VALID_BODY)
    assert response.status_code == 200
    assert response.json()["source"] == "db"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/routes/test_mcp_settings_routes.py -v`
Expected: FAIL — `ModuleNotFoundError: octave.routes.settings_mcp`.

- [ ] **Step 3: Write the routes** — create `backend/src/octave/routes/settings_mcp.py`

```python
"""MCP global settings HTTP surface (issue #58).

GET is readable by any authenticated user; writes are owner-only
(instance-wide infrastructure, the inference-settings precedent #57). No
secrets cross this surface. Saving updates the live manager's settings
(lazy apply) after the DB write commits. Routes own commits.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.db.deps import get_db_session
from octave.db.models import User
from octave.mcp.config import McpSettings
from octave.mcp.global_config_store import McpGlobalConfigEntry, McpGlobalConfigStore

__all__ = ["router"]

router = APIRouter(prefix="/settings/mcp", tags=["settings"])

_DEFAULT_TRANSPORT = "stdio"


class McpGlobalConfigResponse(BaseModel):
    source: Literal["db", "env"]
    default_transport: Literal["stdio", "http"]
    request_timeout_seconds: float
    initialize_timeout_seconds: float
    restart_base_delay_seconds: float
    restart_max_delay_seconds: float
    restart_max_attempts: int


class UpdateMcpGlobalConfigRequest(BaseModel):
    default_transport: Literal["stdio", "http"]
    request_timeout_seconds: float = Field(gt=0)
    initialize_timeout_seconds: float = Field(gt=0)
    restart_base_delay_seconds: float = Field(gt=0)
    restart_max_delay_seconds: float = Field(gt=0)
    restart_max_attempts: int = Field(ge=1)

    @model_validator(mode="after")
    def _check_backoff_ordering(self) -> "UpdateMcpGlobalConfigRequest":
        if self.restart_max_delay_seconds < self.restart_base_delay_seconds:
            raise ValueError(
                "restart_max_delay_seconds must be >= restart_base_delay_seconds"
            )
        return self


def _entry_response(
    entry: McpGlobalConfigEntry, *, source: Literal["db", "env"]
) -> McpGlobalConfigResponse:
    return McpGlobalConfigResponse(
        source=source,
        default_transport=entry.default_transport,
        request_timeout_seconds=entry.request_timeout_seconds,
        initialize_timeout_seconds=entry.initialize_timeout_seconds,
        restart_base_delay_seconds=entry.restart_base_delay_seconds,
        restart_max_delay_seconds=entry.restart_max_delay_seconds,
        restart_max_attempts=entry.restart_max_attempts,
    )


def _env_entry() -> McpGlobalConfigEntry:
    """Project env ``McpSettings`` into the entry shape (transport defaulted)."""
    env = McpSettings()
    return McpGlobalConfigEntry(
        default_transport=_DEFAULT_TRANSPORT,
        request_timeout_seconds=env.request_timeout_seconds,
        initialize_timeout_seconds=env.initialize_timeout_seconds,
        restart_base_delay_seconds=env.restart_base_delay_seconds,
        restart_max_delay_seconds=env.restart_max_delay_seconds,
        restart_max_attempts=env.restart_max_attempts,
    )


@router.get("")
async def get_mcp_config(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> McpGlobalConfigResponse:
    """The saved row when present; otherwise the env bootstrap config
    (shape-identical, ``source: "env"``)."""
    entry = await McpGlobalConfigStore(session).get()
    if entry is not None:
        return _entry_response(entry, source="db")
    return _entry_response(_env_entry(), source="env")


@router.put("")
async def put_mcp_config(
    body: UpdateMcpGlobalConfigRequest,
    request: Request,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> McpGlobalConfigResponse:
    """Save the singleton and lazily apply to the live manager.

    The manager update is best-effort: an absent manager (degraded boot) does
    not fail the save — the row persists and the next boot reconciles."""
    entry = await McpGlobalConfigStore(session).upsert(
        default_transport=body.default_transport,
        request_timeout_seconds=body.request_timeout_seconds,
        initialize_timeout_seconds=body.initialize_timeout_seconds,
        restart_base_delay_seconds=body.restart_base_delay_seconds,
        restart_max_delay_seconds=body.restart_max_delay_seconds,
        restart_max_attempts=body.restart_max_attempts,
    )
    await session.commit()
    manager = getattr(request.app.state, "mcp_manager", None)
    if manager is not None:
        manager.update_settings(entry.to_mcp_settings())
    return _entry_response(entry, source="db")
```

- [ ] **Step 4: Mount the router** — in `backend/src/octave/app.py`:

After the `settings_inference_router` import (line 15), add:
```python
from octave.routes.settings_mcp import router as settings_mcp_router
```
After the `settings_inference_router` include (line 59), add:
```python
app.include_router(settings_mcp_router, prefix="/api")
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/routes/test_mcp_settings_routes.py -v`
Expected: PASS (9 tests).

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/routes/settings_mcp.py backend/src/octave/app.py backend/tests/routes/test_mcp_settings_routes.py
git commit -m "feat(routes): MCP global settings GET/PUT surface (#58)"
```

---

## Task 7: Test-connection honors saved settings

**Files:**
- Modify: `backend/src/octave/routes/mcp_servers.py`
- Test: `backend/tests/routes/test_mcp_servers_routes.py`

- [ ] **Step 1: Write the failing test** — append to `backend/tests/routes/test_mcp_servers_routes.py`. Reuse that file's existing app/client fixture (read its top and use the same fixture name in place of `app` below). Assert the probe receives the manager's settings by monkeypatching `probe_server`:

```python
async def test_server_probe_uses_manager_settings(app, monkeypatch) -> None:
    """Test Connection probes with the live manager's saved timeouts (#58)."""
    import octave.routes.mcp_servers as mod
    from octave.mcp.config import McpSettings
    from octave.mcp.probe import ProbeResult

    seen: dict[str, object] = {}

    async def fake_probe(config, *, settings=None):
        seen["settings"] = settings
        return ProbeResult(ok=True, tool_count=0, error=None)

    monkeypatch.setattr(mod, "probe_server", fake_probe)
    # The app fixture must expose app.state.mcp_manager with known settings.
    app.state.mcp_manager = type(
        "M", (), {"settings": McpSettings(request_timeout_seconds=20.0)}
    )()
    # Log in as owner using the file's existing helper, then POST the test.
    await _login_owner(client_of(app))  # replace with this file's real helper
    resp = await client_of(app).post(
        "/api/mcp/servers/test",
        json={"transport": "stdio", "command": "fake"},
    )
    assert resp.status_code == 200
    assert seen["settings"].request_timeout_seconds == 20.0
```

> Read the top of `test_mcp_servers_routes.py` first and replace `app` / `client_of` / `_login_owner` with that file's actual fixture + login helper names. The essential assertion is `seen["settings"].request_timeout_seconds == 20.0`.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/routes/test_mcp_servers_routes.py -k probe_uses_manager_settings -v`
Expected: FAIL — `seen["settings"]` is `None` (route calls `probe_server(config)` with no settings).

- [ ] **Step 3: Pass manager settings** — in `backend/src/octave/routes/mcp_servers.py`, change the `test_server` route (line 387) to read the manager from state and pass settings. Add `Request` to the fastapi import (line 15) and a `request: Request` parameter, then change line 418:

Change line 15 import to:
```python
from fastapi import APIRouter, Depends, HTTPException, Request
```

In `test_server`, add the request param (after `body: McpTestBody,`):
```python
    request: Request,
```
Replace line 418 `result = await probe_server(config)` with:
```python
    manager = getattr(request.app.state, "mcp_manager", None)
    result = await probe_server(
        config, settings=manager.settings if manager is not None else None
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd backend && uv run pytest tests/routes/test_mcp_servers_routes.py -k probe_uses_manager_settings -v`
Expected: PASS.

- [ ] **Step 5: Run the whole file (no regressions)**

Run: `cd backend && uv run pytest tests/routes/test_mcp_servers_routes.py -v`
Expected: PASS (existing + 1 new).

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/routes/mcp_servers.py backend/tests/routes/test_mcp_servers_routes.py
git commit -m "feat(routes): MCP test-connection uses saved settings (#58)"
```

---

## Task 8: `mcp_lifespan` DB-precedent boot

**Files:**
- Modify: `backend/src/octave/mcp/lifespan.py`
- Test: `backend/tests/mcp/test_lifespan.py`

- [ ] **Step 1: Write the failing tests** — append to `backend/tests/mcp/test_lifespan.py` (reuses `FakeFactory`; builds a temp DB with `db_session_factory` on state)

```python
async def test_lifespan_reads_saved_settings(tmp_path):
    from octave.db._bootstrap import create_sqlite_engine
    from octave.db.models import Base
    from octave.mcp.global_config_store import McpGlobalConfigStore

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'ls.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await McpGlobalConfigStore(session).upsert(
            default_transport="http",
            request_timeout_seconds=20.0,
            initialize_timeout_seconds=15.0,
            restart_base_delay_seconds=2.0,
            restart_max_delay_seconds=45.0,
            restart_max_attempts=4,
        )
        await session.commit()

    app = FastAPI()
    app.state.db_session_factory = factory
    with TestClient(app):  # mcp_lifespan is the default? no — wire it:
        pass

    # Wire explicitly via a small lifespan wrapper:
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _lf(a: FastAPI):
        async with mcp_lifespan(a, configs=(), client_factory=FakeFactory()):
            yield

    app2 = FastAPI(lifespan=_lf)
    app2.state.db_session_factory = factory
    with TestClient(app2) as client:
        assert client.app.state.mcp_manager.settings.request_timeout_seconds == 20.0
        assert client.app.state.mcp_manager.settings.restart_max_attempts == 4
    await engine.dispose()


async def test_lifespan_no_row_uses_env_defaults(tmp_path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'ls2.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from octave.mcp.config import McpSettings

    factory = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def _lf(a: FastAPI):
        async with mcp_lifespan(a, configs=(), client_factory=FakeFactory()):
            yield

    app = FastAPI(lifespan=_lf)
    app.state.db_session_factory = factory
    with TestClient(app) as client:
        assert (
            client.app.state.mcp_manager.settings.request_timeout_seconds
            == McpSettings().request_timeout_seconds
        )
    await engine.dispose()
```

> `asynccontextmanager` and `FastAPI`/`TestClient` are already imported at the top of `test_lifespan.py` (lines 3-8). `async def` tests run under the repo's asyncio mode (pytest.ini/pyproject sets asyncio mode auto — confirm by running; if not, add `@pytest.mark.asyncio`).

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && uv run pytest tests/mcp/test_lifespan.py -k "saved_settings or no_row_uses_env" -v`
Expected: FAIL — `AttributeError: 'McpServerManager' object has no attribute 'settings'` will now exist after Task 5, so expect the saved-settings assertion to fail (manager built with env defaults, timeout 30.0 ≠ 20.0).

- [ ] **Step 3: Add DB-precedent settings** — in `backend/src/octave/mcp/lifespan.py`, add an import and a helper, and pass `settings=` to the manager.

Add import after line 25:
```python
from octave.mcp.global_config_store import McpGlobalConfigStore
```

Add a helper after `_entries_from_db` (after line 57):
```python
async def _settings_from_db(app: FastAPI):
    """Saved global settings, or None to signal env fallback.

    Peripheral posture (mirrors #57 boot): never raises. Missing factory →
    None. Corrupt/unreadable row → WARNING + None."""
    factory = getattr(app.state, "db_session_factory", None)
    if factory is None:
        return None
    try:
        async with factory() as session:
            entry = await McpGlobalConfigStore(session).get()
    except Exception as exc:  # noqa: BLE001 — never brick boot on a bad row
        logger.warning("could not read mcp_global_config, using env: %s", exc)
        return None
    if entry is None:
        return None
    return entry.to_mcp_settings()
```

In `mcp_lifespan`, after the `entries = ...` line (line 73), add and pass settings:
```python
    settings = await _settings_from_db(app)
    manager = McpServerManager(settings=settings, client_factory=client_factory)
```
(replacing the existing line 74 `manager = McpServerManager(client_factory=client_factory)`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/mcp/test_lifespan.py -v`
Expected: PASS (existing + 2 new).

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/mcp/lifespan.py backend/tests/mcp/test_lifespan.py
git commit -m "feat(mcp): lifespan reads saved global settings (DB over env) (#58)"
```

---

## Task 9: Frontend API client `mcpSettings.ts`

**Files:**
- Create: `frontend/src/lib/api/mcpSettings.ts`
- Test: `frontend/tests/mcpSettings.test.ts`

- [ ] **Step 1: Write the failing test** — create `frontend/tests/mcpSettings.test.ts` (mirrors `frontend/tests/inferenceSettings.test.ts`)

```typescript
// MCP global settings client (issue #58): URL/payload contract vs the backend.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
}));
vi.mock('../src/lib/api/client', () => clientMocks);

import {
  fetchMcpSettings,
  updateMcpSettings,
} from '../src/lib/api/mcpSettings';

beforeEach(() => vi.clearAllMocks());

describe('fetchMcpSettings', () => {
  it('GETs the settings path', async () => {
    clientMocks.get.mockResolvedValue({
      source: 'db',
      default_transport: 'http',
      request_timeout_seconds: 20,
      initialize_timeout_seconds: 15,
      restart_base_delay_seconds: 2,
      restart_max_delay_seconds: 45,
      restart_max_attempts: 4,
    });
    const res = await fetchMcpSettings();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/mcp');
    expect(res.source).toBe('db');
    expect(res.default_transport).toBe('http');
  });
});

describe('updateMcpSettings', () => {
  it('PUTs the full payload', async () => {
    clientMocks.put.mockResolvedValue({ source: 'db' });
    await updateMcpSettings({
      default_transport: 'stdio',
      request_timeout_seconds: 30,
      initialize_timeout_seconds: 30,
      restart_base_delay_seconds: 1,
      restart_max_delay_seconds: 60,
      restart_max_attempts: 5,
    });
    expect(clientMocks.put).toHaveBeenCalledWith('/api/settings/mcp', {
      default_transport: 'stdio',
      request_timeout_seconds: 30,
      initialize_timeout_seconds: 30,
      restart_base_delay_seconds: 1,
      restart_max_delay_seconds: 60,
      restart_max_attempts: 5,
    });
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd frontend && npm run test -- mcpSettings`
Expected: FAIL — cannot resolve `../src/lib/api/mcpSettings`.

- [ ] **Step 3: Write the client** — create `frontend/src/lib/api/mcpSettings.ts`

```typescript
// MCP global settings API surface (issue #58). Mirrors the backend contract in
// backend/src/octave/routes/settings_mcp.py. No secrets — every field is a
// non-sensitive tuning knob. default_transport drives the server-form preselect.
import { get, put } from './client';

export type McpTransport = 'stdio' | 'http';

export interface McpGlobalConfig {
  source: 'db' | 'env';
  default_transport: McpTransport;
  request_timeout_seconds: number;
  initialize_timeout_seconds: number;
  restart_base_delay_seconds: number;
  restart_max_delay_seconds: number;
  restart_max_attempts: number;
}

export interface UpdateMcpGlobalConfigInput {
  default_transport: McpTransport;
  request_timeout_seconds: number;
  initialize_timeout_seconds: number;
  restart_base_delay_seconds: number;
  restart_max_delay_seconds: number;
  restart_max_attempts: number;
}

export async function fetchMcpSettings(): Promise<McpGlobalConfig> {
  return get<McpGlobalConfig>('/api/settings/mcp');
}

export async function updateMcpSettings(
  input: UpdateMcpGlobalConfigInput
): Promise<McpGlobalConfig> {
  return put<McpGlobalConfig>('/api/settings/mcp', input);
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd frontend && npm run test -- mcpSettings`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/api/mcpSettings.ts frontend/tests/mcpSettings.test.ts
git commit -m "feat(frontend): mcpSettings API client (#58)"
```

---

## Task 10: `McpSettingsCard` component

**Files:**
- Create: `frontend/src/views/McpSettingsCard.tsx`
- Create: `frontend/src/views/McpSettingsCard.module.css`
- Test: `frontend/tests/McpSettingsCard.test.tsx`

- [ ] **Step 1: Write the failing test** — create `frontend/tests/McpSettingsCard.test.tsx`

```tsx
// MCP global settings card (issue #58): hydration, dirty-gating, save payload,
// 403 handling. Auth is faked via the useAuth mock.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMocks = vi.hoisted(() => ({
  fetchMcpSettings: vi.fn(),
  updateMcpSettings: vi.fn(),
}));
vi.mock('../src/lib/api/mcpSettings', () => apiMocks);

const authMock = vi.hoisted(() => ({ useAuth: vi.fn() }));
vi.mock('../src/lib/auth/useAuth', () => authMock);

import McpSettingsCard from '../src/views/McpSettingsCard';
import { ApiError } from '../src/lib/api/client';

const CONFIG = {
  source: 'env' as const,
  default_transport: 'stdio' as const,
  request_timeout_seconds: 30,
  initialize_timeout_seconds: 30,
  restart_base_delay_seconds: 1,
  restart_max_delay_seconds: 60,
  restart_max_attempts: 5,
};

beforeEach(() => {
  vi.clearAllMocks();
  authMock.useAuth.mockReturnValue({ user: { role: 'owner' } });
  apiMocks.fetchMcpSettings.mockResolvedValue(CONFIG);
});

it('hydrates fields from GET', async () => {
  render(<McpSettingsCard />);
  const req = (await screen.findByLabelText(/Request timeout/i)) as HTMLInputElement;
  await waitFor(() => expect(req.value).toBe('30'));
});

it('Save is disabled until dirty, then PUTs the full payload', async () => {
  apiMocks.updateMcpSettings.mockResolvedValue(CONFIG);
  render(<McpSettingsCard />);
  const save = await screen.findByRole('button', { name: /^save/i });
  await waitFor(() => expect(save).toBeDisabled());
  const attempts = (await screen.findByLabelText(/Max attempts/i)) as HTMLInputElement;
  await userEvent.clear(attempts);
  await userEvent.type(attempts, '8');
  await waitFor(() => expect(save).toBeEnabled());
  await userEvent.click(save);
  await waitFor(() =>
    expect(apiMocks.updateMcpSettings).toHaveBeenCalledWith(
      expect.objectContaining({ restart_max_attempts: 8 }),
    ),
  );
});

it('member sees owner-required and Save is disabled', async () => {
  authMock.useAuth.mockReturnValue({ user: { role: 'member' } });
  render(<McpSettingsCard />);
  const save = await screen.findByRole('button', { name: /^save/i });
  expect(await screen.findByText(/owner privileges required/i)).toBeInTheDocument();
  expect(save).toBeDisabled();
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd frontend && npm run test -- McpSettingsCard`
Expected: FAIL — cannot resolve `../src/views/McpSettingsCard`.

- [ ] **Step 3: Write the styles** — create `frontend/src/views/McpSettingsCard.module.css`

```css
.card {
  overflow: visible;
}

.form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.row {
  display: flex;
  gap: 12px;
}

.row > * {
  flex: 1;
  min-width: 0;
}

.actions {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 4px;
}

.status {
  font-size: 0.85rem;
  opacity: 0.7;
}

.success {
  color: var(--color-ok, #4ade80);
  font-size: 0.85rem;
}

.errorText {
  color: var(--color-err, #f87171);
  font-size: 0.85rem;
}
```

- [ ] **Step 4: Write the component** — create `frontend/src/views/McpSettingsCard.tsx`

```tsx
// MCP global settings card (issue #58): default transport, timeouts, retry
// backoff trio. Owner-only writes; lazy apply — saved values reach new servers
// and future reconnects, not live connections.
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Button, Card, Field, Input, Select } from '../components/ui';
import { ApiError } from '../lib/api/client';
import { useAuth } from '../lib/auth/useAuth';
import {
  fetchMcpSettings,
  updateMcpSettings,
  type McpTransport,
  type UpdateMcpGlobalConfigInput,
} from '../lib/api/mcpSettings';
import styles from './McpSettingsCard.module.css';

interface FormState {
  defaultTransport: McpTransport;
  requestTimeout: string;
  initializeTimeout: string;
  restartBaseDelay: string;
  restartMaxDelay: string;
  restartMaxAttempts: string;
}

const TRANSPORT_OPTIONS = [
  { value: 'stdio', label: 'stdio (spawn a subprocess)' },
  { value: 'http', label: 'http (remote URL)' },
];

function describeError(error: unknown, action: string): string {
  if (error instanceof ApiError) {
    if (error.status === 403) return 'Owner privileges required.';
    return `Couldn't ${action} (${error.status}).`;
  }
  return `Couldn't ${action} — server unreachable.`;
}

function toNumber(s: string): number {
  return Number(s);
}

export default function McpSettingsCard() {
  const { user } = useAuth();
  const isOwner = user?.role === 'owner';

  const [loadState, setLoadState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [baseline, setBaseline] = useState<FormState | null>(null);
  const [form, setForm] = useState<FormState>({
    defaultTransport: 'stdio',
    requestTimeout: '',
    initializeTimeout: '',
    restartBaseDelay: '',
    restartMaxDelay: '',
    restartMaxAttempts: '',
  });
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const c = await fetchMcpSettings();
        if (cancelled) return;
        const next: FormState = {
          defaultTransport: c.default_transport,
          requestTimeout: String(c.request_timeout_seconds),
          initializeTimeout: String(c.initialize_timeout_seconds),
          restartBaseDelay: String(c.restart_base_delay_seconds),
          restartMaxDelay: String(c.restart_max_delay_seconds),
          restartMaxAttempts: String(c.restart_max_attempts),
        };
        setForm(next);
        setBaseline(next);
        setLoadState('ready');
      } catch {
        if (!cancelled) setLoadState('error');
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const numericFieldsValid = useMemo(
    () =>
      [
        form.requestTimeout,
        form.initializeTimeout,
        form.restartBaseDelay,
        form.restartMaxDelay,
        form.restartMaxAttempts,
      ].every((v) => v.trim() !== '' && Number.isFinite(Number(v)) && Number(v) > 0) &&
      Number(form.restartMaxDelay) >= Number(form.restartBaseDelay),
    [form],
  );

  const dirty = useMemo(() => {
    if (baseline === null) return false;
    return (
      form.defaultTransport !== baseline.defaultTransport ||
      form.requestTimeout !== baseline.requestTimeout ||
      form.initializeTimeout !== baseline.initializeTimeout ||
      form.restartBaseDelay !== baseline.restartBaseDelay ||
      form.restartMaxDelay !== baseline.restartMaxDelay ||
      form.restartMaxAttempts !== baseline.restartMaxAttempts
    );
  }, [form, baseline]);

  const update = (patch: Partial<FormState>) => setForm((f) => ({ ...f, ...patch }));

  const onSave = useCallback(async () => {
    setSaveState('saving');
    setSaveMessage(null);
    const input: UpdateMcpGlobalConfigInput = {
      default_transport: form.defaultTransport,
      request_timeout_seconds: toNumber(form.requestTimeout),
      initialize_timeout_seconds: toNumber(form.initializeTimeout),
      restart_base_delay_seconds: toNumber(form.restartBaseDelay),
      restart_max_delay_seconds: toNumber(form.restartMaxDelay),
      restart_max_attempts: Math.trunc(toNumber(form.restartMaxAttempts)),
    };
    try {
      const res = await updateMcpSettings(input);
      const next: FormState = {
        defaultTransport: res.default_transport,
        requestTimeout: String(res.request_timeout_seconds),
        initializeTimeout: String(res.initialize_timeout_seconds),
        restartBaseDelay: String(res.restart_base_delay_seconds),
        restartMaxDelay: String(res.restart_max_delay_seconds),
        restartMaxAttempts: String(res.restart_max_attempts),
      };
      setForm(next);
      setBaseline(next);
      setSaveState('saved');
    } catch (err) {
      setSaveMessage(describeError(err, 'save MCP settings'));
      setSaveState('error');
    }
  }, [form]);

  return (
    <Card className={styles.card} header={<strong>MCP Global Settings</strong>}>
      {loadState === 'loading' && (
        <p className={styles.status} role="status">
          Loading MCP settings…
        </p>
      )}
      {loadState === 'error' && (
        <p role="alert" className={styles.errorText}>
          Couldn't load MCP settings.
        </p>
      )}
      {loadState === 'ready' && baseline !== null && (
        <div className={styles.form}>
          <Field htmlFor="mcp-default-transport" label="Default transport">
            <Select
              id="mcp-default-transport"
              options={TRANSPORT_OPTIONS}
              value={form.defaultTransport}
              onValueChange={(v) => update({ defaultTransport: v === 'http' ? 'http' : 'stdio' })}
            />
          </Field>
          <div className={styles.row}>
            <Field htmlFor="mcp-request-timeout" label="Request timeout (s)">
              <Input
                id="mcp-request-timeout"
                type="number"
                min={0.1}
                step="any"
                value={form.requestTimeout}
                onChange={(e) => update({ requestTimeout: e.target.value })}
              />
            </Field>
            <Field htmlFor="mcp-init-timeout" label="Initialize timeout (s)">
              <Input
                id="mcp-init-timeout"
                type="number"
                min={0.1}
                step="any"
                value={form.initializeTimeout}
                onChange={(e) => update({ initializeTimeout: e.target.value })}
              />
            </Field>
          </div>
          <div className={styles.row}>
            <Field htmlFor="mcp-restart-base" label="Retry base delay (s)">
              <Input
                id="mcp-restart-base"
                type="number"
                min={0.1}
                step="any"
                value={form.restartBaseDelay}
                onChange={(e) => update({ restartBaseDelay: e.target.value })}
              />
            </Field>
            <Field htmlFor="mcp-restart-max" label="Retry max delay (s)">
              <Input
                id="mcp-restart-max"
                type="number"
                min={0.1}
                step="any"
                value={form.restartMaxDelay}
                onChange={(e) => update({ restartMaxDelay: e.target.value })}
              />
            </Field>
            <Field htmlFor="mcp-restart-attempts" label="Max attempts">
              <Input
                id="mcp-restart-attempts"
                type="number"
                min={1}
                step="1"
                value={form.restartMaxAttempts}
                onChange={(e) => update({ restartMaxAttempts: e.target.value })}
              />
            </Field>
          </div>
          <p className={styles.status}>
            Exponential backoff: base × 2^attempt, capped at max delay; crashed after max
            attempts.
          </p>
          <div className={styles.actions}>
            <Button
              onClick={() => void onSave()}
              disabled={!dirty || !numericFieldsValid || !isOwner || saveState === 'saving'}
            >
              {saveState === 'saving' ? 'Saving…' : 'Save'}
            </Button>
            {!isOwner && <span className={styles.status}>Owner privileges required.</span>}
            {saveState === 'saved' && (
              <span className={styles.success} role="status">
                Saved — applies to new connections; restart a server to apply immediately.
              </span>
            )}
            {saveState === 'error' && (
              <span className={styles.errorText} role="alert">
                {saveMessage}
              </span>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}
```

- [ ] **Step 5: Run test to verify it passes**

Run: `cd frontend && npm run test -- McpSettingsCard`
Expected: PASS (3 tests). If `findByLabelText` misses a numeric field, confirm the `Field` component renders its label bound to the input id (it does — see `components/ui/Field.tsx` usage in SettingsView).

- [ ] **Step 6: Commit**

```bash
git add frontend/src/views/McpSettingsCard.tsx frontend/src/views/McpSettingsCard.module.css frontend/tests/McpSettingsCard.test.tsx
git commit -m "feat(frontend): MCP global settings card (#58)"
```

---

## Task 11: Mount `McpSettingsCard` in `SettingsView`

**Files:**
- Modify: `frontend/src/views/SettingsView.tsx`

- [ ] **Step 1: Import the card** — add near the other view imports (after line 26, `import styles ...`):

```tsx
import McpSettingsCard from './McpSettingsCard';
```

- [ ] **Step 2: Render it below the inference card** — in the returned JSX, inside `<section>` (line 161), after the closing `)}` of the inference `Card` block (line 288) and before `</section>` (line 289), add:

```tsx
        {loadState === 'ready' && (
          <div className={styles.mcpCard}>
            <McpSettingsCard />
          </div>
        )}
```

> If `loadState` scoping makes the MCP card hide while the inference card is loading, that is acceptable (both settings load on mount). To decouple, render `<McpSettingsCard />` unconditionally instead — it manages its own load state. Prefer the unconditional form:

```tsx
        <div className={styles.mcpCard}>
          <McpSettingsCard />
        </div>
```
Place it as a direct child of `<section>`, after the inference block, and delete the loadState wrapper.

- [ ] **Step 3: Add the spacing class** — append to `frontend/src/views/SettingsView.module.css`:

```css
.mcpCard {
  margin-top: 24px;
}
```

- [ ] **Step 4: Type-check + build**

Run: `cd frontend && npm run build`
Expected: tsc + vite build succeed (no type errors).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/views/SettingsView.tsx frontend/src/views/SettingsView.module.css
git commit -m "feat(frontend): mount MCP settings card on Settings page (#58)"
```

---

## Task 12: `McpServerForm` transport preselect

**Files:**
- Modify: `frontend/src/views/McpServerForm.tsx`
- Test: `frontend/tests/McpServerForm.test.tsx` (create if absent; else append)

- [ ] **Step 1: Write the failing test** — create/append `frontend/tests/McpServerForm.test.tsx`

```tsx
// Create-mode transport preselect (issue #58): new servers adopt the saved
// default; edit mode keeps the server's own transport.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';

const settingsMocks = vi.hoisted(() => ({ fetchMcpSettings: vi.fn() }));
vi.mock('../src/lib/api/mcpSettings', () => settingsMocks);
const serverMocks = vi.hoisted(() => ({
  createMcpServer: vi.fn(),
  fetchMcpServerDetail: vi.fn(),
  testMcpServer: vi.fn(),
  updateMcpServer: vi.fn(),
}));
vi.mock('../src/lib/api/mcpServers', () => serverMocks);

import McpServerForm from '../src/views/McpServerForm';

beforeEach(() => {
  vi.clearAllMocks();
  settingsMocks.fetchMcpSettings.mockResolvedValue({
    source: 'db',
    default_transport: 'http',
    request_timeout_seconds: 30,
    initialize_timeout_seconds: 30,
    restart_base_delay_seconds: 1,
    restart_max_delay_seconds: 60,
    restart_max_attempts: 5,
  });
});

it('preselects the saved default transport in create mode', async () => {
  render(
    <McpServerForm open serverId={null} onOpenChange={() => {}} onSaved={() => {}} />,
  );
  // The http URL field only renders when transport === 'http'.
  await waitFor(() =>
    expect(screen.getByPlaceholderText(/https?:\/\//i)).toBeInTheDocument(),
  );
});
```

> Read `McpServerForm.tsx` http branch (lines 333+) to confirm the URL `Input` has a `placeholder` matching `/https?:\/\//i`. If it uses a different placeholder, adjust the regex to match the real one. The point: the http-only field is present because transport was pre-seeded to `http`.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd frontend && npm run test -- McpServerForm`
Expected: FAIL — create mode starts on `stdio` (BLANK), so the http URL field is absent.

- [ ] **Step 3: Seed transport from settings** — in `frontend/src/views/McpServerForm.tsx`, add the import (after line 19):

```tsx
import { fetchMcpSettings, type McpTransport } from '../lib/api/mcpSettings';
```

Replace the create-mode branch inside the `useEffect` (lines 103-107):
```tsx
    if (serverId === null) {
      setForm(BLANK);
      setBaseline(JSON.stringify(BLANK));
      return;
    }
```
with:
```tsx
    if (serverId === null) {
      // Seed transport from the saved global default (#58); fall back to stdio.
      let cancelled = false;
      fetchMcpSettings()
        .then((s) => {
          if (cancelled) return;
          const seeded: FormState = { ...BLANK, transport: s.default_transport as McpTransport };
          setForm(seeded);
          setBaseline(JSON.stringify(seeded));
        })
        .catch(() => {
          if (cancelled) return;
          setForm(BLANK);
          setBaseline(JSON.stringify(BLANK));
        });
      return () => {
        cancelled = true;
      };
    }
```

> The effect already declares `let cancelled = false;` for the edit branch after this block (line 108). Because we now return a cleanup from the create branch, and the edit branch manages its own `cancelled`, keep them separate as written. If ESLint flags two `cancelled` declarations, rename the create-branch one to `cancelledSeed`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd frontend && npm run test -- McpServerForm`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/views/McpServerForm.tsx frontend/tests/McpServerForm.test.tsx
git commit -m "feat(frontend): server form preselects saved default transport (#58)"
```

---

## Task 13: Full suite green + PR description

**Files:**
- Modify: draft PR #179 body (via `gh`, in the code session)

- [ ] **Step 1: Run the full backend suite**

Run: `cd backend && uv run pytest -q`
Expected: all green.

- [ ] **Step 2: Run the full frontend suite**

Run: `cd frontend && npm run test`
Expected: all green.

- [ ] **Step 3: Lint + format**

Run: `cd frontend && npm run lint && npm run format:check`
Expected: no errors. Fix any prettier drift with `npm run format`.

- [ ] **Step 4: Update the draft PR body**

Use the `pr` skill to write the PR body: summary, linked issue `Closes #58`, test plan, and the lazy-apply note ("applies to new connections; restart a server to apply immediately"). Mark the PR ready for review once CI is green.

- [ ] **Step 5: Final commit (if any lint fixes)**

```bash
git add -A
git commit -m "chore: lint/format for MCP global settings (#58)"
```

---

## Self-Review Notes

- **Spec coverage:** model (T1), migration (T2), store+projection (T3), client lazy apply (T4), manager seam + reconnect push (T5), HTTP GET/PUT + auth gates + validation (T6), test-connection honors settings (T7), lifespan DB precedence + corrupt-row fallback (T8), frontend client (T9), card (T10), mount (T11), transport preselect (T12), suite+PR (T13). All spec sections have a task.
- **Type consistency:** `McpGlobalConfigEntry` fields (`default_transport`, …) and `to_mcp_settings()` are defined in T3 and consumed unchanged in T6/T8. `McpServerManager.settings` / `update_settings` defined in T5, consumed in T6/T7/T8. Route field `default_transport` (HTTP) maps to DB column `transport` only inside the store (T3) — no other task touches the column name.
- **Placeholders:** none — every code step is complete. Two tests instruct reading an existing fixture/login helper name first (T7, T12) because those names live in files this plan does not restate; the assertion logic is fully specified.
