import pytest
from fastapi.testclient import TestClient

from turnos.api import create_app

NOW = "2026-12-03T19:24"
PASSWORD = "demo1234"


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setenv("TURNOS_NOW", NOW)


@pytest.fixture
def app(tmp_path):
    return create_app(f"sqlite:///{(tmp_path / 't.db').as_posix()}")


@pytest.fixture
def client(app):
    with TestClient(app, base_url="http://testserver") as c:
        yield c


def login(client, who, password=PASSWORD):
    email = who if "@" in who else f"{who}@tulipanes.test"
    return client.post("/api/auth/login", json={"email": email, "password": password})


def as_member(client, who="lucia"):
    response = login(client, who)
    assert response.status_code == 200, response.text
    return client


def second_client(app, who):
    c = TestClient(app, base_url="http://testserver")
    c.__enter__()
    assert login(c, who).status_code == 200
    return c


def slot(day, hour):
    return f"{day}T{hour:02d}:00"
