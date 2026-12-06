import os
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

LIMA = timezone(timedelta(hours=-5))
OPEN_HOUR = 8
LAST_HOUR = 22
NIGHT_FROM = 18
WEEKLY_LIMIT = 3
CANCEL_MIN_HOURS = 2
SESSION_HOURS = 8
LOCK_MINUTES = 15
LOCK_EMAIL_TRIES = 5
LOCK_IP_TRIES = 20
MAX_RANGE_DAYS = 31
COOKIE = "turnos_session"
DEMO_PASSWORD = os.environ.get("TURNOS_DEMO_PASSWORD", "demo1234")


def now():
    fixed = os.environ.get("TURNOS_NOW")
    if fixed:
        return datetime.fromisoformat(fixed).replace(second=0, microsecond=0)
    return datetime.now(UTC).astimezone(LIMA).replace(tzinfo=None, second=0, microsecond=0)


def database_url():
    explicit = os.environ.get("TURNOS_DATABASE_URL")
    if explicit:
        return explicit
    path = Path("data/turnos.db")
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{path.as_posix()}"


def reset_hours():
    raw = os.environ.get("TURNOS_RESET_HOURS")
    return float(raw) if raw else 0.0
