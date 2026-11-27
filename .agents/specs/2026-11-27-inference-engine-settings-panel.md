# Inference Engine Settings Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give owners a Settings UI to configure the inference engine (adapter, endpoint URL, API key, model) with DB-backed persistence and immediate hot-swap of the running adapter.

**Architecture:** A singleton `inference_config` DB row (Alembic-migrated) becomes the source of truth once saved, seeded by env vars otherwise. `InferenceConfigStore` (mirrors `McpConfigStore`: never commits) + `/api/settings/inference` routes (GET/PUT/models/adapters, `require_owner` on writes) hot-swap `app.state.inference_adapter`, retiring the old adapter (closed at lifespan shutdown so in-flight turns survive). The frontend `SettingsView` replaces the `/settings` placeholder using the existing bespoke UI primitives (ADR-0001).

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, pytest + pytest-asyncio; React + TypeScript, TanStack Router (hand-written route tree), CSS Modules, vitest + testing-library.

**Spec:** [`.agents/specs/2026-11-27-inference-engine-settings-panel-design.md`](2026-11-27-inference-engine-settings-panel-design.md) · Branch: `feature/inference-engine-settings-panel` · Draft PR: https://github.com/Svagtlys/Octave/pull/166

**Conventions you need (read before starting):**
- Backend commands run from `backend/`; frontend from `frontend/`.
- Stores take one `AsyncSession` and **never commit** — routes own transaction boundaries.
- `api_key` is a secret: never log it, never serialize it in a response.
- Tests: fresh SQLite file per test (fixtures in `backend/tests/conftest.py`), `app.state` fakes on a bare `FastAPI()` + `httpx.AsyncClient(ASGITransport)` (pattern: `backend/tests/routes/test_summaries.py`).
- UI: only primitives from `frontend/src/components/ui` (Button, Input, Select, Field, Card, Badge, Tooltip), CSS Modules with `var(--color-*, fallback)` tokens.

---

### Task 1: `InferenceConfig` ORM model + Alembic migration

**Files:**
- Create: `backend/src/octave/db/models/inference.py`
- Modify: `backend/src/octave/db/models/__init__.py`
- Create: `backend/src/octave/db/migrations/versions/a1b2c3d4e5f6_inference_config.py`
- Modify: `backend/tests/db/test_migrations.py:13-23` (`EXPECTED_TABLES`)

- [ ] **Step 1: Add the table to `EXPECTED_TABLES` (failing test)**

In `backend/tests/db/test_migrations.py`, change the set:

```python
EXPECTED_TABLES = {
    "users",
    "agents",
    "participants",
    "sessions",
    "session_participants",
    "events",
    "mcp_servers",
    "vault_items",
    "agent_instances",
    "inference_config",
}
```

- [ ] **Step 2: Run the migration tests to verify they fail**

Run: `uv run pytest tests/db/test_migrations.py -v`
Expected: `test_upgrade_creates_all_tables` FAILS with `assert ... inference_config` missing; `test_migrated_schema_matches_models` also fails (no model yet — it only compares tables that exist, so it may pass; the table-set assertion is the red one).

- [ ] **Step 3: Create the ORM model**

Create `backend/src/octave/db/models/inference.py`:

```python
"""Inference engine configuration persistence (issue #57).

Singleton row (id = "default"): its existence means "saved via Settings";
absence means "fall back to env". ``api_key`` is a secret — never log it;
redact ``***`` per the coding rules.
"""

from datetime import datetime

from sqlalchemy import Text
from sqlalchemy.orm import Mapped, mapped_column

from octave.db.models.base import Base, UTCDateTime, utcnow

__all__ = ["InferenceConfig"]


class InferenceConfig(Base):
    """The one configured inference engine. Fields mirror
    ``octave.inference.config.AdapterConfig`` minus the env-only tuning
    knobs (``timeout_seconds``/``max_retries``)."""

    __tablename__ = "inference_config"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    """Fixed singleton id ``"default"`` — the store never generates ids."""
    adapter: Mapped[str] = mapped_column(Text, nullable=False)
    """Registry name or ``module.path:ClassName`` import string."""
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    api_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    """Secret; empty string = unset. Never returned by any route."""
    default_model: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
```

- [ ] **Step 4: Register the model**

In `backend/src/octave/db/models/__init__.py`, add the import (alphabetically after `instances`) and the `__all__` entry:

```python
from octave.db.models.inference import InferenceConfig
from octave.db.models.instances import AgentInstance
from octave.db.models.mcp import McpServer
```

and in `__all__` add `"InferenceConfig",` (alphabetical: after `"Event",`).

- [ ] **Step 5: Create the migration**

Create `backend/src/octave/db/migrations/versions/a1b2c3d4e5f6_inference_config.py` (`f2a6c8d0e4b7` is the chain head):

```python
"""inference config singleton table

Revision ID: a1b2c3d4e5f6
Revises: f2a6c8d0e4b7
Create Date: 2026-11-27
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = 'a1b2c3d4e5f6'
down_revision: str | None = 'f2a6c8d0e4b7'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'inference_config',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('adapter', sa.Text(), nullable=False),
        sa.Column('base_url', sa.Text(), nullable=False),
        sa.Column('api_key', sa.Text(), nullable=False),
        sa.Column('default_model', sa.Text(), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade() -> None:
    op.drop_table('inference_config')
```

- [ ] **Step 6: Run the migration tests to verify they pass**

Run: `uv run pytest tests/db/test_migrations.py -v`
Expected: all PASS, including `test_migrated_schema_matches_models` (the chain and the ORM now agree).

- [ ] **Step 7: Commit**

```bash
git add src/octave/db/models/inference.py src/octave/db/models/__init__.py src/octave/db/migrations/versions/a1b2c3d4e5f6_inference_config.py tests/db/test_migrations.py
git commit -m "feat(db): inference_config singleton table for settings panel (#57)"
```

---

### Task 2: `InferenceConfigStore` + `InferenceConfigEntry`

