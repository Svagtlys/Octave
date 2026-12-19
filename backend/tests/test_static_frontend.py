"""Frontend mount: SPA shell, asset passthrough, API 404s stay JSON."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from octave.routes.frontend import mount_frontend


def _app(tmp_path: Path) -> tuple[FastAPI, TestClient]:
    (tmp_path / "index.html").write_text("<html>octave shell</html>")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("console.log(1)")
    app = FastAPI()

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    assert mount_frontend(app, str(tmp_path))
    return app, TestClient(app)


def test_spa_routes_fall_back_to_index(tmp_path: Path) -> None:
    _, client = _app(tmp_path)
    for path in ("/", "/settings", "/wishlist", "/sessions/s-1"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "octave shell" in r.text, path


def test_static_assets_served(tmp_path: Path) -> None:
    _, client = _app(tmp_path)
    r = client.get("/assets/app.js")
    assert r.status_code == 200
    assert "console.log" in r.text


def test_unknown_api_paths_stay_json_404(tmp_path: Path) -> None:
    _, client = _app(tmp_path)
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404
    assert r.json() == {"detail": "not found"}
    assert "octave shell" not in r.text


def test_traversal_is_not_served(tmp_path: Path) -> None:
    outside = tmp_path.parent / "secret.txt"
    outside.write_text("nope")
    _, client = _app(tmp_path)
    r = client.get("/../secret.txt", follow_redirects=False)
    # Either index.html (SPA fallback) or 404 — never the file's contents.
    assert "nope" not in r.text


def test_missing_dir_is_a_noop(tmp_path: Path) -> None:
    app = FastAPI()
    assert mount_frontend(app, str(tmp_path / "nowhere")) is False
