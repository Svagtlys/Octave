"""Tests for octave.pi_bridge.pihome (P1-4) and spawn_plan (P1-5)."""

import json
import os
import stat
from pathlib import Path

import pytest

from octave.pi_bridge.pihome import (
    DEFAULT_TEMPLATE_FILES,
    GATE_POLICY_NAME,
    PihomeError,
    PihomeRenderer,
)
from octave.pi_bridge.spawn_plan import SpawnPlanError, build_spawn_plan


@pytest.fixture
def template(tmp_path: Path) -> Path:
    t = tmp_path / "template"
    t.mkdir()
    (t / "models.json").write_text('{"providers": {"local-model": {}}}')
    (t / "settings.json").write_text('{"defaultModel": "m1"}')
    (t / "auth.json").write_text('{"secret": "hunter2"}')
    return t


@pytest.fixture
def renderer(tmp_path: Path, template: Path) -> PihomeRenderer:
    base = tmp_path / "pihomes"
    base.mkdir()
    npm = tmp_path / "npm-shared"
    npm.mkdir()
    ext = tmp_path / "ext-pack"
    ext.mkdir()
    return PihomeRenderer(
        base_dir=base,
        template_dir=template,
        shared_npm_dir=npm,
        shared_extensions_dir=ext,
    )


def test_layout_and_file_render(renderer: PihomeRenderer) -> None:
    paths = renderer.render("user-a")
    assert (paths.root / "models.json").is_file()
    assert (paths.root / "settings.json").is_file()
    assert (paths.root / "auth.json").is_file()
    assert paths.sessions.is_dir()


def test_directories_are_owner_only(renderer: PihomeRenderer) -> None:
    paths = renderer.render("user-a")
    for d in (paths.root, paths.sessions):
        mode = stat.S_IMODE(d.stat().st_mode)
        assert mode == 0o700, f"{d} mode {oct(mode)}"


def test_secret_file_mode_and_never_group_readable(
    renderer: PihomeRenderer,
) -> None:
    paths = renderer.render("user-a")
    mode = stat.S_IMODE((paths.root / "auth.json").stat().st_mode)
    assert mode == 0o600, oct(mode)
    assert stat.S_IMODE((paths.root / "settings.json").stat().st_mode) == 0o644


def test_render_is_idempotent_untouched(renderer: PihomeRenderer) -> None:
    paths = renderer.render("user-a")
    before = (paths.root / "models.json").stat().st_mtime_ns
    mtime_dir = paths.root.stat().st_mtime_ns
    paths2 = renderer.render("user-a")
    assert paths2.root == paths.root
    assert (paths.root / "models.json").stat().st_mtime_ns == before
    # no temp-file litter left behind
    assert not list(paths.root.glob(".*.tmp"))
    assert mtime_dir  # sanity


def test_template_change_propagates(renderer: PihomeRenderer, template: Path) -> None:
    paths = renderer.render("user-a")
    template.joinpath("settings.json").write_text('{"defaultModel": "m2"}')
    renderer.render("user-a")
    assert json.loads((paths.root / "settings.json").read_text()) == {
        "defaultModel": "m2"
    }


def test_users_are_isolated(renderer: PihomeRenderer) -> None:
    a = renderer.render("user-a")
    b = renderer.render("user-b")
    assert a.root != b.root
    (a.sessions / "x.jsonl").write_text("mine")
    assert not (b.sessions / "x.jsonl").exists()


def test_symlinks_created_once(renderer: PihomeRenderer) -> None:
    paths = renderer.render("user-a")
    assert (paths.root / "npm").is_symlink()
    assert (paths.root / "extensions").is_symlink()
    renderer.render("user-a")  # no exception, still a link
    assert (paths.root / "npm").is_symlink()


def test_real_dir_at_symlink_slot_moved_aside_not_deleted(
    renderer: PihomeRenderer,
) -> None:
    paths = renderer.render("user-a")
    link = paths.root / "npm"
    target = os.readlink(link)
    link.unlink()
    link.mkdir()
    (link / "precious.db").write_text("data")
    renderer.render("user-a")
    assert link.is_symlink() and os.readlink(link) == target
    assert (paths.root / "npm.pre-pihome" / "precious.db").read_text() == "data"


@pytest.mark.parametrize("bad", ["..", "../user-b", "a/b", "", "."])
def test_path_shaped_user_ids_fail_loud(
    renderer: PihomeRenderer, bad: str
) -> None:
    with pytest.raises(PihomeError):
        renderer.render(bad)


def test_render_json_requires_existing_home(renderer: PihomeRenderer) -> None:
    with pytest.raises(PihomeError, match="not rendered"):
        renderer.render_json("ghost", "context.json", {"a": 1})


def test_render_json_writes_and_updates(renderer: PihomeRenderer) -> None:
    paths = renderer.render("user-a")
    renderer.render_json("user-a", "context.json", {"prefs": ["metric"]})
    f = paths.root / "context.json"
    assert json.loads(f.read_text()) == {"prefs": ["metric"]}
    renderer.render_json("user-a", "context.json", {"prefs": []})
    assert json.loads(f.read_text()) == {"prefs": []}


