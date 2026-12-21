"""mcp.json projection (Phase 2 P2-1): pure unit + runtime integration."""

import json
import sys
from types import SimpleNamespace

import pytest

from octave.mcp.config import HttpConfig, StdioConfig
from octave.mcp.config_store import McpServerEntry
from octave.pi_bridge.config import PiRuntimeSettings
from octave.pi_bridge.mcp_render import MCP_JSON_NAME, mcp_json_for, safe_server_name
from octave.pi_bridge.pihome import PihomeRenderer
from octave.pi_bridge.runtime import PiRuntime


def entry(name="alpha", sid="s1", enabled=True, config=None, **kw):
    return McpServerEntry(
        id=sid,
        name=name,
        enabled=enabled,
        config=config or StdioConfig(command="run-a", args=["--x"], env={"K": "v"}),
        **kw,
    )


class TestPureProjection:
    def test_stdio_entry(self):
        out = mcp_json_for([entry()])
        assert out["$schema"].endswith("mcp.schema.json")
        assert out["mcpServers"]["alpha"] == {
            "enabled": True,
            "command": "run-a",
            "args": ["--x"],
            "env": {"K": "v"},
        }

    def test_http_entry_and_disabled_flag(self):
        out = mcp_json_for(
            [
                entry(
                    name="docs",
                    sid="s2",
                    enabled=False,
                    config=HttpConfig(url="https://x/mcp", headers={"A": "b"}),
                )
            ]
        )
        assert out["mcpServers"]["docs"] == {
            "enabled": False,
            "url": "https://x/mcp",
            "headers": {"A": "b"},
        }

    def test_empty_env_headers_omitted(self):
        out = mcp_json_for(
            [
                entry(sid="s1", config=StdioConfig(command="c")),
                entry(sid="s2", name="h", config=HttpConfig(url="http://h")),
            ]
        )
        assert "env" not in out["mcpServers"]["alpha"]
        assert "headers" not in out["mcpServers"]["h"]

    def test_name_sanitized(self):
        assert safe_server_name("My Files!") == "My_Files_"

    def test_collision_dash_underscore_first_wins(self):
        # 'a-b' vs 'a_b' are the same server to pi (sorted first wins).
        out = mcp_json_for([entry(name="a_b", sid="2"), entry(name="a-b", sid="1")])
        assert set(out["mcpServers"]) == {"a-b"}

    def test_illegal_chars_never_reach_pi(self):
        # Non-ASCII collapses to underscores (pi-legal, if ugly); two such
        # names then collide under pi identity rules -> first wins only.
        out = mcp_json_for([entry(name="日本", sid="s9"), entry(name="_de", sid="s10")])
        assert set(out["mcpServers"]) <= {"__", "_de"}
        assert all(
            set(k)
            <= set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
            for k in out["mcpServers"]
        )

    def test_deterministic_sorted_output(self):
        a = mcp_json_for([entry(name="z", sid="1"), entry(name="a", sid="2")])
        b = mcp_json_for([entry(name="a", sid="2"), entry(name="z", sid="1")])
        assert json.dumps(a, sort_keys=False) == json.dumps(b, sort_keys=False)


