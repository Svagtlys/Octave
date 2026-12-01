"""merge_secret_map — per-key keep semantics for env/headers (issue #48).

Wire format: JSON null means "keep the stored value". Blank strings count as
blank too (an empty env value is meaningless). A blank value for a key that
is NOT stored is a client bug -> SecretMergeError (route maps to 422).
"""

import pytest

from octave.mcp.secrets import SecretMergeError, merge_secret_map


def test_omitted_map_keeps_stored_entirely() -> None:
    assert merge_secret_map({"A": "1"}, None) == {"A": "1"}


def test_empty_stored_and_empty_provided() -> None:
    assert merge_secret_map({}, {}) == {}


def test_non_empty_value_sets_or_overwrites() -> None:
    # B is absent from provided -> deleted (spec §2: the map is complete).
    merged = merge_secret_map({"A": "1", "B": "2"}, {"A": "9", "C": "3"})
    assert merged == {"A": "9", "C": "3"}


def test_null_value_keeps_stored() -> None:
    assert merge_secret_map({"A": "1"}, {"A": None}) == {"A": "1"}


def test_empty_string_value_keeps_stored() -> None:
    assert merge_secret_map({"A": "1"}, {"A": ""}) == {"A": "1"}


def test_stored_key_absent_from_provided_is_deleted() -> None:
    assert merge_secret_map({"A": "1", "B": "2"}, {"A": "1"}) == {"A": "1"}


def test_null_for_unknown_key_raises() -> None:
    with pytest.raises(SecretMergeError, match="B"):
        merge_secret_map({"A": "1"}, {"B": None})


def test_empty_string_for_unknown_key_raises() -> None:
    with pytest.raises(SecretMergeError):
        merge_secret_map({}, {"B": ""})


def test_returns_new_dict_never_aliases_inputs() -> None:
    stored = {"A": "1"}
    merged = merge_secret_map(stored, None)
    merged["A"] = "mutated"
    assert stored["A"] == "1"
