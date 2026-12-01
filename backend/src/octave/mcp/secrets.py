"""Per-key secret-map merge (issue #48, spec §2).

env/headers values are secrets: the HTTP surface never echoes them (keys
are metadata, values are secrets). PUT bodies and test bodies therefore
carry ``dict[str, str | None]`` where JSON ``null`` means "keep the stored
value". This pure function applies that wire format to a stored map.

Rules (spec §2, in order):
- provided is None        -> keep the stored map entirely
- key present, non-empty  -> set / overwrite
- key present, null or "" -> keep stored; if not stored -> SecretMergeError
- stored key not provided -> delete
"""

from __future__ import annotations

from collections.abc import Mapping

__all__ = ["SecretMergeError", "merge_secret_map"]


class SecretMergeError(ValueError):
    """A blank value was provided for a key that has no stored value."""


def merge_secret_map(
    stored: Mapping[str, str], provided: Mapping[str, str | None] | None
) -> dict[str, str]:
    if provided is None:
        return dict(stored)
    merged: dict[str, str] = {}
    for key, value in provided.items():
        if value is not None and value != "":
            merged[key] = value
        elif key in stored:
            merged[key] = stored[key]
        else:
            raise SecretMergeError(
                f"key {key!r} has no stored value; a new key must carry one"
            )
    return merged
