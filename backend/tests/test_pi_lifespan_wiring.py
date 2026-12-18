"""pi_lifespan wiring (Phase 2): settings -> renderer construction."""

import pytest
from fastapi import FastAPI

from octave.pi_bridge.lifespan import pi_lifespan


@pytest.fixture
def env(tmp_path, monkeypatch):
    template = tmp_path / "template"
    template.mkdir()
    (template / "settings.json").write_text("{}")
    ext = tmp_path / "ext-pack"
    ext.mkdir()
    (ext / "octave-gate.ts").write_text("export default function () {};")
    monkeypatch.setenv("OCTAVE_PI_RUNTIME_ENABLED", "1")
    monkeypatch.setenv("OCTAVE_PI_TEMPLATE_DIR", str(template))
    monkeypatch.setenv("OCTAVE_PI_HOME_ROOT", str(tmp_path / "homes"))
    monkeypatch.setenv("OCTAVE_PI_EXTENSIONS_DIR", str(ext))
    return tmp_path


async def test_runtime_enabled_builds_runtime(env, monkeypatch) -> None:
    # The lifespan only builds a PiRuntime; the supervisor never spawns
    # without a session, so no pi process starts here.
    monkeypatch.setattr("octave.pi_bridge.lifespan.PiRuntime.start", _noop_start)
    app = FastAPI()
    app.state.db_session_factory = None
    async with pi_lifespan(app):
        rt = app.state.pi_runtime
        assert rt is not None
        assert rt._settings.extensions_dir  # setting flowed through
        # The renderer got the extension pack + gate template:
        paths = rt._renderer.render("wiring-check-user")
        assert (paths.root / "extensions").is_symlink()
        assert (
            "octave-gate.ts" in (paths.root / "extensions").readlink().name
            or (paths.root / "extensions" / "octave-gate.ts").exists()
        )


async def test_runtime_disabled_is_noop(env, monkeypatch) -> None:
    monkeypatch.setenv("OCTAVE_PI_RUNTIME_ENABLED", "0")
    app = FastAPI()
    async with pi_lifespan(app):
        assert getattr(app.state, "pi_runtime", None) is None


async def _noop_start(self) -> None:
    return None
