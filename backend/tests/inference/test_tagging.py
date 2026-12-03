"""ModelTagStore: tag-def registry + per-model assignments (real SQLite).

Uses the shared session_factory fixture (tests/conftest.py): temp-file
SQLite through create_sqlite_engine, constraints live. The store never
commits; tests commit explicitly.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.db.models import InferenceConfig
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


# -- assignments ----------------------------------------------------------------


async def _seed_config(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    model_tags: dict[str, list[str]] | None = None,
) -> None:
    """Insert the singleton config row directly (no config-store ceremony)."""
    async with session_factory() as session:
        session.add(
            InferenceConfig(
                id="default",
                adapter="openai",
                base_url="http://x/v1",
                model_tags=model_tags,
            )
        )
        await session.commit()


async def test_assign_requires_saved_config(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        store = ModelTagStore(session)
        await store.create_tag_def(name="quick")
        with pytest.raises(ModelTagConfigMissing):
            await store.assign_tags(model_id="m", tags=["quick"])


async def test_assign_validates_definition(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory)
    async with session_factory() as session:
        store = ModelTagStore(session)
        with pytest.raises(ModelTagUndefined) as excinfo:
            await store.assign_tags(model_id="m", tags=["ghost"])
        assert excinfo.value.tags == ("ghost",)


async def test_assign_validates_format(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory)
    async with session_factory() as session:
        with pytest.raises(ModelTagInvalidName):
            await ModelTagStore(session).assign_tags(model_id="m", tags=["Bad Tag"])


async def test_assign_full_replacement_and_clear(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory)
    async with session_factory() as session:
        store = ModelTagStore(session)
        await store.create_tag_def(name="quick")
        await store.create_tag_def(name="coding")
        await store.assign_tags(model_id="m_a", tags=["quick", "coding"])
        await store.assign_tags(model_id="m_a", tags=["coding"])  # replaces
        await store.assign_tags(model_id="m_b", tags=["quick"])
        await session.commit()
    async with session_factory() as session:
        row = await session.get(InferenceConfig, "default")
        assert row is not None
        assert row.model_tags == {"m_a": ["coding"], "m_b": ["quick"]}

    async with session_factory() as session:
        await ModelTagStore(session).assign_tags(model_id="m_b", tags=[])
        await session.commit()
    async with session_factory() as session:
        row = await session.get(InferenceConfig, "default")
        assert row is not None
        assert row.model_tags == {"m_a": ["coding"]}


async def test_unassign(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory, model_tags={"m_a": ["quick"]})
    async with session_factory() as session:
        store = ModelTagStore(session)
        await store.unassign_tags(model_id="m_a")
        await store.unassign_tags(model_id="ghost")  # no-op
        await session.commit()
    async with session_factory() as session:
        row = await session.get(InferenceConfig, "default")
        assert row is not None
        assert row.model_tags is None


async def test_delete_unreferenced(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory)
    async with session_factory() as session:
        store = ModelTagStore(session)
        await store.create_tag_def(name="quick")
        assert await store.delete_tag_def("quick") is True
        await session.commit()
    async with session_factory() as session:
        assert await ModelTagStore(session).get_tag_def("quick") is None


async def test_delete_absent_returns_false(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        assert await ModelTagStore(session).delete_tag_def("nope") is False


async def test_delete_referenced_rejects_then_force_cascades(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(
        session_factory, model_tags={"m_a": ["quick"], "m_b": ["coding"]}
    )
    async with session_factory() as session:
        store = ModelTagStore(session)
        await store.create_tag_def(name="quick")
        with pytest.raises(ModelTagInUse) as excinfo:
            await store.delete_tag_def("quick")
        assert excinfo.value.model_ids == ("m_a",)
        assert await store.delete_tag_def("quick", force=True) is True
        await session.commit()
    async with session_factory() as session:
        assert await ModelTagStore(session).get_tag_def("quick") is None
        row = await session.get(InferenceConfig, "default")
        assert row is not None
        assert row.model_tags == {"m_b": ["coding"]}


async def test_corrupt_map_degrades_to_untagged(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory, model_tags={"m_a": "not-a-list"})  # type: ignore[dict-item]
    async with session_factory() as session:
        store = ModelTagStore(session)
        await store.create_tag_def(name="quick")
        assert await store.delete_tag_def("quick") is True  # scan finds no refs
        await session.commit()


# -- read surface ---------------------------------------------------------------


async def test_resolve_lexicographic_first(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(
        session_factory,
        model_tags={"zebra-8b": ["quick"], "alpha-3b": ["quick"], "other": ["coding"]},
    )
    async with session_factory() as session:
        assert await ModelTagStore(session).resolve_model("quick") == "alpha-3b"


async def test_resolve_miss_returns_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory, model_tags={"m_a": ["quick"]})
    async with session_factory() as session:
        assert await ModelTagStore(session).resolve_model("ghost") is None


async def test_resolve_without_config_row(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        assert await ModelTagStore(session).resolve_model("quick") is None


async def test_models_by_tag_or_and_all(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(
        session_factory,
        model_tags={"m_a": ["quick", "coding"], "m_b": ["quick"], "m_c": ["coding"]},
    )
    async with session_factory() as session:
        store = ModelTagStore(session)
        assert await store.models_by_tag("quick") == ["m_a", "m_b"]
        assert await store.models_by_tag("quick", "coding") == ["m_a", "m_b", "m_c"]
        assert await store.models_by_tag("quick", "coding", match_all=True) == ["m_a"]
        assert await store.models_by_tag("ghost") == []
        assert await store.models_by_tag() == ["m_a", "m_b", "m_c"]


async def test_tags_for(session_factory: async_sessionmaker[AsyncSession]) -> None:
    await _seed_config(session_factory, model_tags={"m_a": ["quick"]})
    async with session_factory() as session:
        store = ModelTagStore(session)
        assert await store.tags_for(model_id="m_a") == frozenset({"quick"})
        assert await store.tags_for(model_id="ghost") == frozenset()


async def test_resolve_corrupt_map_degrades(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory, model_tags="not-a-dict")  # type: ignore[arg-type]
    async with session_factory() as session:
        store = ModelTagStore(session)
        assert await store.resolve_model("quick") is None
        assert await store.models_by_tag("quick") == []
