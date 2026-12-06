from turnos import config

from .conftest import as_member, second_client, slot

WEEK = "2026-12-07"


def free_slots(client, court=2, first=WEEK, last="2026-12-13", price=None):
    data = client.get(f"/api/availability?court={court}&from={first}&to={last}").json()
    return [
        s for s in data["slots"] if s["state"] == "free" and (price is None or s["price"] == price)
    ]


def test_availability_shape_and_states(client):
    as_member(client)
    data = client.get("/api/availability?court=1&from=2026-11-30&to=2026-12-06").json()
    slots = data["slots"]
    assert len(slots) == 7 * 15
    assert slots[0]["start"] == "2026-11-30T08:00"
    assert slots[0]["end"] == "2026-11-30T09:00"
    by_start = {s["start"]: s for s in slots}
    assert by_start["2026-12-03T20:00"]["state"] == "mine"
    assert by_start["2026-12-04T19:00"]["state"] == "mine"
    assert {s["state"] for s in slots} <= {"free", "booked", "mine", "blocked"}
    assert by_start["2026-12-01T10:00"]["price"] == 70.0
    assert by_start["2026-12-01T18:00"]["price"] == 90.0
    assert all("label" not in s for s in slots if s["state"] == "booked")


def test_blocked_slots_show_reason(client):
    as_member(client)
    data = client.get("/api/availability?court=3&from=2026-12-12&to=2026-12-12").json()
    blocked = [s for s in data["slots"] if s["state"] == "blocked"]
    assert [s["start"][11:] for s in blocked] == ["08:00", "09:00", "10:00", "11:00"]
    assert blocked[0]["label"] == "Mantenimiento de césped – Cancha 3"


def test_admin_sees_member_names(client):
    as_member(client, "admin")
    data = client.get("/api/availability?court=1&from=2026-12-03&to=2026-12-03").json()
    named = {s["start"]: s.get("label") for s in data["slots"] if s["state"] == "booked"}
    assert named
    assert all(name for name in named.values())
    lucia = [s for s in data["slots"] if s["start"] == "2026-12-03T20:00"][0]
    assert lucia["label"] == "Lucía Paredes"


def test_availability_validation(client):
    as_member(client)
    for query in (
        "court=9&from=2026-12-07&to=2026-12-08",
        "court=0&from=2026-12-07&to=2026-12-08",
        "court=1&from=mal&to=2026-12-08",
        "court=1&from=2026-12-09&to=2026-12-08",
        "court=1&from=2026-01-01&to=2026-03-01",
    ):
        response = client.get("/api/availability?" + query)
        assert response.status_code == 422, query
        assert response.json()["code"] == "VALIDATION"


def test_requires_login(client):
    assert client.get("/api/availability?court=1&from=2026-12-07&to=2026-12-08").status_code == 401
    assert client.get("/api/courts").status_code == 401
    assert client.get("/api/bookings/mine").status_code == 401
    assert (
        client.post("/api/bookings", json={"court": 1, "start": slot(WEEK, 10)}).status_code == 401
    )


def test_courts(client):
    as_member(client)
    assert client.get("/api/courts").json() == [
        {"id": 1, "name": "Cancha 1"},
        {"id": 2, "name": "Cancha 2"},
        {"id": 3, "name": "Cancha 3"},
    ]


def test_mine_lists_bookings_in_order(client):
    as_member(client)
    mine = client.get("/api/bookings/mine").json()
    assert [m["start"] for m in mine] == [
        "2026-11-27T20:00",
        "2026-12-03T20:00",
        "2026-12-04T19:00",
        "2026-12-08T20:00",
        "2026-12-12T17:00",
    ]
    assert set(mine[0]) == {"id", "court", "start", "price"}
    assert mine[0]["court"] == 2


