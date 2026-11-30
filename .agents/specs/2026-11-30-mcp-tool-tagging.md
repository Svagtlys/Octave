# MCP Tool Tagging Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add user-defined internal Octave tags on discovered MCP tools with a tag-definition registry and a read-side filtering surface (issue #22).

**Architecture:** Approach A from the approved spec (`.agents/specs/2026-11-30-mcp-tool-tagging-design.md`): a new `octave/mcp/tagging.py` module holds `ToolTagStore` (plane-owned store over a new `mcp_tool_tag_defs` table + the new `mcp_servers.tool_tags` JSON map, write-side validation) and `ToolTagFilter` (read-side join over `ToolRegistry` inventory + stored maps). `ToolRegistry`, `ToolInfo`, `McpConfigStore`, and `FleetSynchronizer` are **not touched** — tag edits are invisible to sync diffing and never restart a server.

**Tech Stack:** Python 3.12, SQLAlchemy 2.0 async ORM, Alembic, pytest (asyncio auto-mode), ruff, mypy strict. All commands run from `backend/` via `uv run`.

**Branch:** `feature/mcp-tool-tagging` · **Draft PR:** https://github.com/Svagtlys/Octave/pull/175
Also commit the design doc `.agents/specs/2026-11-30-mcp-tool-tagging-design.md` (Task 1).

**Key repo facts the engineer needs:**
- Test DB: `session_factory` fixture in `backend/tests/conftest.py` builds a temp-file SQLite via `create_sqlite_engine` and `Base.metadata.create_all` — new ORM models appear in test DBs automatically; migrations are only exercised by `backend/tests/db/test_migrations.py`.
- Migration chain head is `a1b2c3d4e5f6` (`versions/a1b2c3d4e5f6_inference_config.py`). New revision must set `down_revision = 'a1b2c3d4e5f6'`.
- `octave/mcp/errors.py` already has an ruff `N818` per-file ignore (domain-condition names without `Error` suffix are pinned verbatim).
- Registry test fakes: `FakeManager`/`FakeClient` in `backend/tests/mcp/test_registry.py` — importable as `from tests.mcp.test_registry import FakeClient, FakeManager` (tests are packages; run pytest from `backend/`).
- Plane-owned store pattern (`octave/mcp/config_store.py`): constructed with the caller's `AsyncSession`, flushes, **never commits**.

---

### Task 1: ORM model + Alembic migration

**Files:**
- Modify: `backend/src/octave/db/models/mcp.py`
- Modify: `backend/src/octave/db/models/__init__.py`
- Create: `backend/src/octave/db/migrations/versions/e3f7a1b9c4d6_mcp_tool_tagging.py`
- Modify: `backend/tests/db/test_migrations.py`

- [ ] **Step 1: Write the failing migration test**

In `backend/tests/db/test_migrations.py`, add `"mcp_tool_tag_defs"` to the `EXPECTED_TABLES` set (after `"inference_config",`), and append a new test at the end of the file:

```python
def test_tool_tagging_schema(tmp_path: Path) -> None:
    """Issue #22: tag-def registry table + per-server tool_tags column."""
    url = f"sqlite:///{tmp_path / 'm.db'}"
    upgrade(url)
    engine = create_engine(url)
    try:
        insp = inspect(engine)
        assert "mcp_tool_tag_defs" in insp.get_table_names()
        columns = {c["name"] for c in insp.get_columns("mcp_servers")}
        assert "tool_tags" in columns
    finally:
        engine.dispose()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/db/test_migrations.py -v`
Expected: `test_tool_tagging_schema` FAIL (`AssertionError: 'mcp_tool_tag_defs' not in [...]`); `test_upgrade_creates_all_tables` and `test_migrated_schema_matches_models` also fail (EXPECTED_TABLES now names a missing table).

- [ ] **Step 3: Add the ORM model and column**

In `backend/src/octave/db/models/mcp.py`, extend `__all__` and append the model after `McpServer`; add the `tool_tags` column to `McpServer` after the `headers` column:

In `McpServer` (after the `headers` mapped_column block):

```python
    tool_tags: Mapped[dict[str, list[str]] | None] = mapped_column(JSON)
    """Internal Octave tags per discovered tool: ``{tool_name: [tag, ...]}``.
    NULL = nothing tagged. Keys are original (unprefixed) MCP tool names —
    the same addressing as ``ToolRegistry.call_tool``. Write-side validation
    lives in ``octave.mcp.tagging``; malformed shapes degrade to untagged."""
```

New model at end of file (and `"McpToolTagDef"` added to `__all__`):

```python
class McpToolTagDef(Base):
    """One user-defined tool tag (issue #22). The name **is** the identity —
    assignments reference it by value, so there is no surrogate id and no
    rename (delete + create is the supported path)."""

    __tablename__ = "mcp_tool_tag_defs"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
```

