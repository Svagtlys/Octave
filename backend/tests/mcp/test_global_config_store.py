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
