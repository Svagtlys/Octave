"""Derived tool availability policy (issue #182, ADR 0003).

Pure classifier unit tests: tags in, tier plan out. No fakes needed.
"""

from octave.context.tool_availability import compute_tool_availability


def test_tagged_tool_injected_for_agent_with_matching_tag() -> None:
    plan = compute_tool_availability(
        agent_tags=frozenset({"files"}),
        default_searchable=False,
        tool_tags={("fs", "read"): frozenset({"files"})},
    )
    assert plan.injected == frozenset({("fs", "read")})
    assert plan.searchable == frozenset()


def test_tagged_tool_searchable_for_agent_without_the_tag() -> None:
    plan = compute_tool_availability(
        agent_tags=frozenset(),
        default_searchable=False,
        tool_tags={("fs", "read"): frozenset({"files"})},
    )
    assert plan.injected == frozenset()
    assert plan.searchable == frozenset({("fs", "read")})


def test_any_tag_match_injects() -> None:
    plan = compute_tool_availability(
        agent_tags=frozenset({"db", "files"}),
        default_searchable=False,
        tool_tags={("pg", "query"): frozenset({"db"})},
    )
    assert plan.injected == frozenset({("pg", "query")})


def test_untagged_tools_injected_by_default() -> None:
    plan = compute_tool_availability(
        agent_tags=frozenset(),
        default_searchable=False,
        tool_tags={("fs", "read"): frozenset()},
    )
    assert plan.injected == frozenset({("fs", "read")})


def test_flag_flips_untagged_default_only() -> None:
    plan = compute_tool_availability(
        agent_tags=frozenset(),
        default_searchable=True,
        tool_tags={
            ("fs", "read"): frozenset(),
            ("pg", "query"): frozenset({"files"}),  # tagged: targeting unchanged
        },
    )
    assert plan.injected == frozenset()
    assert plan.searchable == frozenset({("fs", "read"), ("pg", "query")})


def test_flag_on_tagged_match_still_injects() -> None:
    plan = compute_tool_availability(
        agent_tags=frozenset({"files"}),
        default_searchable=True,
        tool_tags={("fs", "read"): frozenset({"files"})},
    )
    assert plan.injected == frozenset({("fs", "read")})


def test_empty_fleet_yields_empty_plan() -> None:
    plan = compute_tool_availability(
        agent_tags=frozenset({"x"}), default_searchable=True, tool_tags={}
    )
    assert plan.injected == frozenset()
    assert plan.searchable == frozenset()
