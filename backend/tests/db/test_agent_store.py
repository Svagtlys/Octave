"""AgentDefinitionStore (issue #184): the only assignments writer.

Uses the shared ``engine``/``session_factory`` fixtures (tests/conftest.py).
VaultStore convention under test: never commits.
"""

import pytest

from octave.db.agent_store import AgentDefinitionStore
from octave.db.errors import AgentAssignmentsInvalidError, AgentNotFoundError
from octave.db.models import Agent


async def _seed_agent(
    session_factory, assignments: dict, agent_id: str = "a_1"
) -> None:
    async with session_factory() as session:
        session.add(
            Agent(id=agent_id, name="Octave", assignments=assignments, status="active")
        )
        await session.commit()


async def _fetch(session_factory, agent_id: str = "a_1") -> dict:
    async with session_factory() as session:
        return (await AgentDefinitionStore(session).get(agent_id)).assignments


async def test_get_returns_row(session_factory) -> None:
    await _seed_agent(session_factory, {"tags": ["coding"]})
    async with session_factory() as session:
        row = await AgentDefinitionStore(session).get("a_1")
    assert row is not None and row.name == "Octave"


async def test_get_missing_returns_none(session_factory) -> None:
    async with session_factory() as session:
        assert await AgentDefinitionStore(session).get("nope") is None


async def test_update_merges_preserving_siblings(session_factory) -> None:
    await _seed_agent(session_factory, {"tags": ["coding"], "token_budget": 100})
    async with session_factory() as session:
        await AgentDefinitionStore(session).update_assignments(
            "a_1", {"tools_default_searchable": True}
        )
        await session.commit()
    stored = await _fetch(session_factory)
    assert stored == {
        "tags": ["coding"],
        "token_budget": 100,
        "tools_default_searchable": True,
    }


async def test_update_explicit_null_clears(session_factory) -> None:
    await _seed_agent(session_factory, {"prompt": "hi"})
    async with session_factory() as session:
        await AgentDefinitionStore(session).update_assignments("a_1", {"prompt": None})
        await session.commit()
    assert await _fetch(session_factory) == {"prompt": None}


async def test_update_missing_agent_raises(session_factory) -> None:
    async with session_factory() as session:
        with pytest.raises(AgentNotFoundError):
            await AgentDefinitionStore(session).update_assignments("nope", {"tags": []})


async def test_corrupt_row_self_heals_from_defaults(session_factory) -> None:
    # "skills" holds a string, not a list — corrupt stored shape. A valid
    # patch starts from defaults (spec D9) instead of failing forever.
    await _seed_agent(session_factory, {"skills": "not-a-list"})
    async with session_factory() as session:
        await AgentDefinitionStore(session).update_assignments("a_1", {"tags": ["x"]})
        await session.commit()
    assert await _fetch(session_factory) == {"tags": ["x"]}


async def test_invalid_merged_shape_raises(session_factory) -> None:
    await _seed_agent(session_factory, {})
    async with session_factory() as session:
        with pytest.raises(AgentAssignmentsInvalidError):
            await AgentDefinitionStore(session).update_assignments(
                "a_1", {"token_budget": "not-an-int"}
            )


async def test_never_commits(session_factory) -> None:
    await _seed_agent(session_factory, {})
    async with session_factory() as session:
        await AgentDefinitionStore(session).update_assignments("a_1", {"tags": ["x"]})
        await session.rollback()
    assert await _fetch(session_factory) == {}
