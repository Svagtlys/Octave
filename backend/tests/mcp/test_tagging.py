"""ToolTagStore: tag-def registry + per-tool assignments (real SQLite).

Uses the shared session_factory fixture (tests/conftest.py): temp-file
SQLite through create_sqlite_engine, constraints live. The store never
commits; tests commit explicitly.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.db.models import McpServer
from octave.mcp.errors import (
    McpConfigError,
    McpTagInUse,
    McpTagInvalidName,
    McpTagNameTaken,
    McpTagUndefined,
)
from octave.mcp.tagging import ToolTagStore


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


# -- assignment ------------------------------------------------------------


async def test_assign_valid_tags(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(session_factory, "s1")
    async with session_factory() as session:
        store = ToolTagStore(session)
        await store.create_tag_def(name="file_ops")
        await store.assign_tags(
            server_id="s1", tool_name="read_file", tags=["file_ops"]
        )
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
            server_id="s1",
            tool_name="read_file",
            tags=["file_ops", "context_retrieval"],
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
        session_factory,
        "s1",
        tool_tags={"read_file": ["file_ops"], "keep": ["file_ops"]},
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


# -- tag_map_for (issue #194) ----------------------------------------------------


async def test_tag_map_for_round_trip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(session_factory, "s1", tool_tags={"deploy": ["ops", "safe"]})
    async with session_factory() as session:
        tag_map = await ToolTagStore(session).tag_map_for("s1")
    assert tag_map == {"deploy": frozenset({"ops", "safe"})}


async def test_tag_map_for_empty_is_empty_dict(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(session_factory, "s1")  # tool_tags NULL
    async with session_factory() as session:
        assert await ToolTagStore(session).tag_map_for("s1") == {}


async def test_tag_map_for_corrupt_degrades_untagged(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_server(session_factory, "s1", tool_tags={"deploy": "not-a-list"})
    async with session_factory() as session:
        assert await ToolTagStore(session).tag_map_for("s1") == {}


async def test_tag_map_for_unknown_server_raises(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        with pytest.raises(McpConfigError):
            await ToolTagStore(session).tag_map_for("nope")
