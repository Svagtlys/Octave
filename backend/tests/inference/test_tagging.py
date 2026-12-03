"""ModelTagStore: tag-def registry + per-model assignments (real SQLite).

Uses the shared session_factory fixture (tests/conftest.py): temp-file
SQLite through create_sqlite_engine, constraints live. The store never
commits; tests commit explicitly.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.inference.errors import (
    AdapterError,
    ModelTagConfigMissing,
    ModelTagInUse,
    ModelTagInvalidName,
    ModelTagNameTaken,
    ModelTagUndefined,
)
from octave.inference.tagging import ModelTagStore


# -- errors ----------------------------------------------------------------


@pytest.mark.parametrize(
    "exc_cls",
    [
        ModelTagInvalidName,
        ModelTagNameTaken,
        ModelTagUndefined,
        ModelTagInUse,
        ModelTagConfigMissing,
    ],
)
def test_tag_errors_subclass_adapter_error(exc_cls: type) -> None:
    assert issubclass(exc_cls, AdapterError)


def test_tag_in_use_carries_model_ids() -> None:
    exc = ModelTagInUse("in use", model_ids=("m_a", "m_b"))
    assert exc.model_ids == ("m_a", "m_b")


def test_tag_undefined_carries_tags() -> None:
    exc = ModelTagUndefined("undefined", tags=("ghost",))
    assert exc.tags == ("ghost",)


# -- tag definitions -----------------------------------------------------------


async def test_create_and_get_def(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ModelTagStore(session)
        defn = await store.create_tag_def(name="thinking", description="Deep work")
        await session.commit()
        assert defn.name == "thinking"
        assert defn.description == "Deep work"

    async with session_factory() as session:
        got = await ModelTagStore(session).get_tag_def("thinking")
        assert got is not None
        assert got.description == "Deep work"
        assert got.created_at.tzinfo is not None


async def test_create_and_list_defs(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ModelTagStore(session)
        await store.create_tag_def(name="zeta")
        await store.create_tag_def(name="alpha")
        await session.commit()
    async with session_factory() as session:
        defs = await ModelTagStore(session).list_tag_defs()
        assert [d.name for d in defs] == ["alpha", "zeta"]


@pytest.mark.parametrize(
    "bad",
    ["", "Thinking", "9lives", "tag with space", "kebab-case", "x" * 65, "ünïcode"],
)
async def test_create_rejects_invalid_names(
    session_factory: async_sessionmaker[AsyncSession], bad: str
) -> None:
    async with session_factory() as session:
        with pytest.raises(ModelTagInvalidName):
            await ModelTagStore(session).create_tag_def(name=bad)


async def test_create_duplicate_taken(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ModelTagStore(session)
        await store.create_tag_def(name="quick")
        with pytest.raises(ModelTagNameTaken):
            await store.create_tag_def(name="quick")


async def test_update_description(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ModelTagStore(session)
        await store.create_tag_def(name="quick", description="old")
        updated = await store.update_tag_def("quick", description="new")
        await session.commit()
        assert updated is not None
        assert updated.description == "new"
        assert await store.update_tag_def("nope", description="x") is None
