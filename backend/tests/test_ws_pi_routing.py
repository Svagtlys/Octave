"""WS command routing with the pi runtime attached (P1-7).

Reuses the auth harness from test_websocket (same users/sessions/cookie
flow) and injects a FakeRuntime on app.state — asserting only the routing
decisions, membership gates, and error hygiene. PiRuntime's own behavior
is covered in test_pi_runtime.py; end-to-end with a live pi is the P1-8
parity test's job.
"""

import json

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.test_websocket import _cookie, _make_app


class FakeRuntime:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.raise_on: str | None = None

    async def _record(self, kind, *args) -> None:
        if self.raise_on == kind:
            raise RuntimeError(f"{kind} exploded")
        self.calls.append((kind, *args))

    async def prompt(self, session_id, text, images=None):
        if images:
            await self._record("prompt", session_id, text, images)
        else:
            await self._record("prompt", session_id, text)

    async def record_user_message(self, session_id, user_id, text, attachments=None) -> None:
        pass  # durable write — covered in test_pi_runtime

    async def steer(self, session_id, text):
        await self._record("steer", session_id, text)

    async def follow_up(self, session_id, text):
        await self._record("follow_up", session_id, text)

    async def abort(self, session_id):
        await self._record("abort", session_id)

    async def set_model(self, session_id, provider, model_id):
        await self._record("set_model", session_id, provider, model_id)

    async def respond_ui(self, session_id, request_id, answer):
        await self._record("ui_response", session_id, request_id, answer)


@pytest.fixture
def pi_client(tmp_path):
    app = _make_app(tmp_path)
    runtime = FakeRuntime()
    app.state.pi_runtime = runtime
    with TestClient(app) as client:
        client.runtime = runtime  # type: ignore[attr-defined]
        yield client


def test_user_message_routes_to_runtime_not_legacy(
    pi_client: TestClient,
) -> None:
    token = pi_client.app.state.tokens["alice"]
    with pi_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
        assert ws.receive_json()["type"] == "joined"
        ws.send_text(
            json.dumps(
                {"type": "user_message", "session_id": "s_alice", "content": "hi"}
            )
        )
        # Drain: the pong proves every prior frame was dispatched.
        ws.send_text(json.dumps({"type": "ping", "payload": "drain"}))
        assert ws.receive_json()["type"] == "pong"
        # Legacy path would fail ("request pipeline not configured");
        # runtime path produces no frame for the routed prompt.
        assert pi_client.runtime.calls == [("prompt", "s_alice", "hi")]  # type: ignore[attr-defined]


def test_user_message_with_images_forwards_to_runtime(
    pi_client: TestClient,
) -> None:
    token = pi_client.app.state.tokens["alice"]
    img = {"type": "image", "mimeType": "image/png", "data": "aGVsbG8="}
    with pi_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
        assert ws.receive_json()["type"] == "joined"
        ws.send_text(
            json.dumps(
                {
                    "type": "user_message",
                    "session_id": "s_alice",
                    "content": "what's this",
                    "images": [img],
                }
            )
        )
        ws.send_text(json.dumps({"type": "ping", "payload": "drain"}))
        assert ws.receive_json()["type"] == "pong"
        assert pi_client.runtime.calls == [  # type: ignore[attr-defined]
            ("prompt", "s_alice", "what's this", [img])
        ]


def test_user_message_bad_image_is_error_frame_not_prompt(
    pi_client: TestClient,
) -> None:
    token = pi_client.app.state.tokens["alice"]
    with pi_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "join", "session_id": "s_alice"}))
        assert ws.receive_json()["type"] == "joined"
        ws.send_text(
            json.dumps(
                {
                    "type": "user_message",
                    "session_id": "s_alice",
                    "content": "x",
                    "images": [{"mimeType": "image/bmp", "data": "AA=="}],
                }
            )
        )
        frame = ws.receive_json()
        assert frame["type"] == "error"
        assert "mimeType" in frame["error"]
        # Nothing reached the runtime.
        assert pi_client.runtime.calls == []  # type: ignore[attr-defined]


def test_pi_runtime_errors_surface_as_error_frames(
    pi_client: TestClient,
) -> None:
    pi_client.runtime.raise_on = "prompt"  # type: ignore[attr-defined]
    token = pi_client.app.state.tokens["alice"]
    with pi_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(
            json.dumps(
                {"type": "user_message", "session_id": "s_alice", "content": "hi"}
            )
        )
        frame = ws.receive_json()
        assert frame["type"] == "error" and "exploded" in frame["error"]


def test_pi_commands_route(pi_client: TestClient) -> None:
    token = pi_client.app.state.tokens["alice"]
    with pi_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "pi_steer", "session_id": "s_alice",
                                 "content": "left"}))
        ws.send_text(json.dumps({"type": "pi_follow_up", "session_id": "s_alice",
                                 "content": "after"}))
        ws.send_text(json.dumps({"type": "pi_abort", "session_id": "s_alice"}))
        ws.send_text(json.dumps({"type": "pi_set_model", "session_id": "s_alice",
                                 "provider": "local-model", "model_id": "m1"}))
        ws.send_text(json.dumps({"type": "pi_ui_response", "session_id": "s_alice",
                                 "request_id": "u1", "confirmed": True}))
        ws.send_text(json.dumps({"type": "ping", "payload": "drain"}))
        assert ws.receive_json()["type"] == "pong"
    calls = pi_client.runtime.calls  # type: ignore[attr-defined]
    assert calls == [
        ("steer", "s_alice", "left"),
        ("follow_up", "s_alice", "after"),
        ("abort", "s_alice"),
        ("set_model", "s_alice", "local-model", "m1"),
        ("ui_response", "s_alice", "u1", {"confirmed": True}),
    ]


def test_pi_commands_require_membership(pi_client: TestClient) -> None:
    token = pi_client.app.state.tokens["bob"]
    with pi_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "pi_abort", "session_id": "s_alice"}))
        # 4403 close for a non-member.
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4403


def test_pi_command_without_runtime_gets_error(tmp_path) -> None:
    app = _make_app(tmp_path)  # no pi_runtime on state
    with TestClient(app) as client:
        token = client.app.state.tokens["alice"]
        with client.websocket_connect("/ws", headers=_cookie(token)) as ws:
            ws.send_text(json.dumps({"type": "pi_abort", "session_id": "s_alice"}))
            frame = ws.receive_json()
            assert frame["type"] == "error"
            assert "pi runtime not enabled" in frame["error"]


def test_runtime_command_errors_do_not_kill_socket(
    pi_client: TestClient,
) -> None:
    pi_client.runtime.raise_on = "abort"  # type: ignore[attr-defined]
    token = pi_client.app.state.tokens["alice"]
    with pi_client.websocket_connect("/ws", headers=_cookie(token)) as ws:
        ws.send_text(json.dumps({"type": "pi_abort", "session_id": "s_alice"}))
        frame = ws.receive_json()
        assert frame["type"] == "error"
        # Socket stays usable: pong still answers.
        ws.send_text(json.dumps({"type": "ping", "payload": "x"}))
        assert ws.receive_json()["type"] == "pong"