**Files:**
- Create: `backend/src/octave/inference/config_store.py`
- Test: `backend/tests/inference/test_config_store.py`

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/inference/test_config_store.py`:

```python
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
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/inference/test_config_store.py -v`
Expected: collection error — `ModuleNotFoundError: No module named 'octave.inference.config_store'`.

- [ ] **Step 3: Implement the store**

Create `backend/src/octave/inference/config_store.py`:

```python
"""Inference config persistence — the singleton ``inference_config`` row.

Plane-owned store (the McpConfigStore pattern, issue #57): one
``AsyncSession`` per instance, **never commits** — routes own transaction
boundaries. ``api_key`` is a secret: the entry's ``__repr__`` redacts it and
no route ever serializes it.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import InferenceConfig
from octave.inference.config import AdapterConfig

__all__ = ["SINGLETON_ID", "InferenceConfigEntry", "InferenceConfigStore"]

SINGLETON_ID = "default"
"""Fixed PK — there is exactly one inference config."""


@dataclass(frozen=True)
class InferenceConfigEntry:
    """The saved inference config, ready to project into an AdapterConfig."""

    adapter: str
    base_url: str
    api_key: str
    default_model: str | None

    def __repr__(self) -> str:
        return (
            f"InferenceConfigEntry(adapter={self.adapter!r}, "
            f"base_url={self.base_url!r}, api_key='***', "
            f"default_model={self.default_model!r})"
        )

    def to_adapter_config(self) -> AdapterConfig:
        """The single projection point. ``timeout_seconds``/``max_retries``
        are env-only knobs and keep their ``AdapterConfig`` defaults."""
        return AdapterConfig(
            adapter=self.adapter,
            base_url=self.base_url,
            api_key=self.api_key,
            default_model=self.default_model,
        )


def _to_entry(row: InferenceConfig) -> InferenceConfigEntry:
    return InferenceConfigEntry(
        adapter=row.adapter,
        base_url=row.base_url,
        api_key=row.api_key,
        default_model=row.default_model,
    )


class InferenceConfigStore:
    """CRUD over the singleton ``inference_config`` row. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self) -> InferenceConfigEntry | None:
        row = await self._session.get(InferenceConfig, SINGLETON_ID)
        return None if row is None else _to_entry(row)

    async def upsert(
        self,
        *,
        adapter: str,
        base_url: str,
        default_model: str | None,
        api_key: str | None,
        clear_api_key: bool = False,
    ) -> InferenceConfigEntry:
        """Insert or update the singleton.

        Key semantics (spec §HTTP Surface): ``api_key=None`` keeps the stored
        key; **only** ``clear_api_key=True`` removes it — clear wins over any
        provided value.
        """
        row = await self._session.get(InferenceConfig, SINGLETON_ID)
        if row is None:
            row = InferenceConfig(
                id=SINGLETON_ID,
                adapter=adapter,
                base_url=base_url,
                default_model=default_model,
                api_key="" if (clear_api_key or api_key is None) else api_key,
            )
            self._session.add(row)
        else:
            row.adapter = adapter
            row.base_url = base_url
            row.default_model = default_model
            if clear_api_key:
                row.api_key = ""
            elif api_key is not None:
                row.api_key = api_key
        await self._session.flush()
        return _to_entry(row)
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/inference/test_config_store.py -v`
Expected: all PASS (including the replaced repr test).

- [ ] **Step 5: Commit**

```bash
git add src/octave/inference/config_store.py tests/inference/test_config_store.py
git commit -m "feat(inference): InferenceConfigStore singleton persistence (#57)"
```

---

### Task 3: Routes file — `GET ""` + `GET /adapters`, mounted in `app.py`

**Files:**
- Create: `backend/src/octave/routes/settings_inference.py`
- Modify: `backend/src/octave/app.py` (imports + `include_router`)
- Test: `backend/tests/routes/test_inference_settings_routes.py`

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/routes/test_inference_settings_routes.py`:

```python
"""Inference settings routes (issue #57).

Harness pattern from tests/routes/test_summaries.py, minus the vec mirror
(this plane never touches vault_items): plain create_sqlite_engine +
Base.metadata.create_all, DummyHasher auth, bootstrap owner.
"""

from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, User
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.settings_inference import router as settings_inference_router


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'settings.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(settings_inference_router, prefix="/api")
    yield app, factory
    await engine.dispose()


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _bootstrap_owner(client: AsyncClient) -> None:
    response = await client.post(
        "/api/auth/bootstrap",
        json={"username": "alice", "password": "pw", "display_name": "Alice"},
    )
    assert response.status_code == 201


async def _make_member(factory, username: str = "bob") -> None:
    """Seed a member directly (login works via DummyHasher on app.state)."""
    async with factory() as session:
        session.add(
            User(
                username=username,
                display_name="Bob",
                role="member",
                password_hash=DummyHasher().hash("pw"),
            )
        )
        await session.commit()


async def _login(client: AsyncClient, username: str) -> None:
    response = await client.post(
        "/api/auth/login", json={"username": username, "password": "pw"}
    )
    assert response.status_code == 200


# -- GET "" -------------------------------------------------------------------


async def test_get_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/settings/inference")).status_code == 401


async def test_get_without_row_reports_env_source(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference")
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "env"
    assert body["adapter"] == "openai"
    assert body["base_url"] == "http://localhost:11434/v1"  # InferenceSettings default
    assert body["api_key_set"] is False
    assert body["api_key_hint"] is None


# -- GET /adapters --------------------------------------------------------------


async def test_adapters_lists_registry_names(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/adapters")
    assert response.status_code == 200
    assert response.json() == {"adapters": ["openai"]}


async def test_adapters_member_can_read(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        assert (await client.get("/api/settings/inference/adapters")).status_code == 200
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -v`
Expected: collection error — `ModuleNotFoundError: No module named 'octave.routes.settings_inference'`.

- [ ] **Step 3: Implement routes (GET surface)**

Create `backend/src/octave/routes/settings_inference.py`:

