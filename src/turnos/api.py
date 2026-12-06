import asyncio
import functools
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from . import config, security, service
from .db import create_schema, drop_schema, make_engine, make_factory
from .errors import ApiError
from .models import Court
from .seed import is_seeded, seed

WEB = Path(__file__).parent / "web"
CSP = (
    "default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src https://fonts.gstatic.com; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self'"
)
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


class LoginBody(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class BookingBody(BaseModel):
    court: int
    start: str = Field(max_length=20)


class BlockBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    court: int
    start_at: str = Field(alias="from", max_length=20)
    end_at: str = Field(alias="to", max_length=20)
    reason: str = Field(max_length=300)


class MemberBody(BaseModel):
    name: str = Field(max_length=200)
    email: str = Field(max_length=200)


class MemberPatch(BaseModel):
    id: int
    blocked: bool | None = None
    reset: bool = False
    active: bool | None = None


def committing(handler):
    @functools.wraps(handler)
    def wrapper(*args, **kwargs):
        result = handler(*args, **kwargs)
        kwargs["db"].commit()
        return result

    return wrapper


def reseed(engine, factory):
    drop_schema(engine)
    create_schema(engine)
    with factory() as db:
        seed(db)
        db.commit()


def create_app(database_url=None):
    engine = make_engine(database_url or config.database_url())
    factory = make_factory(engine)
    create_schema(engine)
    with factory() as db:
        if not is_seeded(db):
            seed(db)
            db.commit()

    @asynccontextmanager
    async def lifespan(app):
        hours = config.reset_hours()
        task = None
        if hours > 0:

            async def loop():
                while True:
                    await asyncio.sleep(hours * 3600)
                    await asyncio.to_thread(reseed, engine, factory)

            task = asyncio.create_task(loop())
        yield
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        engine.dispose()

    app = FastAPI(title="Turnos", version="0.1.0", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.engine = engine
    app.state.factory = factory

    def get_db():
        db = factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def current(request: Request, db=Depends(get_db)):
        return security.member_for_token(db, request.cookies.get(config.COOKIE))

    def admin(member=Depends(current)):
        if member.role != "admin":
            raise ApiError(403, "FORBIDDEN", "Tu cuenta no tiene permiso para esto.")
        return member

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method in UNSAFE:
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc != request.headers.get("host"):
                return JSONResponse(
                    {"code": "FORBIDDEN", "message": "Origen no permitido."}, status_code=403
                )
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse(
                    {"code": "FORBIDDEN", "message": "Origen no permitido."}, status_code=403
                )
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return JSONResponse({"code": exc.code, "message": exc.message}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(
            {"code": "VALIDATION", "message": "Los datos enviados no son válidos."},
            status_code=422,
        )

    def user_view(member):
        return {"id": member.id, "name": member.name, "role": member.role}

    @app.get("/api/health")
    def health():
        return {"status": "ok", "now": service.fmt(config.now())}

    @app.post("/api/auth/login")
    @committing
    def login(body: LoginBody, request: Request, response: Response, db=Depends(get_db)):
        ip = request.client.host if request.client else "unknown"
        member, token = security.login(db, body.email, body.password, ip)
        response.set_cookie(
            config.COOKIE,
            token,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
            max_age=config.SESSION_HOURS * 3600,
            path="/",
        )
        return {"user": user_view(member)}

    @app.post("/api/auth/logout")
    @committing
    def logout(request: Request, response: Response, db=Depends(get_db)):
        security.logout(db, request.cookies.get(config.COOKIE))
        response.delete_cookie(config.COOKIE, path="/")
        return {}

    @app.get("/api/me")
    def me(member=Depends(current)):
        return {"user": user_view(member)}

    @app.get("/api/courts")
    def courts(member=Depends(current), db=Depends(get_db)):
        return [{"id": c.id, "name": c.name} for c in db.scalars(select(Court).order_by(Court.id))]

    @app.get("/api/availability")
    def availability(
        court: int = 0,
        date_from: str = Query("", alias="from"),
        date_to: str = Query("", alias="to"),
        member=Depends(current),
        db=Depends(get_db),
    ):
        return service.availability(db, member, court, date_from, date_to)

    @app.post("/api/bookings", status_code=201)
    @committing
    def book(body: BookingBody, member=Depends(current), db=Depends(get_db)):
        return service.create_booking(db, member, body.court, body.start)

    @app.get("/api/bookings/mine")
    def mine(member=Depends(current), db=Depends(get_db)):
        return service.my_bookings(db, member)

    @app.patch("/api/bookings/{booking_id}")
    @committing
    def move(booking_id: int, body: BookingBody, member=Depends(current), db=Depends(get_db)):
        return service.move_booking(db, member, booking_id, body.court, body.start)

    @app.delete("/api/bookings/{booking_id}")
    @committing
    def cancel(booking_id: int, member=Depends(current), db=Depends(get_db)):
        service.cancel_booking(db, member, booking_id)
        return {}

    @app.get("/api/admin/bookings")
    def admin_bookings(member=Depends(admin), db=Depends(get_db)):
        return service.admin_bookings(db)

    @app.get("/api/admin/blocks")
    def blocks(member=Depends(admin), db=Depends(get_db)):
        return service.list_blocks(db)

    @app.post("/api/admin/blocks", status_code=201)
    @committing
    def add_block(body: BlockBody, member=Depends(admin), db=Depends(get_db)):
        return service.create_block(db, body.court, body.start_at, body.end_at, body.reason)

    @app.delete("/api/admin/blocks/{block_id}")
    @committing
    def remove_block(block_id: int, member=Depends(admin), db=Depends(get_db)):
        service.delete_block(db, block_id)
        return {}

    @app.get("/api/admin/members")
    def members(member=Depends(admin), db=Depends(get_db)):
        return service.list_members(db)

    @app.post("/api/admin/members", status_code=201)
    @committing
    def add_member(body: MemberBody, member=Depends(admin), db=Depends(get_db)):
        return service.create_member(db, body.name, body.email)

    @app.patch("/api/admin/members")
    @committing
    def patch_member(body: MemberPatch, member=Depends(admin), db=Depends(get_db)):
        return service.update_member(db, body.id, body.blocked, body.reset, body.active)

    @app.get("/api/admin/prices")
    def prices(member=Depends(admin), db=Depends(get_db)):
        return service.list_prices(db)

    @app.put("/api/admin/prices")
    @committing
    def put_prices(body: list[dict], member=Depends(admin), db=Depends(get_db)):
        return service.set_prices(db, body)

    @app.get("/api/admin/report.csv")
    def report(
        date_from: str = Query("", alias="from"),
        date_to: str = Query("", alias="to"),
        member=Depends(admin),
        db=Depends(get_db),
    ):
        data = service.report_csv(db, date_from or None, date_to or None)
        return Response(
            data,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="ocupacion.csv"'},
        )

    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app
