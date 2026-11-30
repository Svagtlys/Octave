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
                id="s1",
                name="S1",
                transport="stdio",
                command="cmd",
                tool_tags="garbage",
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