def test_render_json_rejects_unsafe_names(renderer: PihomeRenderer) -> None:
    renderer.render("user-a")
    for bad in ("../escape.json", "nope.txt", ".hidden.json", "a/b.json"):
        with pytest.raises(PihomeError):
            renderer.render_json("user-a", bad, {})


def test_render_agent_file_mirrors_under_pi_agent(renderer: PihomeRenderer) -> None:
    """pi-local-models reads {cwd}/.pi/agent/local-models.json and ignores
    PI_CODING_AGENT_DIR — the renderer needs a fixed-prefix mirror path."""
    paths = renderer.render("user-a")
    renderer.render_agent_file("user-a", "local-models.json", b'{"url": "x"}\n')
    mirrored = paths.root / ".pi" / "agent" / "local-models.json"
    assert mirrored.read_bytes() == b'{"url": "x"}\n'
    # refresh overwrites, not appends
    renderer.render_agent_file("user-a", "local-models.json", b'{"url": "y"}\n')
    assert mirrored.read_bytes() == b'{"url": "y"}\n'


def test_render_agent_file_still_validates_name(renderer: PihomeRenderer) -> None:
    renderer.render("user-a")
    for bad in ("../escape.json", "a/b.json", ".hidden.json", "nope.txt"):
        with pytest.raises(PihomeError):
            renderer.render_agent_file("user-a", bad, b"{}")


def test_missing_template_file_is_skipped(tmp_path: Path) -> None:
    t = tmp_path / "template"
    t.mkdir()
    (t / "settings.json").write_text("{}")
    r = PihomeRenderer(base_dir=tmp_path / "homes", template_dir=t)
    paths = r.render("solo")
    assert (paths.root / "settings.json").is_file()
    assert not (paths.root / "models.json").exists()


def test_missing_template_dir_fails() -> None:
    with pytest.raises(PihomeError, match="template dir"):
        PihomeRenderer(base_dir=Path("/x"), template_dir=Path("/nope"))


# -- spawn plan ------------------------------------------------------------


def test_spawn_plan_defaults_to_octave_id(renderer: PihomeRenderer) -> None:
    paths = renderer.render("user-a")
    plan = build_spawn_plan(
        pi_bin="/usr/bin/pi",
        pihome=paths,
        session_id="deadbeef" * 4,
        base_env={"PATH": "/bin"},
    )
    assert plan.argv[:3] == ("/usr/bin/pi", "--mode", "rpc")
    assert plan.argv[plan.argv.index("--session-id") + 1] == "deadbeef" * 4
    assert plan.argv[plan.argv.index("--session-dir") + 1] == str(paths.sessions)
    assert plan.pi_session_id == "deadbeef" * 4
    assert plan.env["PI_CODING_AGENT_DIR"] == str(paths.root)
    assert plan.env["PI_CODING_AGENT_SESSION_DIR"] == str(paths.sessions)
    assert plan.env["PATH"] == "/bin"  # base env preserved
    assert plan.cwd == paths.root


def test_spawn_plan_explicit_pi_id_wins(renderer: PihomeRenderer) -> None:
    paths = renderer.render("user-a")
    plan = build_spawn_plan(
        pi_bin="pi",
        pihome=paths,
        session_id="octave-session",
        pi_session_id="forked-99",
        base_env={},
    )
    assert plan.pi_session_id == "forked-99"


def test_spawn_plan_extra_args_appended(renderer: PihomeRenderer) -> None:
    paths = renderer.render("user-a")
    plan = build_spawn_plan(
        pi_bin="pi",
        pihome=paths,
        session_id="s1",
        base_env={},
        extra_args=("--thinking", "high"),
    )
    assert plan.argv[-2:] == ("--thinking", "high")


@pytest.mark.parametrize(
    "bad", ["", "has space", "../evil", "x" * 65, "/abs", "id;rm -rf"]
)
def test_spawn_plan_rejects_bad_ids(renderer: PihomeRenderer, bad: str) -> None:
    paths = renderer.render("user-a")
    with pytest.raises(SpawnPlanError):
        build_spawn_plan(
            pi_bin="pi",
            pihome=paths,
            session_id=bad,
            base_env={},
        )


def test_gate_policy_file_renders(tmp_path: Path) -> None:
    """octave-gate.json rides the template (skip-if-absent like the rest)."""
    template = tmp_path / "template"
    template.mkdir()
    (template / "settings.json").write_text("{}")
    policy = {"denyTools": ["bash"]}
    (template / GATE_POLICY_NAME).write_text(json.dumps(policy))
    renderer = PihomeRenderer(
        base_dir=tmp_path / "homes",
        template_dir=template,
        template_files=DEFAULT_TEMPLATE_FILES + (GATE_POLICY_NAME,),
    )
    paths = renderer.render("alice")
    assert json.loads((paths.root / GATE_POLICY_NAME).read_text()) == policy

    # and absent is fine (no gate file -> gate extension defaults)
    (template / GATE_POLICY_NAME).unlink()
    paths2 = renderer.render("bob")
    assert not (paths2.root / GATE_POLICY_NAME).exists()