In `backend/src/octave/db/models/__init__.py`: extend the mcp import line to `from octave.db.models.mcp import McpServer, McpToolTagDef` and add `"McpToolTagDef",` to `__all__` (alphabetical, after `"McpServer",`).

- [ ] **Step 4: Write the migration**

Create `backend/src/octave/db/migrations/versions/e3f7a1b9c4d6_mcp_tool_tagging.py`:

```python
"""mcp tool tagging: tag-def registry table + tool_tags column

Revision ID: e3f7a1b9c4d6
Revises: a1b2c3d4e5f6
Create Date: 2026-11-30
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'e3f7a1b9c4d6'
down_revision: str | None = 'a1b2c3d4e5f6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'mcp_tool_tag_defs',
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('created_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.Column('updated_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint('name'),
    )
    op.add_column(
        'mcp_servers',
        sa.Column('tool_tags', sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('mcp_servers', 'tool_tags')
    op.drop_table('mcp_tool_tag_defs')
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/db/test_migrations.py -v`
Expected: all PASS, including `test_migrated_schema_matches_models` (proves migration and ORM agree).

- [ ] **Step 6: Commit**

```bash
git add .agents/specs/2026-11-30-mcp-tool-tagging-design.md .agents/specs/2026-11-30-mcp-tool-tagging.md backend/src/octave/db/models/mcp.py backend/src/octave/db/models/__init__.py backend/src/octave/db/migrations/versions/e3f7a1b9c4d6_mcp_tool_tagging.py backend/tests/db/test_migrations.py
git commit -m "feat(mcp): tool tag-def table and tool_tags column (issue #22)"
```

---

### Task 2: Tag-definition CRUD (`ToolTagStore.create_tag_def` / `get_tag_def` / `list_tag_defs` / `update_tag_def`)

