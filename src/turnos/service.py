import csv
import io
import re
from datetime import datetime, time, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from . import config
from .errors import ApiError
from .models import Block, Booking, Court, Member, Price, Session
from .security import hash_password, temp_password

SLOT_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def fmt(moment):
    return moment.strftime("%Y-%m-%dT%H:%M")


def parse_moment(text):
    if not isinstance(text, str) or not SLOT_PATTERN.match(text):
        raise ApiError(422, "VALIDATION", "Fecha u hora no válida.")
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M")
    except ValueError as exc:
        raise ApiError(422, "VALIDATION", "Fecha u hora no válida.") from exc


def parse_day(text):
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except (TypeError, ValueError) as exc:
        raise ApiError(422, "VALIDATION", "Fecha no válida.") from exc


def parse_slot(text):
    moment = parse_moment(text)
    if moment.minute != 0 or not config.OPEN_HOUR <= moment.hour <= config.LAST_HOUR:
        raise ApiError(422, "VALIDATION", "Solo hay tramos de una hora entre 08:00 y 23:00.")
    return moment


def week_bounds(moment):
    start = datetime.combine(moment.date() - timedelta(days=moment.weekday()), time())
    return start, start + timedelta(days=7)


def safe_cell(value):
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_START) else text


def get_court(db, court_id):
    court = db.get(Court, court_id) if isinstance(court_id, int) else None
    if court is None:
        raise ApiError(422, "VALIDATION", "Esa cancha no existe.")
    return court


def price_of(db, court_id, hour):
    price = db.get(Price, court_id)
    return price.night_cents if hour >= config.NIGHT_FROM else price.day_cents


def money(cents):
    return round(cents / 100, 2)


def blocked_by(db, court_id, start):
    return db.scalar(
        select(Block).where(
            Block.court_id == court_id, Block.start_at <= start, Block.end_at > start
        )
    )


def check_slot(db, member, court_id, start, ignore_id=None):
    get_court(db, court_id)
    if start <= config.now():
        raise ApiError(422, "PAST", "Ese horario ya pasó.")
    if blocked_by(db, court_id, start):
        raise ApiError(409, "SLOT_TAKEN", "Ese horario está bloqueado.")
    clash = select(Booking.id).where(Booking.court_id == court_id, Booking.start == start)
    if ignore_id is not None:
        clash = clash.where(Booking.id != ignore_id)
    if db.scalar(clash) is not None:
        raise ApiError(409, "SLOT_TAKEN", "Otra persona reservó ese horario.")
    db.execute(select(Member.id).where(Member.id == member.id).with_for_update())
    lower, upper = week_bounds(start)
    count = (
        select(func.count())
        .select_from(Booking)
        .where(Booking.member_id == member.id, Booking.start >= lower, Booking.start < upper)
    )
    if ignore_id is not None:
        count = count.where(Booking.id != ignore_id)
    if db.scalar(count) >= config.WEEKLY_LIMIT:
        raise ApiError(
            422, "WEEKLY_LIMIT", f"Ya tienes {config.WEEKLY_LIMIT} reservas esta semana."
        )


def booking_view(booking):
    return {
        "id": booking.id,
        "court": booking.court_id,
        "start": fmt(booking.start),
        "price": money(booking.price_cents),
    }


def create_booking(db, member, court_id, start_text):
    start = parse_slot(start_text)
    check_slot(db, member, court_id, start)
    booking = Booking(
        member_id=member.id,
        court_id=court_id,
        start=start,
        price_cents=price_of(db, court_id, start.hour),
    )
    db.add(booking)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(409, "SLOT_TAKEN", "Otra persona reservó ese horario.") from exc
    return booking_view(booking)


def own_booking(db, member, booking_id):
    booking = db.get(Booking, booking_id)
    if booking is None:
        raise ApiError(404, "NOT_FOUND", "No existe esa reserva.")
    if booking.member_id != member.id and member.role != "admin":
        raise ApiError(403, "FORBIDDEN", "Esa reserva no es tuya.")
    limit = timedelta(hours=config.CANCEL_MIN_HOURS)
    if member.role != "admin" and booking.start - config.now() < limit:
        raise ApiError(409, "TOO_LATE", "Faltan menos de 2 horas.")
    return booking


