"""Session portability primitives (ADR 0006 M0).

Three surfaces, one file: the pure copy-relation logic, the pi-host
daemon's file-op handler (exercised directly — no socket), and the
dial-in DeviceConnection request/response pairing."""

from __future__ import annotations

import asyncio
import base64
import json

import pytest

from octave.pi_bridge import session_files as sf


def sess(uuid_: str, lines: list[str]) -> bytes:
    """A session file: header + N entry lines."""
    head = {"type": "session", "id": uuid_, "cwd": "/x"}
    out = [json.dumps(head)]
    parent = None
    for text in lines:
        entry = {
            "type": "message",
            "id": f"e{len(out):02d}",
            "parentId": parent,
            "text": text,
        }
        out.append(json.dumps(entry))
        parent = entry["id"]
    return ("\n".join(out) + "\n").encode()


# -- classify_copy -----------------------------------------------------------


def test_identical_bytes() -> None:
    data = sess("u1", ["a", "b"])
    assert sf.classify_copy(data, data) == "identical"


def test_identical_ignores_trailing_newline() -> None:
    data = sess("u1", ["a"])
    assert sf.classify_copy(data, data + b"\n") == "identical"


def test_incoming_is_a_strict_extension() -> None:
    local = sess("u1", ["a"])
    incoming = sess("u1", ["a", "b", "c"])
    assert sf.classify_copy(local, incoming) == "incoming_newer"


def test_local_is_ahead() -> None:
    local = sess("u1", ["a", "b"])
    incoming = sess("u1", ["a"])
    assert sf.classify_copy(local, incoming) == "local_newer"


def test_both_appended_is_diverged() -> None:
    """The conflict case: same prefix, different continuations."""
    a = sess("u1", ["shared", "left"])
    b = sess("u1", ["shared", "right"])
    assert sf.classify_copy(a, b) == "diverged"


def test_torn_local_tail_does_not_read_as_diverged() -> None:
    """A crash mid-append leaves a partial last line: it must neither
    prove divergence nor count as an extension of itself."""
    full = sess("u1", ["a", "b"])
    torn = full[: full.rfind(b"\n") - 3]  # cut inside the last line
    assert sf.classify_copy(torn, full) == "incoming_newer"
    # ... and the full copy is legitimately ahead of the torn one
    assert sf.classify_copy(full, torn) == "local_newer"


# -- validate / find / write -------------------------------------------------


def test_validate_requires_matching_header_id() -> None:
    data = sess("u1", ["a"])
    assert sf.validate_session_bytes(data, "u1") is True
    assert sf.validate_session_bytes(data, "u2") is False
    assert sf.validate_session_bytes(b"", "u1") is False
    assert sf.validate_session_bytes(b"not json\n", "u1") is False


def test_find_session_file_matches_suffix_and_rejects_bad_ids(tmp_path) -> None:
    (tmp_path / "2026-01-01T00-00-00-000Z_u1.jsonl").write_bytes(b"x")
    assert sf.find_session_file(tmp_path, "u1") is not None
    # path traversal / charset violations never resolve
    assert sf.find_session_file(tmp_path, "../etc/passwd") is None
    assert sf.find_session_file(tmp_path, "u1/../u2") is None
    assert sf.find_session_file(tmp_path, "") is None


def test_find_picks_newest_timestamp(tmp_path) -> None:
    (tmp_path / "2026-01-01T00-00-00-000Z_u1.jsonl").write_bytes(b"old")
    (tmp_path / "2026-06-01T00-00-00-000Z_u1.jsonl").write_bytes(b"new")
    found = sf.find_session_file(tmp_path, "u1")
    assert found.name.startswith("2026-06-01")


def test_atomic_write_leaves_no_temp(tmp_path) -> None:
    target = tmp_path / "a.jsonl"
    sf.atomic_write(target, b"data")
    assert target.read_bytes() == b"data"
    assert list(tmp_path.glob("*.tmp-*")) == []


def test_head_sha256_is_last_complete_line() -> None:
    data = sess("u1", ["a", "b"])
    last = data.rstrip(b"\n").split(b"\n")[-1]
    import hashlib

    assert sf.head_sha256(data) == hashlib.sha256(last).hexdigest()


# -- pi-host daemon file ops (host.py) ---------------------------------------


def _host(tmp_path):
    from octave.pi_bridge.host import PiHost

    return PiHost(pi_argv=["pi"], token="t", sessions_dir=tmp_path)


