"""probe_model_tags: def auto-create, additive union, failure reporting.

Real SQLite through the shared session_factory fixture. The probe never
commits and never raises (spec #189 D1/D2/D4); tests commit explicitly.
"""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.db.inference_store import InferenceConfigStore
from octave.db.model_tags import (
    DETECTED_DEF_DESCRIPTION,
    ModelTagStore,
    probe_model_tags,
)


def _model_info(id: str = "m", extra: dict | None = None, **kw) -> dict:
    """pi-catalog entry shim (Phase 5): the derivation now consumes plain
    pi ModelInfo dicts; tests build them the old dataclass way."""
    entry = {"id": id, **(extra or {})}
    entry.update(kw)
    return entry



VISION: dict = {"architecture": {"modality": "image"}}


def _model(mid: str, extra: dict | None = None) -> dict:
    return _model_info(id=mid, extra=extra or {})


async def _seed_config(session_factory) -> None:
    async with session_factory() as session:
        await InferenceConfigStore(session).upsert(
            adapter="openai",
            base_url="http://e.test/v1",
            default_model=None,
            api_key=None,
            clear_api_key=False,
        )
        await session.commit()


async def test_probe_creates_missing_defs_with_conventional_description(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory)
    async with session_factory() as session:
        report = await probe_model_tags([_model("m1", VISION)], ModelTagStore(session))
        await session.commit()
    assert report.ok is True
    assert report.models_derived == 1
    assert report.defs_created == ("vision",)
    assert report.error is None
    async with session_factory() as session:
        store = ModelTagStore(session)
        defn = await store.get_tag_def("vision")
        assert defn is not None
        assert defn.description == DETECTED_DEF_DESCRIPTION
        assert await store.tags_for(model_id="m1") == frozenset({"vision"})


async def test_probe_never_touches_an_existing_def(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory)
    async with session_factory() as session:
        await ModelTagStore(session).create_tag_def(
            name="vision", description="my own meaning"
        )
        await session.commit()
    async with session_factory() as session:
        report = await probe_model_tags([_model("m1", VISION)], ModelTagStore(session))
        await session.commit()
    assert report.defs_created == ()
    async with session_factory() as session:
        defn = await ModelTagStore(session).get_tag_def("vision")
        assert defn is not None and defn.description == "my own meaning"


async def test_probe_union_is_additive(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory)
    async with session_factory() as session:
        await ModelTagStore(session).create_tag_def(name="coding")
        await ModelTagStore(session).assign_tags(model_id="m1", tags=["coding"])
        await session.commit()
    async with session_factory() as session:
        report = await probe_model_tags([_model("m1", VISION)], ModelTagStore(session))
        await session.commit()
    assert report.models_derived == 1
    async with session_factory() as session:
        assert await ModelTagStore(session).tags_for(model_id="m1") == frozenset(
            {"vision", "coding"}
        )


async def test_probe_writes_nothing_when_all_present(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory)
    async with session_factory() as session:
        await ModelTagStore(session).create_tag_def(name="vision")
        await ModelTagStore(session).assign_tags(model_id="m1", tags=["vision"])
        await session.commit()
    async with session_factory() as session:
        store = ModelTagStore(session)
        report = await probe_model_tags([_model("m1", VISION)], store)
        await session.commit()
    assert report.ok is True
    assert report.models_derived == 0
    async with session_factory() as session:
        assert await ModelTagStore(session).tags_for(model_id="m1") == frozenset(
            {"vision"}
        )


async def test_probe_reports_missing_config(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        report = await probe_model_tags([_model("m1", VISION)], ModelTagStore(session))
    assert report.ok is False
    assert "inference config" in (report.error or "")


async def test_probe_readds_a_user_deleted_tag(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """D2 accepted consequence: deletions hold only until the next probe."""
    await _seed_config(session_factory)
    async with session_factory() as session:
        await probe_model_tags([_model("m1", VISION)], ModelTagStore(session))
        await session.commit()
    async with session_factory() as session:
        await ModelTagStore(session).assign_tags(model_id="m1", tags=[])
        await session.commit()
    async with session_factory() as session:
        report = await probe_model_tags([_model("m1", VISION)], ModelTagStore(session))
        await session.commit()
    assert report.models_derived == 1
    async with session_factory() as session:
        assert await ModelTagStore(session).tags_for(model_id="m1") == frozenset(
            {"vision"}
        )


async def test_probe_counts_multiple_models(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_config(session_factory)
    async with session_factory() as session:
        report = await probe_model_tags(
            [
                _model("m1", VISION),
                _model("m2", {"supports_tools": True}),
                _model("m3"),
            ],
            ModelTagStore(session),
        )
        await session.commit()
    assert report.models_derived == 2
    assert report.defs_created == ("vision", "tools")  # creation order = model order
