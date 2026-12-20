"""Handoff orchestration + mirror store + runner file client (ADR 0006 M1)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import pytest_asyncio

from octave.db.models import Participant, SessionParticipant, User
from octave.db.models.sessions import Session
from octave.db.runner_store import RunnerStore
from octave.pi_bridge import session_files as sf
from octave.pi_bridge.handoff import HandoffError, HandoffService, MirrorStore
from octave.pi_bridge.runner_files import RunnerFileError, RunnerFiles

from .test_session_portability import sess


def _runner(name="thinkpad", kind="dial", enabled=True):
    return SimpleNamespace(
        id=f"r_{name}",
        name=name,
        kind=kind,
        endpoint=f"ws://{name}:8733/",
        bearer_token="tok",
        enabled=enabled,
    )


class FakeFiles:
    """Scripted RunnerFiles: exports/imports recorded, responses canned."""

    def __init__(self, export_data=b"x", export_error=None, import_plan=None):
        self.export_data = export_data
        self.export_error = export_error
        self.import_plan = import_plan or [{"ok": True}]
        self.exports: list[tuple] = []
        self.imports: list[tuple] = []

    async def export(self, runner, pid, *, home=""):
        self.exports.append((runner.name, pid, home))
        if self.export_error:
            raise self.export_error
        return self.export_data

    async def import_(self, runner, pid, data, *, home=""):
        self.imports.append((runner.name, pid, data, home))
        if len(self.import_plan) > 1:
            return self.import_plan.pop(0)
        return self.import_plan[0]


@pytest_asyncio.fixture
async def seeded(session_factory):
    """User u1 (+participant) and a session s1 homed on runner 'laptop'."""
    async with session_factory() as db:
        db.add(
            User(
                id="u1", username="alice", display_name="Alice",
                role="member", password_hash="x",
            )
        )
        db.add(Participant(id="p1", user_id="u1", label="Alice"))
        db.add(
            Session(
                id="s1",
                created_by_user_id="u1",
                status="active",
                title="Trip planning",
                runtime_host="laptop",
                pi_session_id="pi-1",
            )
        )
        db.add(SessionParticipant(session_id="s1", participant_id="p1"))
        rs = RunnerStore(db)
        await rs.create(name="laptop", endpoint="ws://laptop:8733/", bearer_token="t1")
        deck = await rs.create(name="deck", endpoint="", bearer_token="t2")
        deck.kind = "device"
        await db.commit()
    return session_factory


def _service(session_factory, files, tmp_path, mirror=None):
    return HandoffService(
        session_factory=session_factory,
        files=files,
        local_sessions_dir=lambda owner: tmp_path / "homes" / owner / "sessions",
        mirror=mirror,
    )


# -- the clean move ------------------------------------------------------------


@pytest.mark.asyncio
async def test_move_between_runners_rebinds(seeded, tmp_path) -> None:
    data = sess("pi-1", ["a", "b"])
    files = FakeFiles(export_data=data)
    svc = _service(seeded, files, tmp_path)
    result = await svc.run("s1", to_host="deck")
    assert result.note == "moved" and result.forked_session_id is None
    assert files.exports == [("laptop", "pi-1", "")]
    assert files.imports[0][0] == "deck" and files.imports[0][2] == data
    async with seeded() as db:
        row = await db.get(Session, "s1")
        assert row.runtime_host == "deck"


@pytest.mark.asyncio
async def test_device_kind_carries_home(seeded, tmp_path) -> None:
    files = FakeFiles(export_data=sess("pi-1", ["a"]))
    svc = _service(seeded, files, tmp_path)
    await svc.run("s1", to_host="deck")
    assert files.imports[0][3] == "u1"  # home arg for the JS host


@pytest.mark.asyncio
async def test_to_local_writes_directly(seeded, tmp_path) -> None:
    data = sess("pi-1", ["a"])
    files = FakeFiles(export_data=data)
    svc = _service(seeded, files, tmp_path)
    result = await svc.run("s1", to_host="local")
    assert result.moved_to == "local" and result.note == "moved"
    written = sf.find_session_file(tmp_path / "homes" / "u1" / "sessions", "pi-1")
    assert written is not None and written.read_bytes() == data
    assert files.imports == []  # local target: no runner call


@pytest.mark.asyncio
async def test_from_local_reads_the_file(seeded, tmp_path) -> None:
    async with seeded() as db:
        row = await db.get(Session, "s1")
        row.runtime_host = "local"
        await db.commit()
    local = tmp_path / "homes" / "u1" / "sessions"
    local.mkdir(parents=True)
    data = sess("pi-1", ["a", "b"])
    (local / "2026-01-01T00-00-00-000Z_pi-1.jsonl").write_bytes(data)
    files = FakeFiles()
    svc = _service(seeded, files, tmp_path)
    result = await svc.run("s1", to_host="deck")
    assert result.note == "moved"
    assert files.exports == []
    assert files.imports[0][2] == data


# -- failure and divergence paths ----------------------------------------------


@pytest.mark.asyncio
async def test_offline_home_falls_back_to_mirror(seeded, tmp_path) -> None:
    mirror = MirrorStore(tmp_path / "mirrors")
    data = sess("pi-1", ["a", "b", "c"])
    mirror.save("s1", data)
    files = FakeFiles(export_error=RunnerFileError("offline"))
    svc = _service(seeded, files, tmp_path, mirror=mirror)
    result = await svc.run("s1", to_host="deck")
    assert result.note == "moved"
    assert files.imports[0][2] == data


@pytest.mark.asyncio
async def test_no_bytes_anywhere_refuses(seeded, tmp_path) -> None:
    files = FakeFiles(export_error=RunnerFileError("offline"))
    svc = _service(seeded, files, tmp_path, mirror=MirrorStore(tmp_path / "mir"))
    with pytest.raises(HandoffError) as exc:
        await svc.run("s1", to_host="deck")
    assert exc.value.reason == "no_source"
    async with seeded() as db:
        assert (await db.get(Session, "s1")).runtime_host == "laptop"  # untouched


@pytest.mark.asyncio
async def test_target_ahead_still_rebinds(seeded, tmp_path) -> None:
    """local_newer on the target = the home PC came back with a newer
    copy than the mirror; binding to where the newest transcript lives
    IS the handoff."""
    files = FakeFiles(
        export_data=sess("pi-1", ["a"]),
        import_plan=[{"ok": False, "reason": "local_newer"}],
    )
    svc = _service(seeded, files, tmp_path)
    result = await svc.run("s1", to_host="deck")
    assert result.note == "moved"


@pytest.mark.asyncio
async def test_diverged_forks_a_continued_page(seeded, tmp_path) -> None:
    files = FakeFiles(
        export_data=sess("pi-1", ["a", "mine"]),
        import_plan=[
            {"ok": False, "reason": "diverged"},
            {"ok": True, "applied": True},  # the fork copy lands
        ],
    )
    svc = _service(seeded, files, tmp_path)
    result = await svc.run("s1", to_host="deck")
    assert result.forked_session_id
    assert "fork" not in result.note  # user-facing language
    assert "continued" in result.note
    async with seeded() as db:
        original = await db.get(Session, "s1")
        assert original.runtime_host == "laptop"  # original untouched
        child = await db.get(Session, result.forked_session_id)
        assert child.parent_session_id == "s1"
        assert child.title == "Trip planning (continued)"
        assert child.runtime_host == "deck"
        assert child.notebook_id == original.notebook_id
        # The imported fork bytes carry the NEW header id
        fork_pid = child.pi_session_id
        assert fork_pid and fork_pid != "pi-1"
        assert files.imports[1][1] == fork_pid
        assert sf.validate_session_bytes(files.imports[1][2], fork_pid)


@pytest.mark.asyncio
async def test_unknown_runner_400(seeded, tmp_path) -> None:
    svc = _service(seeded, FakeFiles(), tmp_path)
    with pytest.raises(HandoffError) as exc:
        await svc.run("s1", to_host="ghost")
    assert exc.value.status == 400


@pytest.mark.asyncio
async def test_already_there_noops(seeded, tmp_path) -> None:
    files = FakeFiles()
    svc = _service(seeded, files, tmp_path)
    result = await svc.run("s1", to_host="laptop")
    assert result.note == "already there"
    assert files.exports == [] and files.imports == []


# -- MirrorStore ----------------------------------------------------------------


def test_mirror_store_roundtrip_and_id_guard(tmp_path) -> None:
    m = MirrorStore(tmp_path / "m")
    m.save("abc123", b"data")
    assert m.load("abc123") == b"data"
    assert m.load("other") is None
    with pytest.raises(ValueError):
        m.save("../evil", b"x")


# -- runner_files dial path -------------------------------------------------------


class _FakeDialWs:
    def __init__(self, frames: list[dict]) -> None:
        self._frames = frames
        self.sent: list[str] = []
        self.closed = False

    async def send(self, text: str) -> None:
        self.sent.append(text)

    def __aiter__(self):
        async def _gen():
            for f in self._frames:
                yield json.dumps(f)

        return _gen()

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_dial_call_skips_foreign_reqs_and_closes() -> None:
    class _Capture(_FakeDialWs):
        async def send(self, text: str) -> None:
            self.sent.append(text)
            self.req = json.loads(text)["req"]

        def __aiter__(self):
            outer = self

            async def _gen():  # frames built AFTER send: real req known
                yield json.dumps({"type": "unrelated"})
                yield json.dumps(
                    {"type": "_host_files_resp", "req": "other-req", "ok": False}
                )
                yield json.dumps(
                    {
                        "type": "_host_files_resp",
                        "req": outer.req,
                        "ok": True,
                        "byte_len": 3,
                    }
                )

            return _gen()

    ws = _Capture([])
    rf = RunnerFiles(ws_connect=lambda url, **kw: _make_conn(ws, url, kw))
    resp = await rf.call(_runner(), "export", {"pi_session_id": "p"})
    assert resp["ok"] is True
    assert ws.closed
    assert "role=files" in _rf_urls[-1]


_rf_urls: list[str] = []  # noqa: E305


async def _make_conn(ws, url, kw):
    _rf_urls.append(url)
    assert kw["additional_headers"]["Authorization"] == "Bearer tok"
    return ws


@pytest.mark.asyncio
async def test_dial_export_decodes_and_not_found_none() -> None:
    rf = RunnerFiles(
        ws_connect=lambda url, **kw: _aresp({"ok": True, "data_b64": "YWJj"})
    )
    assert await rf.export(_runner(), "p") == b"abc"
    rf2 = RunnerFiles(
        ws_connect=lambda url, **kw: _aresp({"ok": False, "reason": "not_found"})
    )
    assert await rf2.export(_runner(), "p") is None
    rf3 = RunnerFiles(
        ws_connect=lambda url, **kw: _aresp({"ok": False, "reason": "diverged"})
    )
    with pytest.raises(RunnerFileError):
        await rf3.export(_runner(), "p")


def _resp_ws(resp: dict):
    class _W:
        def __init__(self) -> None:
            self.closed = False

        async def send(self, text: str) -> None:
            self.req = json.loads(text)["req"]

        def __aiter__(self):
            outer = self

            async def _gen():
                yield json.dumps({"type": "_host_files_resp", "req": outer.req, **resp})

            return _gen()

        async def close(self) -> None:
            self.closed = True

    return _W()


async def _aresp(resp: dict):
    return _resp_ws(resp)


@pytest.mark.asyncio
async def test_device_offline_raises_reason() -> None:
    class _Reg:
        def get(self, rid):
            return None

    rf = RunnerFiles(device_registry=_Reg())
    with pytest.raises(RunnerFileError) as exc:
        await rf.call(_runner(kind="device"), "export", {})
    assert exc.value.reason == "offline"


def test_files_url_merges_existing_query() -> None:
    from octave.pi_bridge.runner_files import _files_url

    assert _files_url("ws://h:1/") == "ws://h:1/?role=files"
    assert "role=files" in _files_url("ws://h:1/?x=2") and "x=2" in _files_url("ws://h:1/?x=2")
