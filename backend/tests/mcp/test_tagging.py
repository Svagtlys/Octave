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
