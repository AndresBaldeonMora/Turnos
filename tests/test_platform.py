import threading
import time
from datetime import timedelta

import httpx
import pytest
import uvicorn
from sqlalchemy import func, select

from turnos import config
from turnos.api import create_app, reseed
from turnos.models import Block, Booking, Member

from .conftest import login


def test_seed_shape(app):
    with app.state.factory() as db:
        members = list(db.scalars(select(Member).order_by(Member.id)))
        assert [m.email for m in members][:6] == [
            "lucia@tulipanes.test",
            "marco@tulipanes.test",
            "rosa@tulipanes.test",
            "ivan@tulipanes.test",
            "camila@tulipanes.test",
            "admin@tulipanes.test",
        ]
        assert [m.blocked for m in members][:6] == [False, False, False, True, False, False]
        assert len({m.email for m in members}) == len(members)
        assert all(m.password_hash == "!" for m in members[6:])
        assert db.scalar(select(func.count()).select_from(Block)) == 1
        lucia = db.scalar(select(func.count()).select_from(Booking).where(Booking.member_id == 1))
        assert lucia == 5


def test_seed_respects_the_weekly_rule(app):
    from collections import Counter

    with app.state.factory() as db:
        counts = Counter()
        for booking in db.scalars(select(Booking)):
            monday = booking.start.date() - timedelta(days=booking.start.weekday())
            counts[(booking.member_id, monday)] += 1
        keys = {(b.court_id, b.start) for b in db.scalars(select(Booking))}
        total = db.scalar(select(func.count()).select_from(Booking))
    assert max(counts.values()) <= config.WEEKLY_LIMIT
    assert len(keys) == total


def test_seed_follows_the_clock(tmp_path, monkeypatch):
    monkeypatch.setenv("TURNOS_NOW", "2027-03-10T10:00")
    app = create_app(f"sqlite:///{(tmp_path / 'later.db').as_posix()}")
    with app.state.factory() as db:
        starts = [b.start for b in db.scalars(select(Booking).where(Booking.member_id == 1))]
        block = db.scalar(select(Block))
    assert min(starts).isoformat() > "2027-03-01"
    assert block.start_at.isoformat() > "2027-03-10"


def test_reseed_restores_demo_data(app):
    with app.state.factory() as db:
        db.query(Booking).delete()
        db.commit()
    reseed(app.state.engine, app.state.factory)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Booking)) > 100


def test_existing_database_is_not_reseeded(tmp_path):
    url = f"sqlite:///{(tmp_path / 'keep.db').as_posix()}"
    first = create_app(url)
    with first.state.factory() as db:
        db.query(Booking).delete()
        db.commit()
    second = create_app(url)
    with second.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Booking)) == 0


def test_health_and_static_page(client):
    assert client.get("/api/health").json() == {"status": "ok", "now": "2026-12-03T19:24"}
    page = client.get("/")
    assert page.status_code == 200
    assert "Turnos" in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY"
    assert client.get("/api/health").headers["cache-control"] == "no-store"


def test_default_clock_is_lima_time(monkeypatch):
    monkeypatch.delenv("TURNOS_NOW")
    moment = config.now()
    assert moment.tzinfo is None
    assert moment.second == 0


def test_reset_hours_env(monkeypatch):
    assert config.reset_hours() == 0.0
    monkeypatch.setenv("TURNOS_RESET_HOURS", "6")
    assert config.reset_hours() == 6.0


def test_database_url_default_and_override(monkeypatch, tmp_path):
    monkeypatch.setenv("TURNOS_DATABASE_URL", "sqlite:///otra.db")
    assert config.database_url() == "sqlite:///otra.db"
    monkeypatch.delenv("TURNOS_DATABASE_URL")
    monkeypatch.chdir(tmp_path)
    assert config.database_url().startswith("sqlite:///data/turnos.db")


@pytest.fixture
def live(tmp_path):
    app = create_app(f"sqlite:///{(tmp_path / 'live.db').as_posix()}")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def fresh_members(live, count):
    admin = httpx.Client(base_url=live, timeout=30)
    assert login(admin, "admin").status_code == 200
    clients = []
    for i in range(count):
        email = f"nuevo{i}@tulipanes.test"
        made = admin.post("/api/admin/members", json={"name": f"Nuevo {i}", "email": email}).json()
        c = httpx.Client(base_url=live, timeout=30)
        assert login(c, email, made["temp_password"]).status_code == 200
        clients.append(c)
    return clients


def test_concurrent_bookings_of_one_slot_produce_one_winner(live):
    clients = fresh_members(live, 4)
    probe = clients[0].get("/api/availability?court=2&from=2026-12-14&to=2026-12-14").json()
    target = [s["start"] for s in probe["slots"] if s["state"] == "free"][0]
    barrier = threading.Barrier(16)
    results = []

    def attempt(c):
        barrier.wait()
        results.append(c.post("/api/bookings", json={"court": 2, "start": target}).status_code)

    threads = [threading.Thread(target=attempt, args=(clients[i % 4],)) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results).count(201) == 1
    assert results.count(409) == 15
    with httpx.Client(base_url=live) as admin:
        login(admin, "admin")
        same = [
            b
            for b in admin.get("/api/admin/bookings").json()
            if b["court"] == 2 and b["start"] == target
        ]
    assert len(same) == 1


def test_concurrent_bookings_cannot_exceed_weekly_limit(live):
    c = fresh_members(live, 1)[0]
    week = c.get("/api/availability?court=3&from=2026-12-21&to=2026-12-27").json()["slots"]
    free = [s["start"] for s in week if s["state"] == "free"][:10]
    barrier = threading.Barrier(len(free))
    results = []

    def attempt(start):
        barrier.wait()
        results.append(c.post("/api/bookings", json={"court": 3, "start": start}).status_code)

    threads = [threading.Thread(target=attempt, args=(s,)) for s in free]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    mine = [
        m for m in c.get("/api/bookings/mine").json() if "2026-12-21" <= m["start"] < "2026-12-28"
    ]
    assert results.count(201) == len(mine) <= config.WEEKLY_LIMIT
