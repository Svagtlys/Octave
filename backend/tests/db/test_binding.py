"""Shared model-binding resolution (issue #36 extraction). Pure: no I/O.

The seam is async since issue #14 — the production lookup reads the DB, and
the async stack cannot await a sync callable's DB work.
"""

import pytest

from octave.db.binding import BindingNotResolved, ResolvedBinding, resolve_binding
from octave.db.types import ExplicitModelBinding, TagModelBinding


def _async_lookup(value: str | None):
    async def lookup(tag: str) -> str | None:
        return value

    return lookup


async def test_resolve_explicit_binding() -> None:
    resolved = await resolve_binding(
        ExplicitModelBinding(kind="explicit", adapter="openai", model="llama3")
    )
    assert resolved == ResolvedBinding(adapter="openai", model="llama3")


async def test_resolve_tag_binding_with_lookup() -> None:
    resolved = await resolve_binding(
        TagModelBinding(kind="tag", tag="quick"), tag_lookup=_async_lookup("llama3")
    )
    assert resolved == ResolvedBinding(adapter=None, model="llama3")


async def test_tag_binding_requires_lookup() -> None:
    with pytest.raises(BindingNotResolved):
        await resolve_binding(TagModelBinding(kind="tag", tag="quick"))


async def test_tag_miss_fails_loud() -> None:
    with pytest.raises(BindingNotResolved):
        await resolve_binding(
            TagModelBinding(kind="tag", tag="nope"), tag_lookup=_async_lookup(None)
        )