**Files:**
- Create: `backend/src/octave/mcp/tagging.py`
- Modify: `backend/src/octave/mcp/errors.py`
- Test: `backend/tests/mcp/test_tagging.py` (create)

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/mcp/test_tagging.py`:

```python
"""ToolTagStore: tag-def registry + per-tool assignments (real SQLite).

Uses the shared session_factory fixture (tests/conftest.py): temp-file
SQLite through create_sqlite_engine, constraints live. The store never
commits; tests commit explicitly.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.mcp.errors import (
    McpTagInvalidName,
    McpTagNameTaken,
)
from octave.mcp.tagging import ToolTagStore

# -- tag definitions -----------------------------------------------------------


async def test_create_and_get_def(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ToolTagStore(session)
        defn = await store.create_tag_def(name="file_ops", description="File work")
        await session.commit()
        assert defn.name == "file_ops"
        assert defn.description == "File work"

    async with session_factory() as session:
        got = await ToolTagStore(session).get_tag_def("file_ops")
        assert got is not None
        assert got.description == "File work"
        assert got.created_at.tzinfo is not None


@pytest.mark.parametrize(
    "bad",
    ["", "File_ops", "9lives", "tag with space", "kebab-case", "x" * 65, "ünïcode"],
)
async def test_create_rejects_invalid_names(
    session_factory: async_sessionmaker[AsyncSession], bad: str
) -> None:
    async with session_factory() as session:
        with pytest.raises(McpTagInvalidName):
            await ToolTagStore(session).create_tag_def(name=bad)


async def test_create_duplicate_taken(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops")
        with pytest.raises(McpTagNameTaken):
            await store.create_tag_def(name="file_ops")


async def test_list_defs_name_order(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="zeta")
        await store.create_tag_def(name="alpha")
        await session.commit()
    async with session_factory() as session:
        defs = await ToolTagStore(session).list_tag_defs()
        assert [d.name for d in defs] == ["alpha", "zeta"]


async def test_update_description(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops", description="old")
        updated = await store.update_tag_def("file_ops", description="new")
        await session.commit()
        assert updated is not None
        assert updated.description == "new"
        assert await store.update_tag_def("nope", description="x") is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/mcp/test_tagging.py -v`
Expected: collection error — `ModuleNotFoundError: No module named 'octave.mcp.tagging'` (and the error imports fail).

- [ ] **Step 3: Add the two error classes**

In `backend/src/octave/mcp/errors.py`, add `"McpTagInvalidName"` and `"McpTagNameTaken"` to `__all__` (alphabetical) and append:

```python
class McpTagInvalidName(McpError):
    """Tool tag name fails ``^[a-z][a-z0-9_]{0,63}$`` (issue #22)."""


class McpTagNameTaken(McpError):
    """Another tool tag definition already owns this name."""

    def __init__(self, name: str) -> None:
        super().__init__(f"tool tag name already defined: {name!r}")
```

- [ ] **Step 4: Write the module and store (defs part)**

Create `backend/src/octave/mcp/tagging.py`:

```python
"""MCP tool tagging (issue #22): user-defined tag registry + filtering.

Two services, one module, one seam:

``ToolTagStore`` — plane-owned store (the ``McpConfigStore`` pattern): one
``AsyncSession`` per instance, **never commits**. Owns the
``mcp_tool_tag_defs`` registry and the ``mcp_servers.tool_tags`` JSON map,
validating every assignment against the user's definitions.

``ToolTagFilter`` — read-side join over ``ToolRegistry`` inventory (which
already self-heals staleness) and the stored tag maps. No cache of its own:
tag edits are visible on the next query, zero coherence machinery.

Design posture (spec #22 Decision D6): ``ToolRegistry``, ``ToolInfo``,
``McpConfigStore`` and ``FleetSynchronizer`` are untouched — tag edits never
look like config changes to sync diffing, so they never restart a server.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import McpToolTagDef
from octave.mcp.errors import McpTagInvalidName, McpTagNameTaken

__all__ = [
    "TAG_NAME_PATTERN",
    "ToolTagStore",
]

logger = logging.getLogger(__name__)

TAG_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
"""Valid tag name: lowercase snake_case, starts with a letter, max 64 chars.
The regex is the *definition* of a valid tag — enforced on def creation and
structurally on assignment."""


def _parse_tag_map(raw: Any) -> dict[str, frozenset[str]]:
    """Tolerant parse of a ``tool_tags`` JSON column.

    Malformed shapes (non-dict column, non-list or non-string values) degrade
    to untagged with a logged warning — the established corrupt-JSON tolerance
    from ``context/injection.py`` and the sync boot posture. Read paths never
    raise on config data.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        logger.warning(
            "MCP tool_tags: malformed map (%s) — treated as untagged",
            type(raw).__name__,
        )
        return {}
    parsed: dict[str, frozenset[str]] = {}
    for key, value in raw.items():
        if (
            not isinstance(key, str)
            or not isinstance(value, list)
            or not all(isinstance(tag, str) for tag in value)
        ):
            logger.warning(
                "MCP tool_tags: malformed entry %r — treated as untagged", key
            )
            continue
        parsed[key] = frozenset(value)
    return parsed


class ToolTagStore:
    """Tag-def registry + per-tool assignments. One session per instance;
    never commits — callers own transaction boundaries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- definitions -------------------------------------------------

    async def create_tag_def(
        self, *, name: str, description: str | None = None
    ) -> McpToolTagDef:
        """Register one tag. Raises ``McpTagInvalidName`` / ``McpTagNameTaken``."""
        if not TAG_NAME_PATTERN.match(name):
            raise McpTagInvalidName(f"invalid tool tag name: {name!r}")
        row = McpToolTagDef(name=name, description=description)
        self._session.add(row)
        try:
            await self._session.flush()
        except IntegrityError as exc:  # race between check and insert
            raise McpTagNameTaken(name) from exc
        return row

    async def get_tag_def(self, name: str) -> McpToolTagDef | None:
        return await self._session.get(McpToolTagDef, name)

    async def list_tag_defs(self) -> list[McpToolTagDef]:
        stmt = select(McpToolTagDef).order_by(McpToolTagDef.name)
        return list((await self._session.execute(stmt)).scalars().all())

    async def update_tag_def(
        self, name: str, *, description: str | None
    ) -> McpToolTagDef | None:
        """Description-only — no rename in v1 (rename would rewrite every
        assignment map; delete + create is the supported path). Returns
        ``None`` if the name is absent."""
        row = await self._session.get(McpToolTagDef, name)
        if row is None:
            return None
        row.description = description
        await self._session.flush()
        return row
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/mcp/test_tagging.py -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/mcp/tagging.py backend/src/octave/mcp/errors.py backend/tests/mcp/test_tagging.py
git commit -m "feat(mcp): tool tag definition CRUD (issue #22)"
```

---

### Task 3: `delete_tag_def` — reference scan, loud rejection, force cascade

**Files:**
- Modify: `backend/src/octave/mcp/errors.py`
- Modify: `backend/src/octave/mcp/tagging.py`
- Test: `backend/tests/mcp/test_tagging.py`

- [ ] **Step 1: Write the failing tests**

Append to `backend/tests/mcp/test_tagging.py` (also add `McpTagInUse` to the errors import at the top, and these helpers near the top of the file after the imports):

```python
from octave.db.models import McpServer  # noqa: E402  (test-local seeding import)


async def _seed_server(
    session_factory: async_sessionmaker[AsyncSession],
    server_id: str,
    *,
    tool_tags: dict[str, list[str]] | None = None,
) -> None:
    """Insert one mcp_servers row directly (chosen id, no config ceremony)."""
    async with session_factory() as session:
        session.add(
            McpServer(
                id=server_id,
                name=f"srv-{server_id}",
                transport="stdio",
                command="cmd",
                tool_tags=tool_tags,
            )
        )
        await session.commit()


# -- delete ----------------------------------------------------------------


async def test_delete_unreferenced(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops")
        assert await store.delete_tag_def("file_ops") is True
        await session.commit()
    async with session_factory() as session:
        assert await ToolTagStore(session).get_tag_def("file_ops") is None


async def test_delete_absent_returns_false(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        assert await ToolTagStore(session).delete_tag_def("nope") is False


async def test_delete_in_use_rejected(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(session_factory, "s1", tool_tags={"read_file": ["file_ops"]})
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops")
        await session.commit()
    async with session_factory() as session:
        store = ToolTagStore(session)
        with pytest.raises(McpTagInUse) as excinfo:
            await store.delete_tag_def("file_ops")
        assert excinfo.value.server_ids == ("s1",)
        # Still defined, assignment untouched.
        assert await store.get_tag_def("file_ops") is not None


async def test_delete_force_cascades(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(
        session_factory,
        "s1",
        tool_tags={"read_file": ["file_ops", "keep_me"], "write_file": ["file_ops"]},
    )
    await _seed_server(session_factory, "s2", tool_tags={"read": ["file_ops"]})
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops")
        await store.create_tag_def(name="keep_me")
        await session.commit()
    async with session_factory() as session:
        store = ToolTagStore(session)
        assert await store.delete_tag_def("file_ops", force=True) is True
        await session.commit()
    async with session_factory() as session:
        assert await store.get_tag_def("file_ops") is None
        maps = await store.all_tag_maps()
        assert maps["s1"] == {"read_file": frozenset({"keep_me"})}
        assert maps["s2"] == {}
```

Note: `all_tag_maps` — the assignment read surface these tests assert against — is implemented in Step 3 below (Task 5's filter consumes it too).

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/mcp/test_tagging.py -v -k delete`
Expected: FAIL — `McpTagInUse` import error / `delete_tag_def` missing.

- [ ] **Step 3: Implement delete + the assignment read helper**

In `backend/src/octave/mcp/errors.py`: add `"McpTagInUse"` to `__all__` and append:

```python
class McpTagInUse(McpError):
    """Delete blocked: per-server assignments still reference this tag
    (issue #22). ``server_ids`` lists the offending servers."""

    def __init__(self, message: str, *, server_ids: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.server_ids = server_ids
```

In `backend/src/octave/mcp/tagging.py`: extend the models import to `from octave.db.models import McpServer, McpToolTagDef` and the errors import to `from octave.mcp.errors import McpTagInUse, McpTagInvalidName, McpTagNameTaken`. Leave `__all__` as-is (`["TAG_NAME_PATTERN", "ToolTagStore"]` — the filter types arrive in Task 5). Add a module-level helper after `_parse_tag_map`:

```python
def _strip_tag(raw: Any, tag: str) -> dict[str, list[str]] | None:
    """Remove ``tag`` from every tool entry; empty entries are dropped and an
    emptied map becomes NULL. Returns a fresh dict (JSON mutation detection
    needs reassignment, not in-place edits)."""
    stripped = {
        tool: sorted(t for t in tags if t != tag)
        for tool, tags in _parse_tag_map(raw).items()
    }
    stripped = {tool: tags for tool, tags in stripped.items() if tags}
    return stripped or None
```

Add to `ToolTagStore` (after `update_tag_def`):

```python
    # -- assignment reads (shared by the filter) ---------------------

    async def all_tag_maps(self) -> dict[str, dict[str, frozenset[str]]]:
        """server_id → {tool_name: tags} for every server, tolerantly parsed.

        Registry-agnostic: rows exist independently of live fleet membership
        (a stopped server's tags survive and resolve on next connect).
        """
        rows = (await self._session.execute(select(McpServer))).scalars().all()
        return {row.id: _parse_tag_map(row.tool_tags) for row in rows}

    async def delete_tag_def(self, name: str, *, force: bool = False) -> bool:
        """Delete one definition. Referenced + ``force=False`` raises
        ``McpTagInUse``; ``force=True`` strips the tag from every assignment
        map in the same transaction. Returns existence (idempotent for
        absent names)."""
        row = await self._session.get(McpToolTagDef, name)
        if row is None:
            return False
        server_rows = (await self._session.execute(select(McpServer))).scalars().all()
        referencing = [
            s
            for s in server_rows
            if any(name in tags for tags in _parse_tag_map(s.tool_tags).values())
        ]
        if referencing and not force:
            offenders = ", ".join(sorted(s.id for s in referencing))
            raise McpTagInUse(
                f"tool tag {name!r} is assigned on servers: {offenders}",
                server_ids=tuple(sorted(s.id for s in referencing)),
            )
        for s in referencing:
            s.tool_tags = _strip_tag(s.tool_tags, name)
        await self._session.delete(row)
        await self._session.flush()
        return True
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/mcp/test_tagging.py -v`
Expected: all PASS (including the delete tests).

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/mcp/errors.py backend/src/octave/mcp/tagging.py backend/tests/mcp/test_tagging.py
git commit -m "feat(mcp): tag-def delete with reference guard and force cascade (issue #22)"
```

---

### Task 4: `assign_tags` / `unassign_tags` — write-side validation

**Files:**
- Modify: `backend/src/octave/mcp/errors.py`
- Modify: `backend/src/octave/mcp/tagging.py`
- Test: `backend/tests/mcp/test_tagging.py`

- [ ] **Step 1: Write the failing tests**

Add `McpConfigError, McpTagUndefined` to the errors import at the top of `backend/tests/mcp/test_tagging.py`; append:

```python
# -- assignment ------------------------------------------------------------


async def test_assign_valid_tags(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(session_factory, "s1")
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops")
        await store.assign_tags(server_id="s1", tool_name="read_file", tags=["file_ops"])
        await session.commit()
    async with session_factory() as session:
        maps = await ToolTagStore(session).all_tag_maps()
        assert maps["s1"] == {"read_file": frozenset({"file_ops"})}


async def test_assign_rejects_undefined_tag(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(session_factory, "s1")
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops")
        with pytest.raises(McpTagUndefined) as excinfo:
            await store.assign_tags(
                server_id="s1", tool_name="read_file", tags=["file_ops", "nope"]
            )
        assert excinfo.value.tags == ("nope",)


async def test_assign_rejects_invalid_tag_name(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(session_factory, "s1")
    async with session_factory() as session:
        store = ToolTagStore(session)
        with pytest.raises(McpTagInvalidName):
            await store.assign_tags(server_id="s1", tool_name="x", tags=["Bad_Name"])


async def test_assign_unknown_server_raises(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops")
        with pytest.raises(McpConfigError):
            await store.assign_tags(server_id="nope", tool_name="x", tags=["file_ops"])


async def test_assign_replaces_and_empty_clears(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(session_factory, "s1", tool_tags={"read_file": ["old_tag"]})
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops")
        await store.create_tag_def(name="context_retrieval")
        # Full replacement, not a union:
        await store.assign_tags(
            server_id="s1", tool_name="read_file", tags=["file_ops", "context_retrieval"]
        )
        assert "old_tag" not in {
            t
            for tags in (await store.all_tag_maps())["s1"].values()
            for t in tags
        }
        # Empty list clears the entry; emptied map becomes NULL:
        await store.assign_tags(server_id="s1", tool_name="read_file", tags=[])
        assert (await store.all_tag_maps())["s1"] == {}


async def test_unassign(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(
        session_factory, "s1", tool_tags={"read_file": ["file_ops"], "keep": ["file_ops"]}
    )
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.unassign_tags(server_id="s1", tool_name="read_file")
        await session.commit()
    async with session_factory() as session:
        maps = await ToolTagStore(session).all_tag_maps()
        assert maps["s1"] == {"keep": frozenset({"file_ops"})}
        # Unknown server -> config error; unknown tool key is a no-op.
        with pytest.raises(McpConfigError):
            await store.unassign_tags(server_id="nope", tool_name="x")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/mcp/test_tagging.py -v -k "assign or unassign"`
Expected: FAIL — `assign_tags` / `McpTagUndefined` missing.

- [ ] **Step 3: Implement**

In `backend/src/octave/mcp/errors.py`: add `"McpTagUndefined"` to `__all__`, append:

```python
class McpTagUndefined(McpError):
    """Assignment references tags with no definition (issue #22).
    ``tags`` lists the offenders (deduplicated, first-seen order)."""

    def __init__(self, message: str, *, tags: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.tags = tags
```

In `backend/src/octave/mcp/tagging.py`: extend the errors import to include `McpTagUndefined`; extend `__all__` with nothing new (still store-only). Add to `ToolTagStore` (after `all_tag_maps`):

```python
    # -- assignment writes --------------------------------------------

    async def assign_tags(
        self, *, server_id: str, tool_name: str, tags: Sequence[str]
    ) -> None:
        """Full replacement of one tool's tags (vault ``upsert`` semantics;
        empty list clears). Validates format then definition of every tag;
        tool names are NOT validated against discovery — tags are declarative
        and may precede first discovery. Unknown server id ->
        ``McpConfigError``."""
        server = await self._get_server_row(server_id)
        for tag in tags:
            if not TAG_NAME_PATTERN.match(tag):
                raise McpTagInvalidName(f"invalid tool tag name: {tag!r}")
        undefined = [
            tag
            for tag in dict.fromkeys(tags)
            if await self._session.get(McpToolTagDef, tag) is None
        ]
        if undefined:
            raise McpTagUndefined(
                f"undefined tool tags: {', '.join(repr(t) for t in undefined)}",
                tags=tuple(undefined),
            )
        mapping = {
            tool: sorted(tag_set)
            for tool, tag_set in _parse_tag_map(server.tool_tags).items()
        }
        if tags:
            mapping[tool_name] = sorted(set(tags))
        else:
            mapping.pop(tool_name, None)
        server.tool_tags = mapping or None  # fresh dict: JSON change detection
        await self._session.flush()

    async def unassign_tags(self, *, server_id: str, tool_name: str) -> None:
        """Remove one tool's tags entirely. Unknown server id ->
        ``McpConfigError``; unknown tool key is a no-op."""
        server = await self._get_server_row(server_id)
        mapping = {
            tool: sorted(tag_set)
            for tool, tag_set in _parse_tag_map(server.tool_tags).items()
        }
        mapping.pop(tool_name, None)
        server.tool_tags = mapping or None
        await self._session.flush()

    async def _get_server_row(self, server_id: str) -> McpServer:
        server = await self._session.get(McpServer, server_id)
        if server is None:
            raise McpConfigError(f"mcp server {server_id!r}: unknown id")
        return server
```

Also extend the tagging imports: `from octave.mcp.errors import McpConfigError, McpTagInUse, McpTagInvalidName, McpTagNameTaken, McpTagUndefined` and `from collections.abc import Sequence` (top of module).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/mcp/test_tagging.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/mcp/errors.py backend/src/octave/mcp/tagging.py backend/tests/mcp/test_tagging.py
git commit -m "feat(mcp): per-tool tag assignment with write-side validation (issue #22)"
```

---

### Task 5: `ToolTagFilter` — types, `tagged_inventory`, `tags_for`, `defined_tags`

**Files:**
- Modify: `backend/src/octave/mcp/tagging.py`
- Test: `backend/tests/mcp/test_tagging_filter.py` (create)

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/mcp/test_tagging_filter.py`:

```python
"""ToolTagFilter: read-side join over ToolRegistry + stored tag maps.

Registry side: the FakeManager/FakeClient fakes from test_registry (no SDK,
no subprocess). Store side: real SQLite via session_factory, McpServer rows
seeded with ids matching the fake manager.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.db.models import McpServer
from octave.mcp.errors import McpConfigError
from octave.mcp.registry import ToolRegistry
from octave.mcp.tagging import ToolTagFilter, ToolTagStore
from octave.mcp.types import ToolInfo
from tests.mcp.test_registry import FakeManager


def _tool(name: str) -> ToolInfo:
    return ToolInfo(name=name, description=name, input_schema={"type": "object"})


def _registry_with(**servers: list[str]) -> FakeManager:
    """FakeManager with one connected server per kwarg; tools = value list."""
    manager = FakeManager()
    for server_id, tool_names in servers.items():
        manager.add(server_id, name=server_id.title()).tools = [
            _tool(n) for n in tool_names
        ]
    return manager


async def _seed(
    session_factory: async_sessionmaker[AsyncSession],
    server_id: str,
    tool_tags: dict[str, list[str]] | None = None,
) -> None:
    async with session_factory() as session:
        session.add(
            McpServer(
                id=server_id,
                name=server_id.title(),
                transport="stdio",
                command="cmd",
                tool_tags=tool_tags,
            )
        )
        await session.commit()


# -- tagged_inventory --------------------------------------------------------


async def test_tagged_inventory_joins_tags(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    registry = ToolRegistry(manager=_registry_with(s1=["read_file", "write_file"]))
    await _seed(session_factory, "s1", {"read_file": ["file_ops"]})
    async with session_factory() as session:
        filt = ToolTagFilter(registry=registry, store=ToolTagStore(session))
        inventory = await filt.tagged_inventory()
    assert len(inventory) == 1
    assert inventory[0].inventory.server_id == "s1"
    by_name = {t.tool.name: t for t in inventory[0].tools}
    assert by_name["read_file"].tags == frozenset({"file_ops"})
    assert by_name["write_file"].tags == frozenset()
    assert by_name["read_file"].server_id == "s1"
    assert by_name["read_file"].server_name == "S1"


async def test_tagged_inventory_rowless_server_untagged(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # Fleet entry without a config row (explicit-configs boot): all untagged.
    registry = ToolRegistry(manager=_registry_with(s1=["x"]))
    async with session_factory() as session:
        filt = ToolTagFilter(registry=registry, store=ToolTagStore(session))
        inventory = await filt.tagged_inventory()
    assert inventory[0].tools[0].tags == frozenset()


async def test_corrupt_map_degrades_to_untagged(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    registry = ToolRegistry(manager=_registry_with(s1=["x"]))
    async with session_factory() as session:
        session.add(
            McpServer(
                id="s1", name="S1", transport="stdio", command="cmd", tool_tags="garbage"
            )
        )
        await session.commit()
    async with session_factory() as session:
        filt = ToolTagFilter(registry=registry, store=ToolTagStore(session))
        inventory = await filt.tagged_inventory()
    assert inventory[0].tools[0].tags == frozenset()


# -- tags_for / defined_tags ---------------------------------------------------


async def test_tags_for(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    registry = ToolRegistry(manager=_registry_with(s1=["read_file"]))
    await _seed(session_factory, "s1", {"read_file": ["file_ops", "context_retrieval"]})
    async with session_factory() as session:
        filt = ToolTagFilter(registry=registry, store=ToolTagStore(session))
        assert await filt.tags_for(server_id="s1", tool_name="read_file") == (
            frozenset({"file_ops", "context_retrieval"})
        )
        assert await filt.tags_for(server_id="s1", tool_name="unknown") == frozenset()
        with pytest.raises(McpConfigError):
            await filt.tags_for(server_id="nope", tool_name="read_file")


async def test_defined_tags_passthrough(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    registry = ToolRegistry(manager=_registry_with())
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops")
        await session.commit()
    async with session_factory() as session:
        filt = ToolTagFilter(registry=registry, store=ToolTagStore(session))
        defs = await filt.defined_tags()
    assert [d.name for d in defs] == ["file_ops"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/mcp/test_tagging_filter.py -v`
Expected: FAIL — `ToolTagFilter` not importable.

- [ ] **Step 3: Implement the filter types + methods**

In `backend/src/octave/mcp/tagging.py`: extend imports —
`from dataclasses import dataclass`,
`from octave.mcp.registry import ServerToolInventory, ToolRegistry`,
`from octave.mcp.types import ToolInfo`.
Extend `__all__` to:

```python
__all__ = [
    "ServerTaggedInventory",
    "TAG_NAME_PATTERN",
    "TaggedTool",
    "ToolTagFilter",
    "ToolTagStore",
]
```

Append after `ToolTagStore`:

```python
@dataclass(frozen=True)
class TaggedTool:
    """One discovered tool with its resolved internal tags."""

    tool: ToolInfo
    tags: frozenset[str]
    server_id: str
    server_name: str


@dataclass(frozen=True)
class ServerTaggedInventory:
    """One server's inventory with resolved tags — composes (not duplicates)
    the registry's ``ServerToolInventory`` freshness/state fields."""

    inventory: ServerToolInventory
    tools: list[TaggedTool]


class ToolTagFilter:
    """Read-side join: ``ToolRegistry`` inventory × stored ``tool_tags`` maps.

    Stateless beyond its collaborators — every query re-reads the stored maps,
    so tag edits are visible on the next call with no invalidation. Unknown
    tag names are legal on read (read paths never validate against defs;
    only write paths do).
    """

    def __init__(self, *, registry: ToolRegistry, store: ToolTagStore) -> None:
        self._registry = registry
        self._store = store

    async def tagged_inventory(self) -> list[ServerTaggedInventory]:
        """Per-server inventory with tags attached, registration order.
        Stale inventories refresh through the registry's normal path."""
        maps = await self._store.all_tag_maps()
        result: list[ServerTaggedInventory] = []
        for inventory in await self._registry.inventory():
            tag_map = maps.get(inventory.server_id, {})
            result.append(
                ServerTaggedInventory(
                    inventory=inventory,
                    tools=[
                        TaggedTool(
                            tool=tool,
                            tags=tag_map.get(tool.name, frozenset()),
                            server_id=inventory.server_id,
                            server_name=inventory.server_name,
                        )
                        for tool in inventory.tools
                    ],
                )
            )
        return result

    async def tags_for(self, *, server_id: str, tool_name: str) -> frozenset[str]:
        """Tags for one tool; unknown server id -> ``McpConfigError`` (the
        registry's semantics, preserved on read)."""
        await self._registry.tools_for(server_id)  # unknown id -> McpConfigError
        maps = await self._store.all_tag_maps()
        return maps.get(server_id, {}).get(tool_name, frozenset())

    async def defined_tags(self) -> list[McpToolTagDef]:
        """The user's tag registry (passthrough to the store)."""
        return await self._store.list_tag_defs()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/mcp/test_tagging_filter.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/mcp/tagging.py backend/tests/mcp/test_tagging_filter.py
git commit -m "feat(mcp): ToolTagFilter read-side join (issue #22)"
```

---

### Task 6: `tools_by_tag` — OR / AND filtering

**Files:**
- Modify: `backend/src/octave/mcp/tagging.py`
- Test: `backend/tests/mcp/test_tagging_filter.py`

- [ ] **Step 1: Write the failing tests**

Append to `backend/tests/mcp/test_tagging_filter.py`:

```python
# -- tools_by_tag --------------------------------------------------------------


async def _two_server_filter(
    session_factory: async_sessionmaker[AsyncSession],
) -> ToolTagFilter:
    registry = ToolRegistry(
        manager=_registry_with(s1=["read_file", "write_file"], s2=["kb_search"])
    )
    await _seed(session_factory, "s1", {"read_file": ["file_ops", "context_retrieval"]})
    await _seed(session_factory, "s2", {"kb_search": ["context_retrieval"]})
    session = session_factory()  # left open for the test's lifetime
    return ToolTagFilter(registry=registry, store=ToolTagStore(session))


async def test_tools_by_tag_or(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    filt = await _two_server_filter(session_factory)
    hits = await filt.tools_by_tag("context_retrieval")
    assert sorted((t.server_id, t.tool.name) for t in hits) == [
        ("s1", "read_file"),
        ("s2", "kb_search"),
    ]


async def test_tools_by_tag_multiple_or(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    filt = await _two_server_filter(session_factory)
    hits = await filt.tools_by_tag("file_ops", "context_retrieval")
    # OR: every tool carrying at least one, each listed once.
    assert sorted((t.server_id, t.tool.name) for t in hits) == [
        ("s1", "read_file"),
        ("s2", "kb_search"),
    ]


async def test_tools_by_tag_match_all(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    filt = await _two_server_filter(session_factory)
    hits = await filt.tools_by_tag("file_ops", "context_retrieval", match_all=True)
    assert [(t.server_id, t.tool.name) for t in hits] == [("s1", "read_file")]
    assert await filt.tools_by_tag("file_ops", "nope", match_all=True) == []


async def test_tools_by_tag_none_lists_everything(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    filt = await _two_server_filter(session_factory)
    hits = await filt.tools_by_tag()
    assert sorted((t.server_id, t.tool.name) for t in hits) == [
        ("s1", "read_file"),
        ("s1", "write_file"),
        ("s2", "kb_search"),
    ]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/mcp/test_tagging_filter.py -v -k tools_by_tag`
Expected: FAIL — `tools_by_tag` missing.

- [ ] **Step 3: Implement**

Add to `ToolTagFilter` (before `tagged_inventory`):

```python
    async def tools_by_tag(
        self, *tags: str, match_all: bool = False
    ) -> list[TaggedTool]:
        """Fleet-wide filtered tools. OR by default (any tag matches);
        ``match_all=True`` requires all. No tags passed = tag-agnostic
        listing: every discovered tool. Unknown tag names are legal (empty
        result if nothing carries them)."""
        wanted = frozenset(tags)
        hits: list[TaggedTool] = []
        for server in await self.tagged_inventory():
            for tagged in server.tools:
                if not wanted:
                    hits.append(tagged)
                elif match_all:
                    if wanted <= tagged.tags:
                        hits.append(tagged)
                elif wanted & tagged.tags:
                    hits.append(tagged)
        return hits
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/mcp/test_tagging_filter.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/mcp/tagging.py backend/tests/mcp/test_tagging_filter.py
git commit -m "feat(mcp): tools_by_tag OR/AND filtering (issue #22)"
```

---

### Task 7: Package exports, glossary, full verification

**Files:**
- Modify: `backend/src/octave/mcp/__init__.py`
- Modify: `GLOSSARY.md`

- [ ] **Step 1: Export from the package**

In `backend/src/octave/mcp/__init__.py`: extend the errors import to include `McpTagInUse, McpTagInvalidName, McpTagNameTaken, McpTagUndefined`; add a new import line after the registry import:

```python
from octave.mcp.tagging import (
    ServerTaggedInventory,
    TaggedTool,
    ToolTagFilter,
    ToolTagStore,
)
```

Add to `__all__` (alphabetical): `"McpTagInUse"`, `"McpTagInvalidName"`, `"McpTagNameTaken"`, `"McpTagUndefined"`, `"ServerTaggedInventory"`, `"TaggedTool"`, `"ToolTagFilter"`, `"ToolTagStore"`.

- [ ] **Step 2: Glossary entry**

In `GLOSSARY.md`, replace the placeholder block:

```markdown
**Injected vs searchable tools**:

_(to be defined — settling this is the open design work of #22)_
```

with:

```markdown
**Tool tag**:
An internal Octave annotation on a discovered MCP tool, drawn from a
user-defined registry (`mcp_tool_tag_defs`), stored per server as a
`{tool_name: [tags]}` map on the config row. Drives the **filtering surface
only** (#22) — availability to the model is decided elsewhere (see *Injected
vs searchable tools*).
_Avoid_: "MCP annotation" (tags never travel to the server — MCP has no
tool-annotation primitive), "label" (reserved for GitHub triage labels)

**Injected vs searchable tools**:

_(to be defined — settling this moved to the Context Manager availability
ticket, split out of #22 on 2026-11-30)_
```

- [ ] **Step 3: Full verification**

Run from `backend/`:

```bash
uv run pytest -v 2>&1 | tail -5
uv run ruff check src tests
uv run mypy src tests
```

Expected: full suite PASS (no regressions — registry/manager/sync/inference modules are byte-identical), ruff and mypy clean.

- [ ] **Step 4: Commit**

```bash
git add backend/src/octave/mcp/__init__.py GLOSSARY.md
git commit -m "feat(mcp): export tool tagging surface, glossary Tool tag (issue #22)"
git push
```

---

## Out of scope (follow-up tickets — do not implement)

HTTP endpoints (`/mcp/tags`, `GET /mcp/tools?tag=...`), frontend UI,
availability tiers (injected/searchable/auto-inject), Context Manager vault
builder, sync/manager tag awareness, tag rename. See spec §7.