@pytest.mark.asyncio
async def test_daemon_export_then_import_roundtrip(tmp_path) -> None:
    host = _host(tmp_path)
    data = sess("u1", ["a", "b"])
    (tmp_path / "2026-01-01T00-00-00-000Z_u1.jsonl").write_bytes(data)

    req = json.dumps({"type": "_host_files", "req": "r1", "op": "export",
                      "pi_session_id": "u1"})
    resp = await host._files_op(req)
    assert resp["ok"] is True and resp["req"] == "r1"
    assert base64.b64decode(resp["data_b64"]) == data
    assert resp["head_sha256"] == sf.head_sha256(data)

    # Import the same bytes back on a clean host: identical → no-op ok.
    other = _host(tmp_path)  # same dir: classify sees identical
    imp = json.dumps({"type": "_host_files", "req": "r2", "op": "import",
                      "pi_session_id": "u1", "data_b64": resp["data_b64"]})
    resp2 = await other._files_op(imp)
    assert resp2["ok"] is True and resp2["applied"] is False
    assert resp2["reason"] == "identical"


@pytest.mark.asyncio
async def test_daemon_import_creates_when_absent(tmp_path) -> None:
    host = _host(tmp_path)
    data = sess("u9", ["a"])
    imp = json.dumps({"type": "_host_files", "req": "r1", "op": "import",
                      "pi_session_id": "u9",
                      "data_b64": base64.b64encode(data).decode()})
    resp = await host._files_op(imp)
    assert resp["ok"] is True and resp["applied"] is True
    assert sf.find_session_file(tmp_path, "u9") is not None


@pytest.mark.asyncio
async def test_daemon_refuses_foreign_header_and_diverged(tmp_path) -> None:
    host = _host(tmp_path)
    # Header uuid ≠ requested id: rejected before any write.
    bad = json.dumps({"type": "_host_files", "req": "r1", "op": "import",
                      "pi_session_id": "other",
                      "data_b64": base64.b64encode(sess("u1", ["a"])).decode()})
    resp = await host._files_op(bad)
    assert resp["ok"] is False and resp["reason"] == "bad_header"
    assert sf.find_session_file(tmp_path, "other") is None

    # Local ahead → refuse, keep the local bytes untouched.
    local = sess("u1", ["a", "b"])
    (tmp_path / "2026-01-01T00-00-00-000Z_u1.jsonl").write_bytes(local)
    older = json.dumps({"type": "_host_files", "req": "r2", "op": "import",
                        "pi_session_id": "u1",
                        "data_b64": base64.b64encode(sess("u1", ["a"])).decode()})
    resp2 = await host._files_op(older)
    assert resp2["ok"] is False and resp2["reason"] == "local_newer"
    assert (tmp_path / "2026-01-01T00-00-00-000Z_u1.jsonl").read_bytes() == local


@pytest.mark.asyncio
async def test_daemon_without_sessions_dir_reports_explicitly(tmp_path) -> None:
    from octave.pi_bridge.host import PiHost

    host = PiHost(pi_argv=["pi"], token="t")
    resp = await host._files_op(
        json.dumps({"type": "_host_files", "req": "r1", "op": "export",
                    "pi_session_id": "u1"})
    )
    assert resp["ok"] is False
    assert resp["reason"] == "sessions_dir_not_configured"


@pytest.mark.asyncio
async def test_files_only_gate_reads_role_param() -> None:
    from octave.pi_bridge.host import PiHost

    class _Req:
        path = "/?role=files&token=x"

    assert PiHost._wants_files_only(_Req()) is True

    class _Plain:
        path = "/?token=x"

    assert PiHost._wants_files_only(_Plain()) is False


# -- dial-in DeviceConnection pairing ----------------------------------------


class _FakeWs:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(text)


@pytest.mark.asyncio
async def test_device_request_files_resolves_on_matching_resp() -> None:
    from octave.pi_bridge.device_registry import DeviceConnection

    ws = _FakeWs()
    conn = DeviceConnection("r1", "thinkpad", ws)
    task = asyncio.create_task(
        conn.request_files({"op": "export", "pi_session_id": "u1"})
    )
    await asyncio.sleep(0)  # let the request go out
    sent = json.loads(ws.sent[0])
    assert sent["type"] == "_host_files" and sent["op"] == "export"
    conn.dispatch(json.dumps(
        {"type": "_host_files_resp", "req": sent["req"], "ok": True, "byte_len": 7}
    ))
    result = await task
    assert result["ok"] is True and result["byte_len"] == 7


@pytest.mark.asyncio
async def test_device_disconnect_fails_pending_file_requests() -> None:
    from octave.pi_bridge.device_registry import DeviceConnection, DeviceOffline

    conn = DeviceConnection("r1", "thinkpad", _FakeWs())
    task = asyncio.create_task(
        conn.request_files({"op": "export", "pi_session_id": "u1"})
    )
    await asyncio.sleep(0)
    conn.handle_disconnect()
    with pytest.raises(DeviceOffline):
        await task
