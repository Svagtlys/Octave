"""Collaboration profile prompt builder — the calibration contract."""

from octave.pi_bridge.collab import AREAS, LEVELS, build_collab_prompt


def test_none_and_garbage_yield_no_prompt() -> None:
    assert build_collab_prompt(None) is None
    assert build_collab_prompt("nonsense") is None
    assert build_collab_prompt({}) is None
    assert build_collab_prompt({"areas": {}}) is None
    # unknown levels are skipped, not rendered, not raised
    assert build_collab_prompt({"areas": {"code": "yolo-mode"}}) is None
    assert build_collab_prompt({"areas": "not-a-dict"}) is None


def test_single_area_renders_with_baseline() -> None:
    out = build_collab_prompt({"areas": {"code": "just-do-it"}})
    assert out is not None
    assert "## Collaboration profile" in out
    assert "Code & technical" in out
    assert "wants ZERO involvement" in out
    # the universal floor rides along
    assert "Never ask questions that aren't the user's to answer" in out
    assert "Shall I" in out  # the banned-question example
    assert "Legitimate asks" in out


def test_all_levels_and_areas_render() -> None:
    levels = sorted(LEVELS)
    areas = {area: levels[i % len(levels)] for i, area in enumerate(sorted(AREAS))}
    out = build_collab_prompt({"areas": areas})
    assert out is not None
    for level in LEVELS.values():
        assert level.split()[0] in out
    for label in AREAS.values():
        assert label in out


def test_notes_included_and_trimmed() -> None:
    out = build_collab_prompt(
        {"areas": {"art": "teach-me"}, "notes": "  I hate popups.  "}
    )
    assert out is not None
    assert "The user's own words: I hate popups." in out
    # whitespace-only notes add nothing
    plain = build_collab_prompt({"areas": {"art": "teach-me"}, "notes": "   "})
    assert plain is not None
    assert "own words" not in plain
    # notes alone (no areas) never render a profile — areas own the gate
    assert build_collab_prompt({"areas": {}, "notes": "hi"}) is None


def test_unknown_area_key_with_valid_level_uses_raw_label() -> None:
    out = build_collab_prompt({"areas": {"cooking": "expert"}})
    assert out is not None
    assert "cooking" in out