def move_booking(db, member, booking_id, court_id, start_text):
    booking = own_booking(db, member, booking_id)
    start = parse_slot(start_text)
    owner = db.get(Member, booking.member_id)
    check_slot(db, owner, court_id, start, ignore_id=booking.id)
    booking.court_id = court_id
    booking.start = start
    booking.price_cents = price_of(db, court_id, start.hour)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(409, "SLOT_TAKEN", "Otra persona reservó ese horario.") from exc
    return booking_view(booking)


def cancel_booking(db, member, booking_id):
    db.delete(own_booking(db, member, booking_id))


def my_bookings(db, member):
    rows = db.scalars(select(Booking).where(Booking.member_id == member.id).order_by(Booking.start))
    return [booking_view(b) for b in rows]


def availability(db, member, court_id, first, last):
    court = db.get(Court, court_id) if court_id else None
    if court is None:
        raise ApiError(422, "VALIDATION", "Esa cancha no existe.")
    first_day, last_day = parse_day(first), parse_day(last)
    if last_day < first_day or (last_day - first_day).days >= config.MAX_RANGE_DAYS:
        raise ApiError(422, "VALIDATION", "Rango de fechas no válido.")
    lower = datetime.combine(first_day, time())
    upper = datetime.combine(last_day + timedelta(days=1), time())
    booked = {
        b.start: b
        for b in db.scalars(
            select(Booking).where(
                Booking.court_id == court.id, Booking.start >= lower, Booking.start < upper
            )
        )
    }
    blocks = list(
        db.scalars(
            select(Block).where(
                Block.court_id == court.id, Block.start_at < upper, Block.end_at > lower
            )
        )
    )
    names = {}
    if member.role == "admin" and booked:
        ids = {b.member_id for b in booked.values()}
        names = {m.id: m.name for m in db.scalars(select(Member).where(Member.id.in_(ids)))}
    slots = []
    day = first_day
    while day <= last_day:
        for hour in range(config.OPEN_HOUR, config.LAST_HOUR + 1):
            start = datetime.combine(day, time(hour))
            slot = {
                "start": fmt(start),
                "end": fmt(start + timedelta(hours=1)),
                "price": money(price_of(db, court.id, hour)),
            }
            block = next((b for b in blocks if b.start_at <= start < b.end_at), None)
            booking = booked.get(start)
            if block:
                slot["state"] = "blocked"
                slot["label"] = block.reason
            elif booking:
                slot["state"] = "mine" if booking.member_id == member.id else "booked"
                if member.role == "admin":
                    slot["label"] = names.get(booking.member_id)
            else:
                slot["state"] = "free"
            slots.append(slot)
        day += timedelta(days=1)
    return {"slots": slots}


def admin_bookings(db):
    rows = db.execute(
        select(Booking, Member.name)
        .join(Member, Member.id == Booking.member_id)
        .order_by(Booking.start)
    )
    return [
        {
            "id": b.id,
            "member": b.member_id,
            "name": name,
            "court": b.court_id,
            "start": fmt(b.start),
            "price": money(b.price_cents),
        }
        for b, name in rows
    ]


def block_view(block):
    return {
        "id": block.id,
        "court": block.court_id,
        "from": fmt(block.start_at),
        "to": fmt(block.end_at),
        "reason": block.reason,
    }


def list_blocks(db):
    return [block_view(b) for b in db.scalars(select(Block).order_by(Block.start_at))]


def create_block(db, court_id, from_text, to_text, reason):
    get_court(db, court_id)
    start, end = parse_moment(from_text), parse_moment(to_text)
    reason = " ".join((reason or "").split())
    if not reason or len(reason) > 120:
        raise ApiError(422, "VALIDATION", "El motivo es obligatorio (máximo 120 caracteres).")
    if end <= start or (end - start).days > 60:
        raise ApiError(422, "VALIDATION", "El rango del bloqueo no es válido.")
    clash = db.scalar(
        select(func.count())
        .select_from(Booking)
        .where(Booking.court_id == court_id, Booking.start >= start, Booking.start < end)
    )
    if clash:
        raise ApiError(
            409, "BLOCK_OVERLAP", f"Hay {clash} reservas en ese rango. Cancélalas primero."
        )
    block = Block(court_id=court_id, start_at=start, end_at=end, reason=reason)
    db.add(block)
    db.flush()
    return block_view(block)


def delete_block(db, block_id):
    block = db.get(Block, block_id)
    if block is None:
        raise ApiError(404, "NOT_FOUND", "No existe ese bloqueo.")
    db.delete(block)


