import hashlib
import hmac
import secrets
from datetime import timedelta

from sqlalchemy import delete, func, select

from . import config
from .errors import ApiError
from .models import LoginAttempt, Member, Session

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
DUMMY = None


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        calc = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(digest) // 2,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(calc.hex(), digest)


def dummy_hash():
    global DUMMY
    if DUMMY is None:
        DUMMY = hash_password("no-such-user")
    return DUMMY


def token_digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def temp_password():
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(10))


def failures(db, key):
    since = config.now() - timedelta(minutes=config.LOCK_MINUTES)
    return db.scalar(
        select(func.count())
        .select_from(LoginAttempt)
        .where(LoginAttempt.key == key, LoginAttempt.at >= since)
    )


def login(db, email, password, ip):
    email = (email or "").strip().lower()
    email_key, ip_key = f"e:{email}", f"i:{ip}"
    if failures(db, email_key) >= config.LOCK_EMAIL_TRIES or failures(db, ip_key) >= (
        config.LOCK_IP_TRIES
    ):
        raise ApiError(429, "TOO_MANY", "Demasiados intentos. Espera 15 minutos.")
    member = db.scalar(select(Member).where(Member.email == email))
    valid = verify_password(password or "", member.password_hash if member else dummy_hash())
    if not member or not member.active or not valid:
        db.add(LoginAttempt(key=email_key, at=config.now()))
        db.add(LoginAttempt(key=ip_key, at=config.now()))
        db.commit()
        raise ApiError(401, "BAD_CREDENTIALS", "Correo o contraseña incorrectos.")
    if member.blocked:
        raise ApiError(403, "BLOCKED", "Tu cuenta está bloqueada.")
    db.execute(delete(LoginAttempt).where(LoginAttempt.key == email_key))
    token = secrets.token_urlsafe(32)
    db.add(
        Session(
            token_hash=token_digest(token),
            member_id=member.id,
            expires_at=config.now() + timedelta(hours=config.SESSION_HOURS),
        )
    )
    db.execute(delete(Session).where(Session.expires_at < config.now()))
    db.execute(delete(LoginAttempt).where(LoginAttempt.at < config.now() - timedelta(hours=1)))
    return member, token


def member_for_token(db, token):
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "Falta iniciar sesión.")
    session = db.get(Session, token_digest(token))
    if session is None or session.expires_at < config.now():
        raise ApiError(401, "EXPIRED", "Tu sesión caducó.")
    member = db.get(Member, session.member_id)
    if member is None or not member.active:
        raise ApiError(401, "EXPIRED", "Tu sesión caducó.")
    if member.blocked:
        raise ApiError(403, "BLOCKED", "Tu cuenta está bloqueada.")
    return member


def logout(db, token):
    if token:
        db.execute(delete(Session).where(Session.token_hash == token_digest(token)))
