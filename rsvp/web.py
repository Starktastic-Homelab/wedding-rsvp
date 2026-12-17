"""The public site: /r/<token> only. Every other path, and any unknown token, gets the same 404."""

from __future__ import annotations

from datetime import UTC, datetime
from importlib import resources

from jinja2 import Environment, PackageLoader, select_autoescape
from psycopg_pool import ConnectionPool
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import db, i18n, tokens
from .config import LANGUAGES, Settings

MAX_NOTE = 200
MAX_MESSAGE = 500
MAX_FORM_BYTES = 64 * 1024

templates = Environment(loader=PackageLoader("rsvp", "templates"), autoescape=select_autoescape(), auto_reload=False)

# No external resources, no inline script or style; the token in the path must never leave in a Referer.
SECURITY_HEADERS = {
    "content-security-policy": "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
    "base-uri 'none'; frame-ancestors 'none'",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "x-robots-tag": "noindex, nofollow",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
}


class SecurityHeaders:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k.encode(), v.encode()) for k, v in SECURITY_HEADERS.items()]
                if not path.startswith("/static/"):
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = list(message.get("headers", [])) + headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


def render(name: str, status: int = 200, **ctx) -> HTMLResponse:
    return HTMLResponse(templates.get_template(name).render(**ctx), status_code=status)


def not_found_response() -> HTMLResponse:
    return render("notfound.html", status=404)


async def not_found(request: Request, exc: Exception) -> Response:
    return not_found_response()


def _now() -> datetime:
    return datetime.now(UTC)


def parse_answers(form, hh: db.Household, settings: Settings) -> tuple[dict[str, db.Person], str | None, str | None]:
    """Returns (answers, message, error key). Named guests must answer; plus-one places may stay empty."""
    answers: dict[str, db.Person] = {}
    error = None
    meal_ids = {m.id for m in settings.meals}
    for p in hh.people:
        choice = (form.get(f"{p.key}_coming") or "").strip()
        meal = (form.get(f"{p.key}_meal") or "").strip() or None
        note = (form.get(f"{p.key}_diet") or "").strip() or None
        if choice not in ("yes", "no", ""):
            choice = ""
        attending = {"yes": True, "no": False}.get(choice)
        if attending is None and p.name is not None:
            error = error or "error_answer"
        if not attending:
            meal, note = None, None
        elif meal_ids and meal not in meal_ids:
            error = error or "error_meal"
            meal = None
        elif not meal_ids:
            meal = None
        if note and len(note) > MAX_NOTE:
            error = error or "error_long"
        answers[p.key] = db.Person(p.key, p.name, attending, meal, note)
    message = (form.get("message") or "").strip() or None
    if message and len(message) > MAX_MESSAGE:
        error = error or "error_long"
    return answers, message, error


def create_public_app(settings: Settings, pool: ConnectionPool | None) -> Starlette:
    def load(token: str) -> db.Household | None:
        with pool.connection() as conn:
            return db.household_by_token(conn, token)

    def save(hh: db.Household, answers: dict[str, db.Person], message: str | None) -> None:
        with pool.connection() as conn:
            db.save_answers(conn, hh, answers, message)

    def page(request: Request, token: str, hh: db.Household, lang: str, **extra) -> HTMLResponse:
        people = extra.pop("people", hh.people)
        return render(
            "form.html",
            status=extra.pop("status", 200),
            t=i18n.strings(lang),
            lang=lang,
            languages=[(code, i18n.strings(code)["lang_name"]) for code in LANGUAGES],
            token=token,
            hh=hh,
            people=people,
            message=extra.pop("message", hh.message),
            meals=[(m.id, m.label(lang)) for m in settings.meals],
            couple=settings.couple.get(lang) or settings.couple.get("en", ""),
            when=settings.when.get(lang) or settings.when.get("en", ""),
            deadline=i18n.format_deadline(settings.deadline),
            closed=settings.closed(_now()),
            form_key=tokens.form_key(settings.secret, token),
            max_note=MAX_NOTE,
            max_message=MAX_MESSAGE,
            **extra,
        )

    async def household(request: Request) -> Response:
        token = request.path_params["token"]
        if not tokens.well_formed(token):
            return not_found_response()
        hh = await run_in_threadpool(load, token)
        if hh is None:
            return not_found_response()
        lang = i18n.pick_language(request.query_params.get("lang"), hh.language)
        if request.method == "GET":
            return page(request, token, hh, lang, saved=request.query_params.get("saved") == "1")

        length = request.headers.get("content-length", "")
        if not length.isdigit() or int(length) > MAX_FORM_BYTES:
            return PlainTextResponse("Too large", status_code=413)
        form = await request.form(max_files=0, max_fields=200)
        lang = i18n.pick_language(form.get("lang"), lang)
        if settings.closed(_now()):
            return page(request, token, hh, lang, status=403)
        if not tokens.form_key_ok(settings.secret, token, form.get("form_key", "")):
            return page(request, token, hh, lang, status=400, error="error_stale")
        answers, message, error = parse_answers(form, hh, settings)
        if error:
            return page(
                request, token, hh, lang, status=400, error=error, people=list(answers.values()), message=message
            )
        await run_in_threadpool(save, hh, answers, message)
        return RedirectResponse(f"/r/{token}?lang={lang}&saved=1", status_code=303)

    async def healthz(request: Request) -> Response:
        return PlainTextResponse("ok")

    async def readyz(request: Request) -> Response:
        def check() -> None:
            with pool.connection(timeout=5) as conn:
                conn.execute("SELECT 1")

        try:
            await run_in_threadpool(check)
        except Exception:
            return PlainTextResponse("database unavailable", status_code=503)
        return PlainTextResponse("ok")

    static_dir = str(resources.files("rsvp").joinpath("static"))
    return Starlette(
        routes=[
            Route("/r/{token}", household, methods=["GET", "POST"]),
            Route("/healthz", healthz),
            Route("/readyz", readyz),
            Mount("/static", StaticFiles(directory=static_dir), name="static"),
        ],
        middleware=[Middleware(SecurityHeaders)],
        exception_handlers={404: not_found, 405: not_found, HTTPException: not_found},
    )