class TestRuntimeProjection:
    """The transport factory renders mcp.json into the owner's home."""

    @pytest.fixture
    def make_runtime_for_mcp(self, tmp_path, monkeypatch):
        from tests.test_pi_runtime import FakeStore  # reuse the store fake

        template = tmp_path / "template"
        template.mkdir()
        (template / "settings.json").write_text("{}")

        class RecordingRenderer(PihomeRenderer):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.rendered_json: dict[str, object] = {}

            def render_json(self, user_id, name, payload):
                super().render_json(user_id, name, payload)
                self.rendered_json[name] = payload

        renderer = RecordingRenderer(
            base_dir=tmp_path / "homes",
            template_dir=template,
            secret_files=frozenset({MCP_JSON_NAME}),  # production posture
        )
        monkeypatch.setattr("octave.pi_bridge.runtime.SessionStore", FakeStore)

        class RowDb:
            def __init__(self, rows):
                self._rows = rows

            async def execute(self, _stmt):
                rows = self._rows

                class R:
                    def scalars(self):
                        return self

                    def all(self):
                        return rows

                    def __iter__(self):
                        return iter([])  # VaultStore: no vault rows here

                return R()

            async def get(self, _model, _pk):
                return None  # user row fallback

        def _make(*, rows):
            class Ctx:
                async def __aenter__(self):
                    return RowDb(rows)

                async def __aexit__(self, *a):
                    return False

            from tests.test_pi_runtime import FakeSupervisor

            settings = PiRuntimeSettings(runtime_enabled=True, bin="pi")
            rt = PiRuntime(
                settings=settings,
                session_factory=lambda: Ctx(),
                renderer=renderer,
                supervisor=FakeSupervisor(),
            )
            return rt, renderer

        return _make

    async def test_spawn_renders_fleet_into_home(self, tmp_path, make_runtime_for_mcp):
        rt, renderer = make_runtime_for_mcp(
            rows=[
                SimpleNamespace(
                    id="m1",
                    name="Alpha",
                    enabled=True,
                    transport="stdio",
                    command="run-a",
                    args=["--x"],
                    env={"TOKEN": "sekret"},
                    url=None,
                    headers=None,
                ),
                SimpleNamespace(
                    id="m2",
                    name="Beta",
                    enabled=False,
                    transport="http",
                    command=None,
                    args=None,
                    env=None,
                    url="https://b.example/mcp",
                    headers={"H": "1"},
                ),
            ]
        )
        await rt._transport_for("sess-1")  # the spawn seam
        written = renderer.rendered_json[MCP_JSON_NAME]
        # Secret posture: mcp.json carries env/header values -> 0600.
        target = renderer.paths("alice").root / MCP_JSON_NAME
        assert target.stat().st_mode & 0o777 == 0o600
        assert "sekret" in target.read_text()
        servers = written["mcpServers"]
        assert servers["Alpha"]["env"] == {"TOKEN": "sekret"}
        assert servers["Beta"] == {
            "enabled": False,
            "url": "https://b.example/mcp",
            "headers": {"H": "1"},
        }

    async def test_corrupt_row_skipped_others_survive(
        self, tmp_path, make_runtime_for_mcp
    ):
        rt, renderer = make_runtime_for_mcp(
            rows=[
                SimpleNamespace(
                    id="m1",
                    name="Good",
                    enabled=True,
                    transport="stdio",
                    command="c",
                    args=[],
                    env={},
                    url=None,
                    headers=None,
                ),
                SimpleNamespace(  # stdio without command -> McpConfigError
                    id="m2",
                    name="Bad",
                    enabled=True,
                    transport="stdio",
                    command=None,
                    args=[],
                    env={},
                    url=None,
                    headers=None,
                ),
            ]
        )
        await rt._transport_for("sess-1")
        servers = renderer.rendered_json[MCP_JSON_NAME]["mcpServers"]
        # builtin recall rides every fleet; only the corrupt row is dropped
        assert set(servers) == {"Good", "octave-recall"}

    async def test_builtin_recall_entry_shape(self, make_runtime_for_mcp) -> None:
        rt, renderer = make_runtime_for_mcp(rows=[])
        await rt._transport_for("sess-1")
        entry = renderer.rendered_json[MCP_JSON_NAME]["mcpServers"]["octave-recall"]
        assert entry["enabled"] is True
        assert entry["args"] == ["-m", "octave.recall.server"]
        assert entry["command"] == sys.executable
        # PYTHONPATH is pinned to the running octave's package root so
        # the child imports regardless of how the server was launched.
        assert entry["env"]["OCTAVE_RECALL_USER_ID"] == "alice"
        assert "/src" in entry["env"]["PYTHONPATH"] or "Octave" in entry["env"][
            "PYTHONPATH"
        ]

    async def test_user_row_wins_name_collision(self, make_runtime_for_mcp) -> None:
        rt, renderer = make_runtime_for_mcp(
            rows=[
                SimpleNamespace(
                    id="m9",
                    name="octave_recall",  # -/_ identity collision
                    enabled=True,
                    transport="stdio",
                    command="/opt/their/recall",
                    args=[],
                    env={},
                    url=None,
                    headers=None,
                )
            ]
        )
        await rt._transport_for("sess-1")
        servers = renderer.rendered_json[MCP_JSON_NAME]["mcpServers"]
        assert set(servers) == {"octave_recall"}  # builtin skipped
        assert servers["octave_recall"]["command"] == "/opt/their/recall"