def test_book_a_free_slot(client):
    as_member(client)
    target = free_slots(client, 2, price=70.0)[0]
    response = client.post("/api/bookings", json={"court": 2, "start": target["start"]})
    assert response.status_code == 201
    body = response.json()
    assert body["start"] == target["start"]
    assert body["price"] == 70.0
    data = client.get(f"/api/availability?court=2&from={WEEK}&to=2026-12-13").json()
    assert {s["start"]: s["state"] for s in data["slots"]}[target["start"]] == "mine"


def test_second_person_gets_slot_taken(app, client):
    as_member(client)
    target = free_slots(client, 2)[0]["start"]
    assert client.post("/api/bookings", json={"court": 2, "start": target}).status_code == 201
    other = second_client(app, "marco")
    clash = other.post("/api/bookings", json={"court": 2, "start": target})
    assert clash.status_code == 409
    assert clash.json()["code"] == "SLOT_TAKEN"


def test_weekly_limit(client):
    as_member(client)
    free = free_slots(client, 2, first="2026-11-30", last="2026-12-06")
    future = [s for s in free if s["start"] > "2026-12-03T19:24"]
    assert (
        client.post("/api/bookings", json={"court": 2, "start": future[0]["start"]}).status_code
        == 201
    )
    over = client.post("/api/bookings", json={"court": 2, "start": future[1]["start"]})
    assert over.status_code == 422
    assert over.json()["code"] == "WEEKLY_LIMIT"
    assert "3" in over.json()["message"]


def test_weekly_limit_is_per_week(client):
    as_member(client)
    free = free_slots(client, 3, first="2026-12-14", last="2026-12-20")
    for item in free[:3]:
        assert (
            client.post("/api/bookings", json={"court": 3, "start": item["start"]}).status_code
            == 201
        )
    assert (
        client.post("/api/bookings", json={"court": 3, "start": free[3]["start"]}).json()["code"]
        == "WEEKLY_LIMIT"
    )
    other_week = free_slots(client, 3, first="2026-12-21", last="2026-12-27")
    if other_week:
        assert (
            client.post(
                "/api/bookings", json={"court": 3, "start": other_week[0]["start"]}
            ).status_code
            == 201
        )


def test_past_slot(client):
    as_member(client)
    past = client.post("/api/bookings", json={"court": 2, "start": "2026-12-03T19:00"})
    assert past.status_code == 422
    assert past.json()["code"] == "PAST"
    assert (
        client.post("/api/bookings", json={"court": 2, "start": "2026-12-03T19:24"}).status_code
        == 422
    )


def test_blocked_slot_is_taken(client):
    as_member(client)
    response = client.post("/api/bookings", json={"court": 3, "start": "2026-12-12T09:00"})
    assert response.status_code == 409
    assert response.json()["code"] == "SLOT_TAKEN"


def test_invalid_slots(client):
    as_member(client)
    for start in (
        "2026-12-08T10:30",
        "2026-12-08T07:00",
        "2026-12-08T23:00",
        "2026-12-08",
        "mañana",
        "2026-13-40T10:00",
        "",
    ):
        response = client.post("/api/bookings", json={"court": 2, "start": start})
        assert response.status_code == 422, start
        assert response.json()["code"] == "VALIDATION"
    assert (
        client.post("/api/bookings", json={"court": 9, "start": slot(WEEK, 10)}).status_code == 422
    )
    assert (
        client.post("/api/bookings", json={"court": "dos", "start": slot(WEEK, 10)}).status_code
        == 422
    )


def test_price_is_a_snapshot(app, client):
    as_member(client)
    target = free_slots(client, 2, price=70.0)[0]["start"]
    booking = client.post("/api/bookings", json={"court": 2, "start": target}).json()
    admin = second_client(app, "admin")
    admin.put("/api/admin/prices", json=[{"court": 2, "day": 100, "night": 120}])
    mine = {m["id"]: m for m in client.get("/api/bookings/mine").json()}
    assert mine[booking["id"]]["price"] == 70.0


