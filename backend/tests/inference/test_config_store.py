"""InferenceConfigStore: singleton get/upsert, key keep/clear, redaction.

Uses the shared ``session_factory`` fixture (fresh SQLite file per test,
tests/conftest.py). The store never commits — tests commit explicitly.
"""

from octave.inference.config_store import (
    SINGLETON_ID,
    InferenceConfigEntry,
    InferenceConfigStore,
)


async def test_get_returns_none_when_unsaved(session_factory) -> None:
    async with session_factory() as session:
        assert await InferenceConfigStore(session).get() is None


async def test_upsert_inserts_singleton(session_factory) -> None:
    async with session_factory() as session:
        store = InferenceConfigStore(session)
        entry = await store.upsert(
            adapter="openai",
            base_url="http://ollama:11434/v1",
            default_model="llama3.1",
            api_key="sk-secret1234",
        )
        await session.commit()
        assert entry.adapter == "openai"
        assert entry.api_key == "sk-secret1234"
        assert entry.default_model == "llama3.1"
        assert await store.get() == entry


async def test_upsert_updates_same_row(session_factory) -> None:
    async with session_factory() as session:
        store = InferenceConfigStore(session)
        await store.upsert(
            adapter="openai", base_url="http://a/v1", default_model=None, api_key="k"
        )
        entry = await store.upsert(
            adapter="openai", base_url="http://b/v1", default_model="m", api_key=None
        )
        await session.commit()
        assert entry.base_url == "http://b/v1"
        assert entry.default_model == "m"
        assert entry.api_key == "k"  # None keeps the stored key


async def test_clear_api_key_wins_over_provided_key(session_factory) -> None:
    async with session_factory() as session:
        store = InferenceConfigStore(session)
        await store.upsert(
            adapter="openai", base_url="http://a/v1", default_model=None, api_key="k"
        )
        entry = await store.upsert(
            adapter="openai",
            base_url="http://a/v1",
            default_model=None,
            api_key="new",
            clear_api_key=True,
        )
        assert entry.api_key == ""


async def test_insert_with_none_key_stores_empty(session_factory) -> None:
    async with session_factory() as session:
        store = InferenceConfigStore(session)
        entry = await store.upsert(
            adapter="openai", base_url="http://a/v1", default_model=None, api_key=None
        )
        assert entry.api_key == ""


def test_repr_redacts_api_key() -> None:
    entry = InferenceConfigEntry(
        adapter="openai",
        base_url="http://a/v1",
        api_key="supersecret",
        default_model=None,
    )
    assert "supersecret" not in repr(entry)
    assert "***" in repr(entry)


async def test_to_adapter_config_projection(session_factory) -> None:
    async with session_factory() as session:
        store = InferenceConfigStore(session)
        entry = await store.upsert(
            adapter="openai",
            base_url="http://ollama:11434/v1",
            default_model="llama3.1",
            api_key="sk-abc",
        )
    config = entry.to_adapter_config()
    assert config.adapter == "openai"
    assert config.base_url == "http://ollama:11434/v1"
    assert config.api_key == "sk-abc"
    assert config.default_model == "llama3.1"
    # env-only knobs keep AdapterConfig defaults
    assert config.timeout_seconds == 120.0
    assert config.max_retries == 2


async def test_singleton_id_constant() -> None:
    assert SINGLETON_ID == "default"