```python
"""Inference engine settings HTTP surface (issue #57).

GET is readable by any authenticated user; writes and model fetching are
owner-only (instance-wide infrastructure — the auth spec's "uniform feature
access" does not extend to engine control). The stored API key never leaves
the backend: responses carry ``api_key_set`` + a last-4 ``api_key_hint``.
Routes own commits (deps compose ``get_db_session``).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user
from octave.db.deps import get_db_session
from octave.db.models import User
from octave.inference.config import InferenceSettings
from octave.inference.config_store import InferenceConfigEntry, InferenceConfigStore

__all__ = ["router"]

router = APIRouter(prefix="/settings/inference", tags=["settings"])


class InferenceConfigResponse(BaseModel):
    source: Literal["db", "env"]
    adapter: str
    base_url: str
    default_model: str | None
    api_key_set: bool
    api_key_hint: str | None


class AdapterListResponse(BaseModel):
    adapters: list[str]


def _key_hint(api_key: str) -> str | None:
    """Last 4 chars for the UI's "Saved (••••1234)" affordance; None when
    unset. Never the key itself."""
    return api_key[-4:] if api_key else None


def _to_response(entry: InferenceConfigEntry, *, source: Literal["db", "env"]) -> InferenceConfigResponse:
    return InferenceConfigResponse(
        source=source,
        adapter=entry.adapter,
        base_url=entry.base_url,
        default_model=entry.default_model,
        api_key_set=bool(entry.api_key),
        api_key_hint=_key_hint(entry.api_key),
    )


@router.get("")
async def get_inference_config(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> InferenceConfigResponse:
    """The saved row when present; otherwise the env bootstrap config
    (shape-identical, ``source: "env"``)."""
    entry = await InferenceConfigStore(session).get()
    if entry is not None:
        return _to_response(entry, source="db")
    env = InferenceSettings()
    return InferenceConfigResponse(
        source="env",
        adapter=env.adapter,
        base_url=env.base_url,
        default_model=env.default_model,
        api_key_set=bool(env.api_key),
        api_key_hint=_key_hint(env.api_key),
    )


@router.get("/adapters")
async def list_adapters(
    user: Annotated[User, Depends(get_current_user)],
) -> AdapterListResponse:
    """Registered adapter names for the dropdown (read-only, no secrets)."""
    from octave.inference.registry import default_registry

    return AdapterListResponse(adapters=default_registry.names())
```

- [ ] **Step 4: Mount in the app**

In `backend/src/octave/app.py`, add the import after the sessions import:

```python
from octave.routes.sessions import router as sessions_router
from octave.routes.settings_inference import router as settings_inference_router
```

and after the sessions include:

```python
app.include_router(sessions_router, prefix="/api")
app.include_router(settings_inference_router, prefix="/api")
```

- [ ] **Step 5: Run to verify pass**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py tests/test_health.py -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add src/octave/routes/settings_inference.py src/octave/app.py tests/routes/test_inference_settings_routes.py
git commit -m "feat(routes): inference settings read surface (#57)"
```

---

### Task 4: `PUT ""` — save + adapter hot-swap

**Files:**
- Modify: `backend/src/octave/routes/settings_inference.py`
- Test: `backend/tests/routes/test_inference_settings_routes.py` (append)

- [ ] **Step 1: Append the failing tests**

Append to `backend/tests/routes/test_inference_settings_routes.py`:

```python
# -- PUT "" ---------------------------------------------------------------------

from octave.inference import OpenAIAdapter  # noqa: E402  (appends, section order)


async def test_put_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        response = await client.put(
            "/api/settings/inference",
            json={"adapter": "openai", "base_url": "http://x/v1"},
        )
        assert response.status_code == 401


async def test_put_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.put(
            "/api/settings/inference",
            json={"adapter": "openai", "base_url": "http://x/v1"},
        )
        assert response.status_code == 403


async def test_put_saves_and_reports_db_source(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference",
            json={
                "adapter": "openai",
                "base_url": "http://ollama:11434/v1",
                "default_model": "llama3.1",
                "api_key": "sk-secret1234",
            },
        )
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "db"
    assert body["api_key_set"] is True
    assert body["api_key_hint"] == "1234"
    assert "sk-secret1234" not in response.text  # never serialized


