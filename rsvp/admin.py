"""Admin pages on their own port: reachable only through the internal route behind the admin gate (ADR 0014)."""

from __future__ import annotations

from datetime import UTC, datetime
from importlib import resources
from urllib.parse import urlsplit

from psycopg_pool import ConnectionPool
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from . import csvio, db
from .web import SecurityHeaders, render

MAX_UPLOAD_BYTES = 1024 * 1024


class SameOriginPosts:
    """The admin gate is a cookie session, so refuse POSTs that a browser marks as cross-site."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in ("GET", "HEAD"):
            headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
            site = headers.get("sec-fetch-site")
            origin = headers.get("origin")
            host = headers.get("host", "")
            if (site and site not in ("same-origin", "none")) or (origin and urlsplit(origin).netloc != host):
                await PlainTextResponse("Cross-site request refused", status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def _attachment(data: bytes, name: str) -> Response:
    return Response(
        data, media_type="text/csv; charset=utf-8", headers={"content-disposition": f'attachment; filename="{name}"'}
    )


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M")


def summary(conn) -> dict:
    households = conn.execute(
        "SELECT h.id, h.display_name, h.language, h.answered_at, h.message, "
        "count(g.id) AS guests, count(g.id) FILTER (WHERE g.attending) AS coming, "
        "count(g.id) FILTER (WHERE g.attending IS FALSE) AS declined, "
        "(SELECT count(*) FROM plus_one p WHERE p.household_id = h.id) AS plus_slots, "
        "(SELECT count(*) FROM plus_one p WHERE p.household_id = h.id AND p.attending) AS plus_coming "
        "FROM household h LEFT JOIN guest g ON g.household_id = h.id "
        "GROUP BY h.id ORDER BY h.display_name"
    ).fetchall()
    meals = conn.execute(
        "SELECT meal, count(*) AS n FROM ("
        " SELECT meal FROM guest WHERE attending UNION ALL SELECT meal FROM plus_one WHERE attending"
        ") m GROUP BY meal ORDER BY n DESC"
    ).fetchall()
    totals = {
        "households": len(households),
        "answered": sum(1 for h in households if h["answered_at"]),
        "guests": sum(h["guests"] for h in households),
        "coming": sum(h["coming"] + h["plus_coming"] for h in households),
        "declined": sum(h["declined"] for h in households),
    }
    totals["pending"] = totals["guests"] - sum(h["coming"] + h["declined"] for h in households)
    return {"households": households, "meals": meals, "totals": totals}


def create_admin_app(settings, pool: ConnectionPool) -> Starlette:
    def with_conn(fn, *args):
        with pool.connection() as conn:
            return fn(conn, *args)

    def page(name: str, status: int = 200, **ctx) -> Response:
        return render(name, status=status, **ctx)

    async def index(request: Request) -> Response:
        data = await run_in_threadpool(with_conn, summary)
        labels = {m.id: m.label("en") for m in settings.meals}
        return page("admin/index.html", **data, meal_labels=labels, deadline=settings.deadline)

    async def import_csv(request: Request) -> Response:
        length = request.headers.get("content-length", "")
        if not length.isdigit() or int(length) > MAX_UPLOAD_BYTES:
            return page(
                "admin/message.html", status=413, title="Import", lines=["The file is too large (1 MB at most)."]
            )
        form = await request.form(max_files=1, max_fields=10)
        upload = form.get("file")
        if upload is None or isinstance(upload, str):
            return page("admin/message.html", status=400, title="Import", lines=["Choose a CSV file."])
        try:
            planned = csvio.parse_import(await upload.read())
        except csvio.ImportError_ as exc:
            return page("admin/message.html", status=400, title="Import refused, nothing changed", lines=exc.problems)
        result = await run_in_threadpool(with_conn, csvio.apply_import, planned)
        if result.created:
            # The only time these links exist in readable form: the file goes straight to the browser.
            return _attachment(csvio.links_csv(settings, result.created), f"rsvp-links-{_stamp()}.csv")
        return page(
            "admin/message.html",
            title="Import done",
            lines=[f"No new households; {result.updated} existing households updated. Their links are unchanged."],
        )

    async def reissue(request: Request) -> Response:
        try:
            hid = int(request.path_params["id"])
        except ValueError:
            return PlainTextResponse("Not found", status_code=404)

        def run(conn):
            with conn.transaction():
                row = conn.execute("SELECT display_name FROM household WHERE id = %s", (hid,)).fetchone()
                return (row["display_name"], db.set_token(conn, hid)) if row else None

        done = await run_in_threadpool(with_conn, run)
        if done is None:
            return PlainTextResponse("Not found", status_code=404)
        name, token = done
        return page(
            "admin/message.html",
            title=f"New link for {name}",
            lines=["The old link no longer works. Send this one now; it is not shown again:"],
            link=f"{settings.public_base_url}/r/{token}",
        )

    async def export_guests(request: Request) -> Response:
        data = await run_in_threadpool(with_conn, csvio.export_guests_csv, settings)
        return _attachment(data, f"rsvp-guests-{_stamp()}.csv")

    async def export_plus_ones(request: Request) -> Response:
        data = await run_in_threadpool(with_conn, csvio.export_plus_ones_csv, settings)
        return _attachment(data, f"rsvp-plus-ones-{_stamp()}.csv")

    async def purge(request: Request) -> Response:
        form = await request.form(max_files=0, max_fields=5)
        if form.get("confirm") != "purge":
            return page("admin/message.html", status=400, title="Not purged", lines=["Type purge to confirm."])
        n = await run_in_threadpool(with_conn, db.purge_health)
        return page("admin/message.html", title="Dietary notes deleted", lines=[f"{n} notes blanked."])

    static_dir = str(resources.files("rsvp").joinpath("static"))
    return Starlette(
        routes=[
            Route("/", index),
            Route("/import", import_csv, methods=["POST"]),
            Route("/households/{id}/reissue", reissue, methods=["POST"]),
            Route("/export/guests.csv", export_guests),
            Route("/export/plus-ones.csv", export_plus_ones),
            Route("/purge-health", purge, methods=["POST"]),
            Mount("/static", StaticFiles(directory=static_dir), name="static"),
        ],
        middleware=[Middleware(SecurityHeaders), Middleware(SameOriginPosts)],
    )
