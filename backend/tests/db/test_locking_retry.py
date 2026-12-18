"""commit_writes: locked-retry semantics."""

import pytest
from sqlalchemy.exc import OperationalError

from octave.db.locking import commit_writes


class FakeSession:
    def __init__(self, fail_times: int, error: Exception | None = None):
        self.fail_times = fail_times
        self.commits = 0
        self.rollbacks = 0
        self.error = error or OperationalError(
            "INSERT INTO t", {}, Exception("database is locked")
        )

    async def commit(self):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise self.error
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


async def test_succeeds_first_try():
    s = FakeSession(0)
    calls = []

    async def writes():
        calls.append(1)
        return "row"

    assert await commit_writes(s, writes) == "row"
    assert s.commits == 1 and s.rollbacks == 0


async def test_retries_locked_then_succeeds():
    s = FakeSession(2)
    calls = []

    async def writes():
        calls.append(1)
        return "row"

    assert await commit_writes(s, writes, delay=0.001) == "row"
    assert len(calls) == 3 and s.rollbacks == 2 and s.commits == 1


async def test_reraises_after_attempts():
    s = FakeSession(99)

    async def writes():
        return None

    with pytest.raises(OperationalError):
        await commit_writes(s, writes, attempts=2, delay=0.001)
    assert s.rollbacks == 2


async def test_non_locked_operational_error_raises_immediately():
    s = FakeSession(1, error=OperationalError("x", {}, Exception("no such table: t")))
    calls = []

    async def writes():
        calls.append(1)

    with pytest.raises(OperationalError, match="no such table"):
        await commit_writes(s, writes)
    assert len(calls) == 1 and s.rollbacks == 0