async def test_put_blank_key_keeps_stored_key(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.put(
            "/api/settings/inference",
            json={
                "adapter": "openai",
                "base_url": "http://a/v1",
                "api_key": "sk-secret1234",
            },
        )
        second = await client.put(
            "/api/settings/inference",
            json={"adapter": "openai", "base_url": "http://b/v1"},
        )
    assert second.json()["api_key_hint"] == "1234"


async def test_put_clear_flag_removes_key(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        await client.put(
            "/api/settings/inference",
            json={
                "adapter": "openai",
                "base_url": "http://a/v1",
                "api_key": "sk-secret1234",
            },
        )
        cleared = await client.put(
            "/api/settings/inference",
            json={
                "adapter": "openai",
                "base_url": "http://a/v1",
                "clear_api_key": True,
            },
        )
    assert cleared.json()["api_key_set"] is False
    assert cleared.json()["api_key_hint"] is None


async def test_put_unknown_adapter_is_400(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference",
            json={"adapter": "bogus", "base_url": "http://a/v1"},
        )
    assert response.status_code == 400
    assert "Known adapters" in response.json()["detail"]
    from octave.inference.config_store import InferenceConfigStore

    async with factory() as session:
        assert await InferenceConfigStore(session).get() is None  # nothing written


async def test_put_malformed_url_is_422(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference",
            json={"adapter": "openai", "base_url": "not-a-url"},
        )
    assert response.status_code == 422


async def test_put_hot_swaps_and_retires_adapter(app_and_factory) -> None:
    app, _ = app_and_factory
    from tests.agent.fakes import ScriptedAdapter

    old = ScriptedAdapter([])
    app.state.inference_adapter = old
    app.state.inference_adapter_name = "fake"
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.put(
            "/api/settings/inference",
            json={
                "adapter": "openai",
                "base_url": "http://ollama:11434/v1",
                "default_model": "llama3.1",
            },
        )
    assert response.status_code == 200
    assert isinstance(app.state.inference_adapter, OpenAIAdapter)
    assert app.state.inference_adapter_name == "openai"
    assert app.state.inference_adapter_retired == [old]
    # the retired adapter is NOT closed — in-flight turns must survive
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -v -k put`
Expected: FAIL — 405/404 (PUT route missing) or assertion failures.

- [ ] **Step 3: Implement PUT + hot-swap**

In `backend/src/octave/routes/settings_inference.py`, extend the imports (merge into the existing import block):

```python
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, HttpUrl

from octave.auth.deps import get_current_user, require_owner
from octave.inference.config import AdapterConfig, InferenceSettings
from octave.inference.errors import AdapterError
from octave.inference.registry import default_registry
```

Move the `default_registry` import from inside `list_adapters` to the top-level block (delete the function-local import).

Add the request model after `AdapterListResponse`:

```python
class UpdateInferenceConfigRequest(BaseModel):
    adapter: str
    base_url: HttpUrl
    default_model: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False
```

Add the swap helper and route:

```python
def _swap_adapter(request: Request, config: AdapterConfig) -> None:
    """Publish a fresh adapter built from the saved config; RETIRE (never
    close) the previous one — in-flight turns/sockets hold it and must
    finish on their engine. ``inference_lifespan`` closes retired adapters
    at shutdown (spec §Hot-Swap Mechanics)."""
    new_adapter = default_registry.create(config)
    previous = getattr(request.app.state, "inference_adapter", None)
    request.app.state.inference_adapter = new_adapter
    request.app.state.inference_adapter_name = config.adapter
    if previous is not None:
        retired = getattr(request.app.state, "inference_adapter_retired", None)
        if retired is None:
            retired = []
            request.app.state.inference_adapter_retired = retired
        retired.append(previous)


@router.put("")
async def put_inference_config(
    body: UpdateInferenceConfigRequest,
    request: Request,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> InferenceConfigResponse:
    """Save the singleton config and hot-swap the live adapter.

    Adapter resolution happens BEFORE the write, so an unknown name can
    never persist (loud 400, row untouched)."""
    try:
        default_registry.resolve(body.adapter)
    except AdapterError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    entry = await InferenceConfigStore(session).upsert(
        adapter=body.adapter,
        base_url=str(body.base_url),
        default_model=body.default_model,
        api_key=body.api_key or None,
        clear_api_key=body.clear_api_key,
    )
    await session.commit()
    _swap_adapter(request, entry.to_adapter_config())
    return _to_response(entry, source="db")
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/octave/routes/settings_inference.py tests/routes/test_inference_settings_routes.py
git commit -m "feat(routes): inference settings save with adapter hot-swap (#57)"
```

---

### Task 5: `GET /models` — proxy `list_models()` as connection test

**Files:**
- Modify: `backend/src/octave/routes/settings_inference.py`
- Test: `backend/tests/routes/test_inference_settings_routes.py` (append)

- [ ] **Step 1: Append the failing tests**

Append to `backend/tests/routes/test_inference_settings_routes.py`:

```python
# -- GET /models ------------------------------------------------------------------

from octave.inference.adapter import InferenceAdapter  # noqa: E402
from octave.inference.config import AdapterConfig  # noqa: E402
from octave.inference.errors import AdapterConnectionError  # noqa: E402
from octave.inference.types import ModelInfo  # noqa: E402


class _ModelsAdapter(InferenceAdapter):
    """Serves a fixed model list, or raises the given exception."""

    def __init__(self, models: list[ModelInfo] | Exception) -> None:
        super().__init__(AdapterConfig(adapter="fake", base_url="http://fake.test/v1"))
        self._models = models

    async def complete(self, request):  # pragma: no cover - unused
        raise NotImplementedError

    def stream(self, request):  # pragma: no cover - unused
        raise NotImplementedError

    async def embed(self, request):  # pragma: no cover - unused
        raise NotImplementedError

    async def list_models(self) -> list[ModelInfo]:
        if isinstance(self._models, Exception):
            raise self._models
        return self._models


async def test_models_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/settings/inference/models")).status_code == 401


async def test_models_member_is_403(app_and_factory) -> None:
    app, factory = app_and_factory
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        assert (await client.get("/api/settings/inference/models")).status_code == 403


async def test_models_lists_served_models(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.inference_adapter = _ModelsAdapter(
        [ModelInfo(id="llama3.1", owned_by="ollama"), ModelInfo(id="qwen")]
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 200
    assert response.json() == {
        "models": [
            {"id": "llama3.1", "owned_by": "ollama"},
            {"id": "qwen", "owned_by": None},
        ]
    }


async def test_models_engine_unreachable_is_502(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.inference_adapter = _ModelsAdapter(
        AdapterConnectionError("connection refused")
    )
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 502
    assert "connection refused" in response.json()["detail"]


async def test_models_without_adapter_is_503(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/settings/inference/models")
    assert response.status_code == 503
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -v -k models`
Expected: FAIL — 404 (route missing).

- [ ] **Step 3: Implement**

In `backend/src/octave/routes/settings_inference.py`, add models after `AdapterListResponse`:

```python
class ModelOption(BaseModel):
    id: str
    owned_by: str | None = None


class ModelListResponse(BaseModel):
    models: list[ModelOption]
```

Add the route (owner-only: it contacts the endpoint with the stored key):

```python
@router.get("/models")
async def list_inference_models(
    request: Request,
    user: Annotated[User, Depends(require_owner)],
) -> ModelListResponse:
    """Served models from the adapter built from the SAVED config — doubles
    as the connection test. Unreachable engine -> 502 (AdapterError maps at
    this boundary); no adapter on state -> 503 (summaries precedent)."""
    adapter = getattr(request.app.state, "inference_adapter", None)
    if adapter is None:
        raise HTTPException(
            status_code=503, detail="inference adapter not configured"
        )
    try:
        models = await adapter.list_models()
    except AdapterError as exc:
        raise HTTPException(
            status_code=502, detail=str(exc) or "engine unreachable"
        ) from exc
    return ModelListResponse(
        models=[ModelOption(id=m.id, owned_by=m.owned_by) for m in models]
    )
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/routes/test_inference_settings_routes.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/octave/routes/settings_inference.py tests/routes/test_inference_settings_routes.py
git commit -m "feat(routes): inference model discovery proxy (#57)"
```

---

### Task 6: Lifespan — DB precedence at boot + close retired adapters at shutdown

**Files:**
- Modify: `backend/src/octave/inference/lifespan.py`
- Test: `backend/tests/inference/test_lifespan.py` (extend)

- [ ] **Step 1: Append the failing tests**

Append to `backend/tests/inference/test_lifespan.py`:

```python
"""DB precedence + retired-adapter close additions (issue #57)."""

import asyncio

from octave.inference.config import AdapterConfig
from octave.inference.config_store import InferenceConfigStore
from octave.inference.lifespan import resolve_boot_config


async def test_resolve_boot_config_prefers_saved_row(session_factory) -> None:
    async with session_factory() as session:
        await InferenceConfigStore(session).upsert(
            adapter="openai",
            base_url="http://saved:11434/v1",
            default_model="saved-model",
            api_key="sk-abc",
        )
        await session.commit()
    app = FastAPI()
    app.state.db_session_factory = session_factory
    config = await resolve_boot_config(app)
    assert config.base_url == "http://saved:11434/v1"
    assert config.default_model == "saved-model"
    assert config.api_key == "sk-abc"


async def test_resolve_boot_config_env_without_row(session_factory) -> None:
    app = FastAPI()
    app.state.db_session_factory = session_factory
    config = await resolve_boot_config(app)
    assert config.base_url == "http://localhost:11434/v1"  # env default


async def test_resolve_boot_config_env_without_factory() -> None:
    app = FastAPI()
    config = await resolve_boot_config(app)
    assert config.adapter == "openai"


async def test_resolve_boot_config_corrupt_row_falls_back(session_factory) -> None:
    """A saved adapter that can't resolve must not brick boot — warn and
    fall back to env (MCP skip-corrupt-row posture)."""
    async with session_factory() as session:
        await InferenceConfigStore(session).upsert(
            adapter="totally-bogus", base_url="http://x/v1",
            default_model=None, api_key=None,
        )
        await session.commit()
    app = FastAPI()
    app.state.db_session_factory = session_factory
    config = await resolve_boot_config(app)
    assert config.base_url == "http://localhost:11434/v1"


def test_retired_adapters_closed_on_shutdown() -> None:
    class ClosingAdapter:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    app = FastAPI(lifespan=inference_lifespan)
    retired = ClosingAdapter()
    with TestClient(app) as _:
        app.state.inference_adapter_retired.append(retired)
        live = app.state.inference_adapter
    assert retired.closed  # retired closed
    assert live is not None  # current closed too (httpx client disposed; cheap observable: no raise)
```

The file already imports `FastAPI`, `TestClient`, `inference_lifespan` at the top — the additions above need no extra imports beyond what's listed.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/inference/test_lifespan.py -v`
Expected: FAIL — `ImportError: cannot import name 'resolve_boot_config'`.

- [ ] **Step 3: Rewrite the lifespan**

Replace `backend/src/octave/inference/lifespan.py` entirely:

```python
"""App lifespan for the inference engine (issues #60, #57).

Boot precedence: the saved ``inference_config`` row wins; no row — or a row
naming an unresolvable adapter — falls back to env ``InferenceSettings``.
The MCP skip-corrupt-row posture: Octave never bricks on a bad saved config.
Hot-swapped adapters are retired (not closed) by the settings routes and
closed here at shutdown, so in-flight turns finish on their engine.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from octave.inference.config import AdapterConfig, InferenceSettings
from octave.inference.config_store import InferenceConfigStore
from octave.inference.errors import AdapterError
from octave.inference.registry import default_registry

__all__ = ["inference_lifespan", "resolve_boot_config"]

logger = logging.getLogger(__name__)


async def resolve_boot_config(app: FastAPI) -> AdapterConfig:
    """Saved DB row > env settings. Unresolvable saved adapter: warn + env.

    Public for direct testing; the lifespan is otherwise a thin publisher.
    """
    factory = getattr(app.state, "db_session_factory", None)
    if factory is not None:
        async with factory() as session:
            entry = await InferenceConfigStore(session).get()
        if entry is not None:
            try:
                default_registry.resolve(entry.adapter)
            except AdapterError:
                logger.warning(
                    "saved inference adapter %r is unresolvable; "
                    "falling back to env settings",
                    entry.adapter,
                )
            else:
                return entry.to_adapter_config()
    return InferenceSettings().to_adapter_config()


@asynccontextmanager
async def inference_lifespan(app: FastAPI) -> AsyncIterator[None]:
    config = await resolve_boot_config(app)
    adapter = default_registry.create(config)
    app.state.inference_adapter = adapter
    app.state.inference_adapter_name = config.adapter
    app.state.inference_adapter_retired = []
    logger.info("inference adapter ready: %s", config.adapter)
    try:
        yield
    finally:
        await adapter.aclose()
        for retired in app.state.inference_adapter_retired:
            await retired.aclose()
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/inference/test_lifespan.py tests/inference -v`
Expected: all PASS.

- [ ] **Step 5: Backend full suite**

Run: `uv run pytest tests/ -v`
Expected: all PASS (the websocket/summaries suites read `app.state.inference_adapter` — unchanged contract; the new `inference_adapter_retired` state attr is additive).

- [ ] **Step 6: Commit**

```bash
git add src/octave/inference/lifespan.py tests/inference/test_lifespan.py
git commit -m "feat(inference): DB-precedent boot config and retired-adapter shutdown (#57)"
```

---

### Task 7: Frontend API client

**Files:**
- Create: `frontend/src/lib/api/inferenceSettings.ts`
- Test: `frontend/tests/inferenceSettings.test.ts`

- [ ] **Step 1: Write the failing tests**

Create `frontend/tests/inferenceSettings.test.ts`:

```ts
// Inference settings client (issue #57): URL/payload contract against the
// backend routes. The api_key is only ever SENT (never received); GET shape
// carries api_key_set + api_key_hint.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
}));
vi.mock('../src/lib/api/client', () => clientMocks);

import {
  fetchInferenceSettings,
  updateInferenceSettings,
  fetchInferenceModels,
  fetchInferenceAdapters,
} from '../src/lib/api/inferenceSettings';

beforeEach(() => vi.clearAllMocks());

describe('fetchInferenceSettings', () => {
  it('GETs the settings path', async () => {
    clientMocks.get.mockResolvedValue({
      source: 'db',
      adapter: 'openai',
      base_url: 'http://a/v1',
      default_model: null,
      api_key_set: false,
      api_key_hint: null,
    });
    const res = await fetchInferenceSettings();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/inference');
    expect(res.source).toBe('db');
  });
});

describe('updateInferenceSettings', () => {
  it('PUTs the full payload', async () => {
    clientMocks.put.mockResolvedValue({ source: 'db' });
    await updateInferenceSettings({
      adapter: 'openai',
      base_url: 'http://a/v1',
      default_model: 'm',
      api_key: 'sk-x',
      clear_api_key: false,
    });
    expect(clientMocks.put).toHaveBeenCalledWith('/api/settings/inference', {
      adapter: 'openai',
      base_url: 'http://a/v1',
      default_model: 'm',
      api_key: 'sk-x',
      clear_api_key: false,
    });
  });
});

describe('fetchInferenceModels', () => {
  it('unwraps the models envelope', async () => {
    clientMocks.get.mockResolvedValue({
      models: [{ id: 'm1', owned_by: null }],
    });
    const models = await fetchInferenceModels();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/inference/models');
    expect(models).toEqual([{ id: 'm1', owned_by: null }]);
  });
});

describe('fetchInferenceAdapters', () => {
  it('unwraps the adapters envelope', async () => {
    clientMocks.get.mockResolvedValue({ adapters: ['openai'] });
    const adapters = await fetchInferenceAdapters();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/inference/adapters');
    expect(adapters).toEqual(['openai']);
  });
});
```

- [ ] **Step 2: Run to verify failure**

Run: `npm run test -- inferenceSettings`
Expected: FAIL — cannot resolve `../src/lib/api/inferenceSettings`.

- [ ] **Step 3: Implement the client**

Create `frontend/src/lib/api/inferenceSettings.ts`:

```ts
// Inference engine settings API surface (issue #57). Mirrors the backend
// contract in backend/src/octave/routes/settings_inference.py. The API key
// never crosses the wire inbound — GET exposes only api_key_set + a last-4
// api_key_hint; a blank api_key on update keeps the stored key, and only
// clear_api_key removes it.
import { get, put } from './client';

export interface InferenceConfig {
  source: 'db' | 'env';
  adapter: string;
  base_url: string;
  default_model: string | null;
  api_key_set: boolean;
  api_key_hint: string | null;
}

export interface UpdateInferenceConfigInput {
  adapter: string;
  base_url: string;
  default_model: string | null;
  /** Omitted or empty = keep the stored key. */
  api_key?: string | null;
  clear_api_key?: boolean;
}

export interface ModelOption {
  id: string;
  owned_by: string | null;
}

export async function fetchInferenceSettings(): Promise<InferenceConfig> {
  return get<InferenceConfig>('/api/settings/inference');
}

export async function updateInferenceSettings(
  input: UpdateInferenceConfigInput
): Promise<InferenceConfig> {
  return put<InferenceConfig>('/api/settings/inference', input);
}

export async function fetchInferenceModels(): Promise<ModelOption[]> {
  const res = await get<{ models: ModelOption[] }>(
    '/api/settings/inference/models'
  );
  return res.models;
}

export async function fetchInferenceAdapters(): Promise<string[]> {
  const res = await get<{ adapters: string[] }>(
    '/api/settings/inference/adapters'
  );
  return res.adapters;
}
```

- [ ] **Step 4: Run to verify pass**

Run: `npm run test -- inferenceSettings`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/lib/api/inferenceSettings.ts tests/inferenceSettings.test.ts
git commit -m "feat(ui): inference settings API client (#57)"
```

(Run frontend commands from `frontend/`.)

---

### Task 8: `SettingsView` + router wiring

**Files:**
- Create: `frontend/src/views/SettingsView.tsx`
- Create: `frontend/src/views/SettingsView.module.css`
- Modify: `frontend/src/router.tsx:145-155` (settingsRoute)
- Test: `frontend/tests/SettingsView.test.tsx`

- [ ] **Step 1: Write the failing tests**

Create `frontend/tests/SettingsView.test.tsx`:

```tsx
// SettingsView (issue #57): hydration, dirty-gating, key keep/clear payload,
// member gating. Direct render (no router) inside TooltipProvider.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { TooltipProvider } from '../src/components/ui';
import SettingsView from '../src/views/SettingsView';

const api = vi.hoisted(() => ({
  fetchInferenceSettings: vi.fn(),
  updateInferenceSettings: vi.fn(),
  fetchInferenceModels: vi.fn(),
  fetchInferenceAdapters: vi.fn(),
}));
vi.mock('../src/lib/api/inferenceSettings', () => api);

const authMocks = vi.hoisted(() => ({ role: 'owner' as 'owner' | 'member' }));
vi.mock('../src/lib/auth/useAuth', () => ({
  useAuth: () => ({
    user: { id: 'u1', username: 'u', display_name: 'U', role: authMocks.role },
    status: 'authed',
    login: vi.fn(),
    logout: vi.fn(),
    bootstrap: vi.fn(),
  }),
}));

const config = {
  source: 'db' as const,
  adapter: 'openai',
  base_url: 'http://ollama:11434/v1',
  default_model: 'llama3.1',
  api_key_set: true,
  api_key_hint: '1234',
};

beforeEach(() => {
  vi.clearAllMocks();
  authMocks.role = 'owner';
  api.fetchInferenceSettings.mockResolvedValue(config);
  api.fetchInferenceAdapters.mockResolvedValue(['openai']);
  api.fetchInferenceModels.mockResolvedValue([]);
  api.updateInferenceSettings.mockResolvedValue(config);
});

function renderView() {
  return render(
    <TooltipProvider>
      <SettingsView />
    </TooltipProvider>
  );
}

describe('SettingsView', () => {
  it('hydrates the form from GET', async () => {
    renderView();
    expect(await screen.findByDisplayValue('http://ollama:11434/v1')).toBeTruthy();
    expect(screen.getByDisplayValue('llama3.1')).toBeTruthy();
    expect(screen.getByText(/Saved \(••••1234\)/)).toBeTruthy();
  });

  it('Save is disabled until the form is dirty', async () => {
    renderView();
    const save = await screen.findByRole('button', { name: 'Save' });
    expect(save.hasAttribute('disabled')).toBe(true);
    await userEvent.type(screen.getByDisplayValue('http://ollama:11434/v1'), '/x');
    expect(save.hasAttribute('disabled')).toBe(false);
  });

  it('blank key keeps the stored key: no api_key in the payload', async () => {
    renderView();
    const save = await screen.findByRole('button', { name: 'Save' });
    await userEvent.type(screen.getByDisplayValue('llama3.1'), '-2');
    await userEvent.click(save);
    await waitFor(() => expect(api.updateInferenceSettings).toHaveBeenCalledTimes(1));
    const payload = api.updateInferenceSettings.mock.calls[0][0];
    expect(payload).not.toHaveProperty('api_key');
    expect(payload.clear_api_key).toBe(false);
    expect(await screen.findByText(/Saved — active immediately/)).toBeTruthy();
  });

  it('typed key is sent as api_key', async () => {
    renderView();
    await userEvent.type(
      screen.getByLabelText('API Key'),
      'sk-newsecret9999'
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.updateInferenceSettings).toHaveBeenCalledTimes(1));
    expect(api.updateInferenceSettings.mock.calls[0][0].api_key).toBe('sk-newsecret9999');
  });

  it('Fetch models is disabled while the form is dirty', async () => {
    renderView();
    const fetchBtn = await screen.findByRole('button', { name: 'Fetch models' });
    expect(fetchBtn.hasAttribute('disabled')).toBe(false);
    await userEvent.type(screen.getByDisplayValue('http://ollama:11434/v1'), '?');
    expect(fetchBtn.hasAttribute('disabled')).toBe(true);
  });

  it('Fetch models reports the served list', async () => {
    api.fetchInferenceModels.mockResolvedValue([
      { id: 'llama3.1', owned_by: null },
      { id: 'qwen', owned_by: null },
    ]);
    renderView();
    await userEvent.click(await screen.findByRole('button', { name: 'Fetch models' }));
    expect(await screen.findByText(/Connected — 2 models found/)).toBeTruthy();
  });

  it('member sees the owner gate and cannot save or fetch', async () => {
    authMocks.role = 'member';
    renderView();
    expect(await screen.findByText(/Owner privileges required/)).toBeTruthy();
    expect(
      (await screen.findByRole('button', { name: 'Save' })).hasAttribute('disabled')
    ).toBe(true);
    expect(
      (await screen.findByRole('button', { name: 'Fetch models' })).hasAttribute(
        'disabled'
      )
    ).toBe(true);
  });
});
```

- [ ] **Step 2: Run to verify failure**

Run: `npm run test -- SettingsView`
Expected: FAIL — cannot resolve `../src/views/SettingsView`.

- [ ] **Step 3: Implement the view**

Create `frontend/src/views/SettingsView.tsx`:

```tsx
// Inference engine settings panel (issue #57): adapter, endpoint URL, API
// key, and model for the single configured engine. Owner-only writes; the
// key never crosses the wire (api_key_set + last-4 hint only). Saving
// hot-swaps the backend adapter — "active immediately".
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Button, Card, Field, Input, Select, Tooltip } from '../components/ui';
import { ApiError } from '../lib/api/client';
import { useAuth } from '../lib/auth/useAuth';
import {
  fetchInferenceAdapters,
  fetchInferenceModels,
  fetchInferenceSettings,
  updateInferenceSettings,
  type ModelOption,
  type UpdateInferenceConfigInput,
} from '../lib/api/inferenceSettings';
import styles from './SettingsView.module.css';

interface FormState {
  adapter: string;
  baseUrl: string;
  apiKey: string;
  defaultModel: string;
  clearApiKey: boolean;
}

interface Baseline {
  adapter: string;
  baseUrl: string;
  model: string;
}

function describeError(error: unknown, action: string): string {
  if (error instanceof ApiError) {
    return `Couldn't ${action} (${error.status}).`;
  }
  return `Couldn't ${action} — server unreachable.`;
}

export default function SettingsView() {
  const { user } = useAuth();
  const isOwner = user?.role === 'owner';

  const [loadState, setLoadState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [loadError, setLoadError] = useState<string | null>(null);
  const [baseline, setBaseline] = useState<Baseline | null>(null);
  const [keyHint, setKeyHint] = useState<string | null>(null);
  const [adapters, setAdapters] = useState<string[]>([]);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [form, setForm] = useState<FormState>({
    adapter: '',
    baseUrl: '',
    apiKey: '',
    defaultModel: '',
    clearApiKey: false,
  });
  const [modelsState, setModelsState] = useState<'idle' | 'loading' | 'ready' | 'error'>(
    'idle'
  );
  const [modelsMessage, setModelsMessage] = useState<string | null>(null);
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>(
    'idle'
  );
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const [config, adapterNames] = await Promise.all([
          fetchInferenceSettings(),
          fetchInferenceAdapters(),
        ]);
        if (cancelled) return;
        setForm({
          adapter: config.adapter,
          baseUrl: config.base_url,
          apiKey: '',
          defaultModel: config.default_model ?? '',
          clearApiKey: false,
        });
        setBaseline({
          adapter: config.adapter,
          baseUrl: config.base_url,
          model: config.default_model ?? '',
        });
        setKeyHint(config.api_key_hint);
        setAdapters(adapterNames);
        setLoadState('ready');
      } catch (err) {
        if (cancelled) return;
        setLoadError(describeError(err, 'load settings'));
        setLoadState('error');
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const dirty = useMemo(() => {
    if (baseline === null) return false;
    return (
      form.adapter !== baseline.adapter ||
      form.baseUrl !== baseline.baseUrl ||
      form.defaultModel !== baseline.model ||
      form.apiKey !== '' ||
      form.clearApiKey
    );
  }, [form, baseline]);

  const onSave = useCallback(async () => {
    setSaveState('saving');
    setSaveMessage(null);
    const input: UpdateInferenceConfigInput = {
      adapter: form.adapter,
      base_url: form.baseUrl,
      default_model: form.defaultModel.trim() === '' ? null : form.defaultModel.trim(),
      clear_api_key: form.clearApiKey,
    };
    if (form.apiKey !== '') {
      input.api_key = form.apiKey;
    }
    try {
      const res = await updateInferenceSettings(input);
      setBaseline({
        adapter: res.adapter,
        baseUrl: res.base_url,
        model: res.default_model ?? '',
      });
      setForm((f) => ({ ...f, apiKey: '', clearApiKey: false }));
      setKeyHint(res.api_key_hint);
      setSaveState('saved');
    } catch (err) {
      setSaveMessage(describeError(err, 'save settings'));
      setSaveState('error');
    }
  }, [form]);

  const onFetchModels = useCallback(async () => {
    setModelsState('loading');
    setModelsMessage(null);
    try {
      const list = await fetchInferenceModels();
      setModels(list);
      setModelsState('ready');
      setModelsMessage(`Connected — ${list.length} model${list.length === 1 ? '' : 's'} found.`);
    } catch (err) {
      setModelsState('error');
      setModelsMessage(describeError(err, 'reach the engine'));
    }
  }, []);

  return (
    <section>
      <h2>Settings</h2>
      {loadState === 'loading' && (
        <p className={styles.status} role="status">
          Loading settings…
        </p>
      )}
      {loadState === 'error' && (
        <p role="alert">
          {loadError}{' '}
          <Button variant="secondary" onClick={() => window.location.reload()}>
            Retry
          </Button>
        </p>
      )}
      {loadState === 'ready' && baseline !== null && (
        <Card className={styles.card} header={<strong>Inference Engine</strong>}>
          <div className={styles.form}>
            <Field htmlFor="inference-adapter" label="Adapter">
              <Select
                id="inference-adapter"
                options={adapters.map((a) => ({ value: a, label: a }))}
                value={form.adapter}
                onValueChange={(adapter) => setForm((f) => ({ ...f, adapter }))}
              />
            </Field>
            <Field htmlFor="inference-url" label="Endpoint URL">
              <Input
                id="inference-url"
                type="url"
                value={form.baseUrl}
                onChange={(e) => setForm((f) => ({ ...f, baseUrl: e.target.value }))}
              />
            </Field>
            <Field
              htmlFor="inference-key"
              label="API Key"
              description={
                keyHint
                  ? `Saved (••••${keyHint}) — leave blank to keep.`
                  : 'Stored server-side; never sent to the browser.'
              }
            >
              <div className={styles.keyRow}>
                <Input
                  id="inference-key"
                  type="password"
                  autoComplete="off"
                  value={form.apiKey}
                  placeholder={keyHint ? '••••••••' : ''}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, apiKey: e.target.value, clearApiKey: false }))
                  }
                />
                {keyHint !== null && !form.clearApiKey && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setForm((f) => ({ ...f, clearApiKey: true }))}
                  >
                    Remove key
                  </Button>
                )}
                {form.clearApiKey && (
                  <span className={styles.status}>Will be removed on save.</span>
                )}
              </div>
            </Field>
            <Field
              htmlFor="inference-model"
              label="Model"
              description="Free text, or pick a model fetched from the endpoint."
            >
              <div className={styles.modelRow}>
                <Input
                  id="inference-model"
                  value={form.defaultModel}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, defaultModel: e.target.value }))
                  }
                />
                {models.length > 0 && (
                  <Select
                    id="inference-model-pick"
                    options={models.map((m) => ({ value: m.id, label: m.id }))}
                    placeholder="Pick…"
                    onValueChange={(model) => setForm((f) => ({ ...f, defaultModel: model }))}
                  />
                )}
                <Tooltip
                  content={
                    dirty
                      ? 'Save first — fetch uses the saved config.'
                      : 'Fetch models served by the saved endpoint.'
                  }
                >
                  <span>
                    <Button
                      variant="secondary"
                      onClick={() => void onFetchModels()}
                      disabled={dirty || !isOwner || modelsState === 'loading'}
                    >
                      {modelsState === 'loading' ? 'Fetching…' : 'Fetch models'}
                    </Button>
                  </span>
                </Tooltip>
              </div>
              {modelsMessage !== null && (
                <p
                  role="status"
                  className={modelsState === 'error' ? styles.errorText : styles.success}
                >
                  {modelsMessage}
                </p>
              )}
            </Field>
            <div className={styles.actions}>
              <Button
                onClick={() => void onSave()}
                disabled={!dirty || !isOwner || saveState === 'saving'}
              >
                {saveState === 'saving' ? 'Saving…' : 'Save'}
              </Button>
              {!isOwner && (
                <span className={styles.status}>Owner privileges required.</span>
              )}
              {saveState === 'saved' && (
                <span className={styles.success} role="status">
                  Saved — active immediately.
                </span>
              )}
              {saveState === 'error' && (
                <span className={styles.errorText} role="alert">
                  {saveMessage}
                </span>
              )}
            </div>
          </div>
        </Card>
      )}
    </section>
  );
}
```

- [ ] **Step 4: Add the CSS module**

Create `frontend/src/views/SettingsView.module.css`:

```css
.card {
  max-width: 640px;
}

