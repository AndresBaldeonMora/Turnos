import csv
import io

from turnos import config
from turnos.service import safe_cell

from .conftest import as_member, login, second_client

ADMIN_GETS = (
    "/api/admin/bookings",
    "/api/admin/blocks",
    "/api/admin/members",
    "/api/admin/prices",
    "/api/admin/report.csv",
)


def test_members_cannot_use_admin_endpoints(client):
    as_member(client)
    for url in ADMIN_GETS:
        response = client.get(url)
        assert response.status_code == 403, url
        assert response.json()["code"] == "FORBIDDEN"
    assert (
        client.post(
            "/api/admin/blocks",
            json={"court": 1, "from": "2026-12-20T08:00", "to": "2026-12-20T10:00", "reason": "x"},
        ).status_code
        == 403
    )
    assert (
        client.post("/api/admin/members", json={"name": "A", "email": "a@b.co"}).status_code == 403
    )
    assert client.patch("/api/admin/members", json={"id": 2, "blocked": True}).status_code == 403
    assert (
        client.put("/api/admin/prices", json=[{"court": 1, "day": 1, "night": 1}]).status_code
        == 403
    )
    assert client.delete("/api/admin/blocks/1").status_code == 403


def test_anonymous_cannot_use_admin_endpoints(client):
    for url in ADMIN_GETS:
        assert client.get(url).status_code == 401


def test_admin_bookings_list(client):
    as_member(client, "admin")
    rows = client.get("/api/admin/bookings").json()
    assert len(rows) > 100
    assert set(rows[0]) == {"id", "member", "name", "court", "start", "price"}
    assert rows == sorted(rows, key=lambda r: r["start"])


def test_blocks_lifecycle(client):
    as_member(client, "admin")
    assert [b["reason"] for b in client.get("/api/admin/blocks").json()] == [
        "Mantenimiento de césped – Cancha 3"
    ]
    free = client.get("/api/availability?court=2&from=2026-12-22&to=2026-12-22").json()["slots"]
    for item in free:
        if item["state"] == "booked":
            continue
    clear = [s["start"] for s in free if s["state"] == "free"]
    assert clear
    created = client.post(
        "/api/admin/blocks",
        json={"court": 2, "from": "2026-12-27T08:00", "to": "2026-12-27T20:00", "reason": "Torneo"},
    )
    if created.status_code == 409:
        for booking in client.get("/api/admin/bookings").json():
            if (
                booking["court"] == 2
                and "2026-12-27T08:00" <= booking["start"] < "2026-12-27T20:00"
            ):
                client.delete(f"/api/bookings/{booking['id']}")
        created = client.post(
            "/api/admin/blocks",
            json={
                "court": 2,
                "from": "2026-12-27T08:00",
                "to": "2026-12-27T20:00",
                "reason": "Torneo",
            },
        )
    assert created.status_code == 201
    block = created.json()
    assert block["reason"] == "Torneo"
    state = client.get("/api/availability?court=2&from=2026-12-27&to=2026-12-27").json()["slots"]
    assert [s["state"] for s in state if "08:00" <= s["start"][11:] < "20:00"] == ["blocked"] * 12
    member = second_client(client.app, "lucia")
    assert (
        member.post("/api/bookings", json={"court": 2, "start": "2026-12-27T10:00"}).json()["code"]
        == "SLOT_TAKEN"
    )
    assert client.delete(f"/api/admin/blocks/{block['id']}").status_code == 200
    assert client.delete(f"/api/admin/blocks/{block['id']}").status_code == 404


