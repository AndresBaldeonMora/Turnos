from datetime import datetime, time, timedelta

from sqlalchemy import select

from . import config
from .models import Block, Booking, Court, Member, Price
from .security import hash_password

MEMBERS = (
    ("Lucía Paredes", "lucia@tulipanes.test", False),
    ("Marco Huamán", "marco@tulipanes.test", False),
    ("Rosa Delgado", "rosa@tulipanes.test", False),
    ("Iván Salas", "ivan@tulipanes.test", True),
    ("Camila Rojas", "camila@tulipanes.test", False),
)
FIRST = ("Andrea", "Bruno", "Carmen", "Daniel", "Elena", "Felipe", "Gabriela", "Héctor", "Irene")
LAST = ("Quispe", "Flores", "Mamani", "Vargas", "Castillo", "Rivera", "Mendoza", "Chávez")
FILLERS = 36
DAY_CENTS = 7000
NIGHT_CENTS = 9000
NO_LOGIN = "!"


def monday_of(day):
    return day - timedelta(days=day.weekday())


def price_for(hour):
    return NIGHT_CENTS if hour >= config.NIGHT_FROM else DAY_CENTS


def filler_members():
    out = []
    for i in range(FILLERS):
        first, last = FIRST[i % len(FIRST)], LAST[(i * 3 + i // len(FIRST)) % len(LAST)]
        email = f"{first}.{last}.{i}@tulipanes.test".lower()
        out.append(
            Member(name=f"{first} {last}", email=email, password_hash=NO_LOGIN, role="member")
        )
    return out


def seed(db):
    today = config.now()
    base = monday_of(today.date())
    named = [
        Member(
            name=name,
            email=email,
            password_hash=hash_password(config.DEMO_PASSWORD),
            role="member",
            blocked=blocked,
        )
        for name, email, blocked in MEMBERS
    ]
    admin = Member(
        name="Administración",
        email="admin@tulipanes.test",
        password_hash=hash_password(config.DEMO_PASSWORD),
        role="admin",
    )
    fillers = filler_members()
    db.add_all([*named, admin, *fillers])
    courts = [Court(name=f"Cancha {n}") for n in (1, 2, 3)]
    db.add_all(courts)
    db.flush()
    for court in courts:
        db.add(Price(court_id=court.id, day_cents=DAY_CENTS, night_cents=NIGHT_CENTS))
    lucia = named[0]
    pool = [named[1], named[2], named[4], *fillers]
    taken = {}
    load = {}

    def put(member, court, day, hour):
        start = datetime.combine(day, time(hour))
        taken[(court.id, start)] = Booking(
            member_id=member.id,
            court_id=court.id,
            start=start,
            price_cents=price_for(hour),
        )

    turn = 0
    for offset in (-7, 0, 7, 14):
        week = base + timedelta(days=offset)
        for court in courts:
            for n in range(7):
                day = week + timedelta(days=n)
                for hour in range(config.OPEN_HOUR, config.LAST_HOUR + 1):
                    k = (n * 7 + hour * 3 + court.id * 5) % 11
                    peak = hour >= 18 and n in (1, 3)
                    busy = k != 0 if peak else (k < 4 if hour >= 18 else k < 2)
                    if not busy:
                        continue
                    for step in range(len(pool)):
                        member = pool[(turn + step) % len(pool)]
                        used = load.get((member.id, offset), 0)
                        if used < config.WEEKLY_LIMIT:
                            load[(member.id, offset)] = used + 1
                            turn = (turn + step + 1) % len(pool)
                            put(member, court, day, hour)
                            break

    def own(court_number, day, hour):
        court = courts[court_number - 1]
        taken.pop((court.id, datetime.combine(day, time(hour))), None)
        put(lucia, court, day, hour)

    own(1, base + timedelta(days=3), 20)
    own(1, base + timedelta(days=4), 19)
    own(1, base + timedelta(days=8), 20)
    own(1, base + timedelta(days=12), 17)
    own(2, base - timedelta(days=3), 20)
    saturday = base + timedelta(days=12)
    for hour in range(8, 12):
        taken.pop((courts[2].id, datetime.combine(saturday, time(hour))), None)
    db.add(
        Block(
            court_id=courts[2].id,
            start_at=datetime.combine(saturday, time(8)),
            end_at=datetime.combine(saturday, time(12)),
            reason="Mantenimiento de césped – Cancha 3",
        )
    )
    db.add_all(taken.values())
    db.flush()


def is_seeded(db):
    return db.scalar(select(Member.id).limit(1)) is not None