.form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.keyRow,
.modelRow {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.modelRow > :first-child {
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

- [ ] **Step 5: Wire the route**

In `frontend/src/router.tsx`: add the import with the other views (after `AgentsView`):

```tsx
import SettingsView from './views/SettingsView';
```

and replace the `settingsRoute` definition (currently a `PlaceholderView`) with:

```tsx
/** Inference engine settings panel (issue #57): adapter, endpoint, key,
 * model — owner-only writes, hot-swapped on save. */
const settingsRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/settings',
  staticData: { title: 'Settings' },
  component: SettingsView,
});
```

- [ ] **Step 6: Run tests to verify pass**

Run: `npm run test -- SettingsView`
Expected: all PASS.

Then the full frontend suite: `npm run test`
Expected: all PASS (`App.test.tsx` never navigates to `/settings`, so it stays green).

- [ ] **Step 7: Typecheck + lint**

Run: `npx tsc --noEmit && npx eslint src/views/SettingsView.tsx src/lib/api/inferenceSettings.ts`
Expected: no errors.

- [ ] **Step 8: Commit**

```bash
git add src/views/SettingsView.tsx src/views/SettingsView.module.css src/router.tsx tests/SettingsView.test.tsx
git commit -m "feat(ui): inference engine settings panel (#57)"
```

---

### Task 9: Full verification

- [ ] **Step 1: Backend suite**

From `backend/`: `uv run pytest tests/ -v`
Expected: all PASS.

- [ ] **Step 2: Frontend suite**

From `frontend/`: `npm run test`
Expected: all PASS.

- [ ] **Step 3: Smoke check (optional, if an OpenAI-compatible engine is local)**

From `backend/`: `uv run python scripts/smoke_inference.py`
Expected: existing smoke script still passes (env-fallback boot unchanged).

- [ ] **Step 4: Commit the spec + plan documents**

```bash
cd .. && git add .agents/specs/2026-11-27-inference-engine-settings-panel-design.md .agents/specs/2026-11-27-inference-engine-settings-panel.md
git commit -m "docs(specs): inference engine settings panel design and plan (#57)"
```

- [ ] **Step 5: Push and update the draft PR**

```bash
git push
gh pr edit 166 --body-file <(echo "Implements #57 — see .agents/specs/2026-11-27-inference-engine-settings-panel.md")
```

(If `gh` auth/permissions fail, report it — the human pushes/edits.)
