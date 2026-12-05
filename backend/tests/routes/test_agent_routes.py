"""Agent assignments routes (issue #184).

Harness pattern from tests/routes/test_inference_settings_routes.py:
create_sqlite_engine + create_all, DummyHasher auth, bootstrap owner.
"""

from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Agent, Base, User
from octave.middleware import add_error_handlers
from octave.routes.agents import router as agents_router
from octave.routes.auth import router as auth_router


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'agents.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(agents_router, prefix="/api")
    yield app, factory
    await engine.dispose()


async def _seed_agent(factory, assignments: dict, agent_id: str = "a_1") -> None:
    async with factory() as session:
        session.add(
            Agent(id=agent_id, name="Octave", assignments=assignments, status="active")
        )
        await session.commit()


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _bootstrap_owner(client: AsyncClient) -> None:
    response = await client.post(
        "/api/auth/bootstrap",
        json={"username": "alice", "password": "pw", "display_name": "Alice"},
    )
    assert response.status_code == 201


async def _make_member(factory, username: str = "bob") -> None:
    async with factory() as session:
        session.add(
            User(
                id=f"u_{username}",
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


# -- GET /agents/{id} ----------------------------------------------------------


async def test_get_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        assert (await client.get("/api/agents/a_1")).status_code == 401


async def test_get_returns_validated_assignments(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {"tags": ["coding"]})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "a_1" and body["name"] == "Octave"
    assert body["assignments"]["tags"] == ["coding"]
    # Defaults filled for absent keys (spec §2)
    assert body["assignments"]["tools_default_searchable"] is False
    assert body["assignments"]["token_budget"] is None


async def test_get_corrupt_row_returns_defaults(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {"tags": "corrupt"})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/agents/a_1")
    assert response.status_code == 200
    assert response.json()["assignments"]["tags"] == []


async def test_get_unknown_agent_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        assert (await client.get("/api/agents/nope")).status_code == 404


# -- PATCH /agents/{id} --------------------------------------------------------


async def test_patch_member_forbidden(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.patch("/api/agents/a_1", json={"tags": ["x"]})
    assert response.status_code == 403


async def test_patch_merges_and_returns(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {"tags": ["coding"], "token_budget": 100})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch(
            "/api/agents/a_1", json={"tools_default_searchable": True}
        )
    assert response.status_code == 200
    assert response.json()["assignments"] == {
        "prompt": None,
        "skills": [],
        "preference_tags": [],
        "tags": ["coding"],
        "preference_names": [],
        "token_budget": 100,
        "tools_default_searchable": True,
    }
    # Sibling keys survived on the stored row
    async with factory() as session:
        row = await session.get(Agent, "a_1")
    assert row.assignments["tags"] == ["coding"]


async def test_patch_partial_keys_only_explicit_null_clears(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {"prompt": "hi", "token_budget": 5})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch("/api/agents/a_1", json={"prompt": None})
    assert response.status_code == 200
    assert response.json()["assignments"]["prompt"] is None
    assert response.json()["assignments"]["token_budget"] == 5


async def test_patch_invalid_tag_422(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch("/api/agents/a_1", json={"tags": ["Bad Tag"]})
    assert response.status_code == 422


async def test_patch_nonpositive_budget_422(app_and_factory) -> None:
    app, factory = app_and_factory
    await _seed_agent(factory, {})
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch("/api/agents/a_1", json={"token_budget": 0})
    assert response.status_code == 422


async def test_patch_unknown_agent_404(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.patch("/api/agents/nope", json={"tags": []})
    assert response.status_code == 404
