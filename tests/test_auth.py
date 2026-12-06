from datetime import timedelta

from turnos import config, security
from turnos.models import Session

from .conftest import as_member, login, second_client


def test_login_sets_http_only_cookie(client):
    response = login(client, "lucia")
    assert response.status_code == 200
    assert response.json() == {"user": {"id": 1, "name": "Lucía Paredes", "role": "member"}}
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "samesite=lax" in cookie.lower()
    assert "secure" not in cookie.lower()
    assert client.get("/api/me").json()["user"]["name"] == "Lucía Paredes"


def test_cookie_is_secure_over_https(app):
    from fastapi.testclient import TestClient

    with TestClient(app, base_url="https://testserver") as secure:
        cookie = login(secure, "lucia").headers["set-cookie"]
    assert "Secure" in cookie


def test_admin_login_role(client):
    assert login(client, "admin").json()["user"]["role"] == "admin"


def test_bad_credentials(client):
    for who, pw in (("lucia", "mala"), ("nadie@x.test", "demo1234"), ("lucia", "")):
        response = login(client, who, pw)
        assert response.status_code == 401
        assert response.json()["code"] == "BAD_CREDENTIALS"


def test_blocked_account_needs_right_password(client):
    assert login(client, "ivan", "mala").json()["code"] == "BAD_CREDENTIALS"
    blocked = login(client, "ivan")
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "BLOCKED"


def test_lockout_after_five_failures_and_expires(client, monkeypatch):
    for _ in range(5):
        assert login(client, "marco", "mala").status_code == 401
    locked = login(client, "marco")
    assert locked.status_code == 429
    assert locked.json()["code"] == "TOO_MANY"
    assert login(client, "lucia").status_code == 200
    later = config.now() + timedelta(minutes=16)
    monkeypatch.setattr(config, "now", lambda: later)
    assert login(client, "marco").status_code == 200


def test_success_clears_failures(client):
    for _ in range(4):
        login(client, "rosa", "mala")
    assert login(client, "rosa").status_code == 200
    for _ in range(4):
        login(client, "rosa", "mala")
    assert login(client, "rosa").status_code == 200


def test_me_requires_session(client):
    response = client.get("/api/me")
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


def test_logout_kills_session(client):
    as_member(client)
    token = client.cookies.get(config.COOKIE)
    assert client.post("/api/auth/logout").status_code == 200
    client.cookies.set(config.COOKIE, token)
    assert client.get("/api/me").json()["code"] == "EXPIRED"


def test_session_expires(client, monkeypatch):
    as_member(client)
    later = config.now() + timedelta(hours=config.SESSION_HOURS, minutes=1)
    monkeypatch.setattr(config, "now", lambda: later)
    response = client.get("/api/me")
    assert response.status_code == 401
    assert response.json()["code"] == "EXPIRED"


def test_forged_cookie_rejected(client):
    client.cookies.set(config.COOKIE, "x" * 40)
    assert client.get("/api/me").json()["code"] == "EXPIRED"


def test_password_is_hashed_with_salt(app):
    with app.state.factory() as db:
        from sqlalchemy import select

        from turnos.models import Member

        rows = list(db.scalars(select(Member)))
    hashes = [m.password_hash for m in rows if m.password_hash != "!"]
    assert len(hashes) == 6
    assert all(h.startswith("scrypt$") for h in hashes)
    assert all("demo1234" not in h for h in hashes)
    assert len(set(hashes)) == len(hashes)


def test_verify_password_edges():
    stored = security.hash_password("clave")
    assert security.verify_password("clave", stored)
    assert not security.verify_password("otra", stored)
    assert not security.verify_password("clave", "texto-sin-formato")
    assert not security.verify_password("clave", "md5$1$2$3$aa$bb")


def test_only_digest_of_token_is_stored(app, client):
    as_member(client)
    token = client.cookies.get(config.COOKIE)
    with app.state.factory() as db:
        from sqlalchemy import select

        stored = [s.token_hash for s in db.scalars(select(Session))]
    assert token not in stored
    assert security.token_digest(token) in stored


def test_blocking_a_member_ends_their_session(app, client):
    member_client = second_client(app, "marco")
    admin = as_member(client, "admin")
    assert member_client.get("/api/me").status_code == 200
    admin.patch("/api/admin/members", json={"id": 2, "blocked": True})
    gone = member_client.get("/api/me")
    assert gone.status_code in (401, 403)
    assert login(member_client, "marco").json()["code"] == "BLOCKED"


def test_cross_origin_writes_are_refused(client):
    as_member(client)
    ok = client.post("/api/auth/logout", headers={"Origin": "http://testserver"})
    assert ok.status_code == 200
    as_member(client)
    bad = client.post("/api/auth/logout", headers={"Origin": "https://evil.example"})
    assert bad.status_code == 403
    cross = client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 403
    assert client.get("/api/me").status_code == 200


def test_validation_error_shape(client):
    response = client.post("/api/auth/login", json={"email": "a"})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION"
