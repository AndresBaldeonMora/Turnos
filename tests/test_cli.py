import time

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from turnos import api, cli
from turnos.api import create_app
from turnos.models import Booking


def test_reseed_command(tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{(tmp_path / 'c.db').as_posix()}"
    monkeypatch.setenv("TURNOS_DATABASE_URL", url)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["reseed"]) == 0
    assert "reiniciada" in capsys.readouterr().out
    app = create_app(url)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Booking)) > 100


def test_serve_command_passes_options(monkeypatch, tmp_path):
    seen = {}

    def fake_run(app, host, port):
        seen.update(host=host, port=port, app=app)

    monkeypatch.setattr("uvicorn.run", fake_run)
    url = f"sqlite:///{(tmp_path / 's.db').as_posix()}"
    assert cli.main(["serve", "--host", "10.0.0.5", "--port", "9100", "--database-url", url]) == 0
    assert (seen["host"], seen["port"]) == ("10.0.0.5", 9100)


def test_periodic_reset_runs(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setenv("TURNOS_RESET_HOURS", "0.00002")
    real = api.reseed

    def counting(engine, factory):
        calls.append(1)
        real(engine, factory)

    monkeypatch.setattr(api, "reseed", counting)
    app = create_app(f"sqlite:///{(tmp_path / 'r.db').as_posix()}")
    with TestClient(app):
        time.sleep(0.6)
    assert calls
