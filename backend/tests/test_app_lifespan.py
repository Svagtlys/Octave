"""Real app.py lifespan smoke (gap that let a bad edit ship once).

Route tests build their own FastAPI instances, so nothing else proves
octave.app's composed lifespan actually wires db/inference/pi state in
order. Here the REAL app boots against a temp sqlite DB (flag off: no
pi processes) and the health endpoint answers.
"""

from pathlib import Path

from starlette.testclient import TestClient


def test_real_app_boots_and_answers_health(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("OCTAVE_DB_URL", f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    monkeypatch.setenv("OCTAVE_DB_AUTO_MIGRATE", "true")
    monkeypatch.delenv("OCTAVE_PI_RUNTIME_ENABLED", raising=False)

    from importlib import reload

    import octave.app as app_module

    module = reload(app_module)  # fresh module-level app: the health suite
    # keeps its own pristine `octave.app.app` reference untouched
    with TestClient(module.app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["db"]["status"] == "ok"