def test_block_over_existing_bookings_is_refused(client):
    as_member(client, "admin")
    response = client.post(
        "/api/admin/blocks",
        json={"court": 1, "from": "2026-12-08T19:00", "to": "2026-12-08T22:00", "reason": "Obra"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "BLOCK_OVERLAP"


def test_block_validation(client):
    as_member(client, "admin")
    base = {"court": 1, "from": "2026-12-20T08:00", "to": "2026-12-20T10:00", "reason": "Obra"}
    bad = (
        {**base, "reason": "   "},
        {**base, "reason": "x" * 130},
        {**base, "to": "2026-12-20T08:00"},
        {**base, "to": "2026-12-19T08:00"},
        {**base, "from": "ayer"},
        {**base, "court": 9},
        {**base, "to": "2027-03-20T08:00"},
        {"court": 1, "reason": "x"},
    )
    for payload in bad:
        assert client.post("/api/admin/blocks", json=payload).status_code == 422, payload


def test_member_lifecycle(app, client):
    admin = as_member(client, "admin")
    listing = admin.get("/api/admin/members").json()
    assert [m["name"] for m in listing][:2] == ["Lucía Paredes", "Marco Huamán"]
    assert all("password" not in str(m) for m in listing)
    created = admin.post(
        "/api/admin/members", json={"name": "  Nora   Vidal ", "email": "Nora@Tulipanes.test"}
    )
    assert created.status_code == 201
    body = created.json()
    assert body["name"] == "Nora Vidal"
    assert body["email"] == "nora@tulipanes.test"
    temp = body["temp_password"]
    assert len(temp) == 10
    fresh = second_client(app, "admin")
    assert login(fresh, "nora@tulipanes.test", temp).status_code == 200
    assert (
        admin.post(
            "/api/admin/members", json={"name": "Otra", "email": "nora@tulipanes.test"}
        ).json()["code"]
        == "EMAIL_TAKEN"
    )
    for payload in (
        {"name": "", "email": "a@b.co"},
        {"name": "A", "email": "sin-arroba"},
        {"name": "=cmd", "email": "c@d.co"},
        {"name": "x" * 90, "email": "e@f.co"},
    ):
        assert admin.post("/api/admin/members", json=payload).status_code == 422, payload


def test_block_and_unblock_member(app, client):
    admin = as_member(client, "admin")
    assert (
        admin.patch("/api/admin/members", json={"id": 3, "blocked": True}).json()["blocked"] is True
    )
    assert login(second_client(app, "admin"), "rosa").json()["code"] == "BLOCKED"
    assert (
        admin.patch("/api/admin/members", json={"id": 3, "blocked": False}).json()["blocked"]
        is False
    )
    assert login(second_client(app, "admin"), "rosa").status_code == 200


def test_reset_password(app, client):
    admin = as_member(client, "admin")
    other = second_client(app, "marco")
    reset = admin.patch("/api/admin/members", json={"id": 2, "reset": True}).json()
    assert other.get("/api/me").status_code == 401
    assert (
        login(second_client(app, "admin"), "marco", "demo1234").json()["code"] == "BAD_CREDENTIALS"
    )
    assert login(second_client(app, "admin"), "marco", reset["temp_password"]).status_code == 200


def test_remove_member_drops_future_bookings(app, client):
    admin = as_member(client, "admin")
    before = [b for b in admin.get("/api/admin/bookings").json() if b["member"] == 1]
    assert any(b["start"] > "2026-12-03T19:24" for b in before)
    result = admin.patch("/api/admin/members", json={"id": 1, "active": False}).json()
    assert result["active"] is False
    after = [b for b in admin.get("/api/admin/bookings").json() if b["member"] == 1]
    assert all(b["start"] <= "2026-12-03T19:24" for b in after)
    assert 1 not in [m["id"] for m in admin.get("/api/admin/members").json()]
    assert login(second_client(app, "admin"), "lucia").json()["code"] == "BAD_CREDENTIALS"


def test_member_updates_errors(client):
    admin = as_member(client, "admin")
    assert admin.patch("/api/admin/members", json={"id": 999, "blocked": True}).status_code == 404
    assert admin.patch("/api/admin/members", json={"id": 6, "blocked": True}).status_code == 404


def test_prices(app, client):
    admin = as_member(client, "admin")
    assert admin.get("/api/admin/prices").json() == [
        {"court": 1, "day": 70.0, "night": 90.0},
        {"court": 2, "day": 70.0, "night": 90.0},
        {"court": 3, "day": 70.0, "night": 90.0},
    ]
    updated = admin.put("/api/admin/prices", json=[{"court": 1, "day": 80, "night": 99.5}]).json()
    assert updated[0] == {"court": 1, "day": 80.0, "night": 99.5}
    member = second_client(app, "lucia")
    slots = member.get("/api/availability?court=1&from=2026-12-14&to=2026-12-14").json()["slots"]
    assert {s["price"] for s in slots if s["start"][11:13] < "18"} == {80.0}
    assert {s["price"] for s in slots if s["start"][11:13] >= "18"} == {99.5}


def test_price_validation(client):
    admin = as_member(client, "admin")
    for payload in (
        [],
        [{"court": 9, "day": 1, "night": 1}],
        [{"court": 1, "day": -1, "night": 1}],
        [{"court": 1, "day": 1, "night": 99999}],
        [{"court": 1, "day": "1", "night": 1}],
        [{"court": 1, "day": True, "night": 1}],
        [{"court": 1, "day": 1}],
        ["x"],
    ):
        assert admin.put("/api/admin/prices", json=payload).status_code == 422, payload
    assert admin.get("/api/admin/prices").json()[0]["day"] == 70.0


def test_report_csv(client):
    admin = as_member(client, "admin")
    response = admin.get("/api/admin/report.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows[0] == ["court", "date", "hour", "state", "member", "price"]
    assert all("2026-11-30" <= r[1] <= "2026-12-06" for r in rows[1:])
    states = {r[3] for r in rows[1:]}
    assert states == {"booked"}
    ranged = admin.get("/api/admin/report.csv?from=2026-12-12&to=2026-12-12").content.decode(
        "utf-8-sig"
    )
    assert "blocked" in ranged
    assert "Mantenimiento" in ranged
    assert admin.get("/api/admin/report.csv?from=2026-12-12&to=2026-01-01").status_code == 422


def test_csv_cells_are_neutralised():
    assert safe_cell("=1+1") == "'=1+1"
    assert safe_cell("@x") == "'@x"
    assert safe_cell("+1") == "'+1"
    assert safe_cell("-1") == "'-1"
    assert safe_cell("Ana") == "Ana"
    assert safe_cell(None) == ""


def test_week_boundary_helpers():
    from datetime import datetime

    from turnos.service import week_bounds

    lower, upper = week_bounds(datetime(2026, 12, 6, 23, 0))
    assert lower == datetime(2026, 11, 30)
    assert upper == datetime(2026, 12, 7)
    assert config.WEEKLY_LIMIT == 3