def member_view(member):
    return {
        "id": member.id,
        "name": member.name,
        "email": member.email,
        "blocked": member.blocked,
        "active": member.active,
    }


def list_members(db):
    rows = db.scalars(
        select(Member).where(Member.role == "member", Member.active.is_(True)).order_by(Member.id)
    )
    return [member_view(m) for m in rows]


def create_member(db, name, email):
    name = " ".join((name or "").split())
    email = (email or "").strip().lower()
    if not name or len(name) > 80 or name.startswith(FORMULA_START):
        raise ApiError(422, "VALIDATION", "Nombre no válido.")
    if not EMAIL_PATTERN.match(email) or len(email) > 120:
        raise ApiError(422, "VALIDATION", "Correo no válido.")
    if db.scalar(select(Member.id).where(Member.email == email)) is not None:
        raise ApiError(409, "EMAIL_TAKEN", "Ya existe un socio con ese correo.")
    password = temp_password()
    member = Member(name=name, email=email, password_hash=hash_password(password), role="member")
    db.add(member)
    db.flush()
    return {**member_view(member), "temp_password": password}


def update_member(db, member_id, blocked=None, reset=False, active=None):
    member = db.get(Member, member_id)
    if member is None or member.role != "member":
        raise ApiError(404, "NOT_FOUND", "No existe ese socio.")
    result = {}
    if blocked is not None:
        member.blocked = blocked
        if blocked:
            db.execute(delete(Session).where(Session.member_id == member.id))
    if reset:
        password = temp_password()
        member.password_hash = hash_password(password)
        result["temp_password"] = password
        db.execute(delete(Session).where(Session.member_id == member.id))
    if active is False:
        member.active = False
        db.execute(
            delete(Booking).where(Booking.member_id == member.id, Booking.start > config.now())
        )
        db.execute(delete(Session).where(Session.member_id == member.id))
    db.flush()
    return {**member_view(member), **result}


def list_prices(db):
    rows = db.scalars(select(Price).order_by(Price.court_id))
    return [
        {"court": p.court_id, "day": money(p.day_cents), "night": money(p.night_cents)}
        for p in rows
    ]


def set_prices(db, items):
    if not isinstance(items, list) or not items:
        raise ApiError(422, "VALIDATION", "Faltan los precios.")
    for item in items:
        court_id = item.get("court") if isinstance(item, dict) else None
        price = db.get(Price, court_id) if isinstance(court_id, int) else None
        if price is None:
            raise ApiError(422, "VALIDATION", "Esa cancha no existe.")
        values = []
        for key in ("day", "night"):
            value = item.get(key)
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise ApiError(422, "VALIDATION", "Los precios deben ser números.")
            if not 0 <= value <= 10000:
                raise ApiError(422, "VALIDATION", "Precio fuera de rango (0 a 10 000).")
            values.append(round(value * 100))
        price.day_cents, price.night_cents = values
    db.flush()
    return list_prices(db)


def report_csv(db, first, last):
    lower_day = parse_day(first) if first else week_bounds(config.now())[0].date()
    upper_day = parse_day(last) if last else lower_day + timedelta(days=6)
    if upper_day < lower_day or (upper_day - lower_day).days >= config.MAX_RANGE_DAYS:
        raise ApiError(422, "VALIDATION", "Rango de fechas no válido.")
    lower = datetime.combine(lower_day, time())
    upper = datetime.combine(upper_day + timedelta(days=1), time())
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(("court", "date", "hour", "state", "member", "price"))
    rows = db.execute(
        select(Booking, Member.name)
        .join(Member, Member.id == Booking.member_id)
        .where(Booking.start >= lower, Booking.start < upper)
    ).all()
    entries = [
        (b.court_id, b.start, "booked", name, f"{money(b.price_cents):.2f}") for b, name in rows
    ]
    for block in db.scalars(select(Block).where(Block.start_at < upper, Block.end_at > lower)):
        cursor = max(block.start_at, lower)
        while cursor < min(block.end_at, upper):
            entries.append((block.court_id, cursor, "blocked", block.reason, ""))
            cursor += timedelta(hours=1)
    for court, start, state, who, price in sorted(entries, key=lambda e: (e[0], e[1])):
        writer.writerow(
            (
                court,
                start.strftime("%Y-%m-%d"),
                start.strftime("%H:%M"),
                state,
                safe_cell(who),
                price,
            )
        )
    return ("﻿" + buffer.getvalue()).encode("utf-8")