def test_move_booking(client):
    as_member(client)
    mine = {m["start"]: m for m in client.get("/api/bookings/mine").json()}
    original = mine["2026-12-08T20:00"]
    target = free_slots(client, 2, price=90.0)[0]["start"]
    moved = client.patch(f"/api/bookings/{original['id']}", json={"court": 2, "start": target})
    assert moved.status_code == 200
    assert moved.json()["court"] == 2
    assert moved.json()["start"] == target
    data = client.get(f"/api/availability?court=1&from={WEEK}&to=2026-12-13").json()
    assert {s["start"]: s["state"] for s in data["slots"]}["2026-12-08T20:00"] == "free"


def test_move_to_taken_slot(app, client):
    as_member(client)
    mine = {m["start"]: m for m in client.get("/api/bookings/mine").json()}
    other = second_client(app, "marco")
    taken = [
        s
        for s in other.get("/api/availability?court=1&from=2026-12-08&to=2026-12-08").json()[
            "slots"
        ]
        if s["state"] == "booked"
    ][0]["start"]
    response = client.patch(
        f"/api/bookings/{mine['2026-12-08T20:00']['id']}", json={"court": 1, "start": taken}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "SLOT_TAKEN"


def test_move_in_a_full_week_is_allowed(client):
    as_member(client)
    free = free_slots(client, 2, first="2026-11-30", last="2026-12-06")
    future = [s for s in free if s["start"] > "2026-12-03T19:24"]
    client.post("/api/bookings", json={"court": 2, "start": future[0]["start"]})
    mine = {m["start"]: m for m in client.get("/api/bookings/mine").json()}
    moved = client.patch(
        f"/api/bookings/{mine['2026-12-04T19:00']['id']}",
        json={"court": 2, "start": future[1]["start"]},
    )
    assert moved.status_code == 200


def test_move_or_cancel_too_late(client):
    as_member(client)
    mine = {m["start"]: m for m in client.get("/api/bookings/mine").json()}
    soon = mine["2026-12-03T20:00"]
    target = free_slots(client, 2)[0]["start"]
    late_move = client.patch(f"/api/bookings/{soon['id']}", json={"court": 2, "start": target})
    assert late_move.status_code == 409
    assert late_move.json()["code"] == "TOO_LATE"
    late_cancel = client.delete(f"/api/bookings/{soon['id']}")
    assert late_cancel.status_code == 409
    assert late_cancel.json()["code"] == "TOO_LATE"


def test_cancel_exactly_two_hours_boundary(client, monkeypatch):
    as_member(client)
    mine = {m["start"]: m for m in client.get("/api/bookings/mine").json()}
    booking = mine["2026-12-03T20:00"]
    from datetime import datetime

    monkeypatch.setattr(config, "now", lambda: datetime(2026, 12, 3, 18, 0))
    assert client.delete(f"/api/bookings/{booking['id']}").status_code == 200


def test_cancel_frees_the_slot(client):
    as_member(client)
    mine = {m["start"]: m for m in client.get("/api/bookings/mine").json()}
    booking = mine["2026-12-12T17:00"]
    assert client.delete(f"/api/bookings/{booking['id']}").status_code == 200
    assert booking["id"] not in [m["id"] for m in client.get("/api/bookings/mine").json()]
    again = client.post("/api/bookings", json={"court": 1, "start": "2026-12-12T17:00"})
    assert again.status_code == 201


def test_cannot_touch_someone_elses_booking(app, client):
    as_member(client)
    other = second_client(app, "marco")
    mine = client.get("/api/bookings/mine").json()[3]
    assert other.delete(f"/api/bookings/{mine['id']}").status_code == 403
    assert (
        other.patch(
            f"/api/bookings/{mine['id']}", json={"court": 2, "start": slot(WEEK, 10)}
        ).status_code
        == 403
    )
    assert other.delete("/api/bookings/99999").status_code == 404


def test_admin_can_cancel_any_even_close_to_start(app, client):
    as_member(client)
    soon = [m for m in client.get("/api/bookings/mine").json() if m["start"] == "2026-12-03T20:00"][
        0
    ]
    admin = second_client(app, "admin")
    assert admin.delete(f"/api/bookings/{soon['id']}").status_code == 200
