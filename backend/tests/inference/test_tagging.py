"""ModelTagStore: tag-def registry + per-model assignments (real SQLite).

Uses the shared session_factory fixture (tests/conftest.py): temp-file
SQLite through create_sqlite_engine, constraints live. The store never
commits; tests commit explicitly.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.inference.errors import (
    AdapterError,
    ModelTagConfigMissing,
    ModelTagInUse,
    ModelTagInvalidName,
    ModelTagNameTaken,
    ModelTagUndefined,
)


# -- errors ----------------------------------------------------------------


@pytest.mark.parametrize(
    "exc_cls",
    [
        ModelTagInvalidName,
        ModelTagNameTaken,
        ModelTagUndefined,
        ModelTagInUse,
        ModelTagConfigMissing,
    ],
)
def test_tag_errors_subclass_adapter_error(exc_cls: type) -> None:
    assert issubclass(exc_cls, AdapterError)


def test_tag_in_use_carries_model_ids() -> None:
    exc = ModelTagInUse("in use", model_ids=("m_a", "m_b"))
    assert exc.model_ids == ("m_a", "m_b")


def test_tag_undefined_carries_tags() -> None:
    exc = ModelTagUndefined("undefined", tags=("ghost",))
    assert exc.tags == ("ghost",)
