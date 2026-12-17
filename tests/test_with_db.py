"""End-to-end tests against PostgreSQL (CI runs a postgres service container)."""

from __future__ import annotations

import csv
import io
import re

from starlette.testclient import TestClient

from rsvp import csvio, db
from rsvp.admin import create_admin_app
from rsvp.web import create_public_app

from .conftest import make_settings, needs_db

pytestmark = needs_db

GUESTS = (
    "household,sheet_row,name,language,plus_ones\n"
    "Ivanov family,3,Анна,ru,1\n"
    "Ivanov family,4,Пётр,ru,1\n"
    "Cohen,7,דנה,he,0\n"
)


def admin_client(settings, pool) -> TestClient:
    return TestClient(create_admin_app(settings, pool), base_url="http://wedding-admin.test")


def import_guests(admin: TestClient, text: str = GUESTS):
    return admin.post("/import", files={"file": ("guests.csv", ("﻿" + text).encode(), "text/csv")})


def links(response) -> dict[str, str]:
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    return {r["household"]: r["link"].rsplit("/", 1)[1] for r in rows}


def form_key(page: str) -> str:
    return re.search(r'name="form_key" value="([0-9a-f]+)"', page).group(1)


def guest_ids(pool) -> dict[int, int]:
    with pool.connection() as conn:
        return {r["sheet_row"]: r["id"] for r in conn.execute("SELECT id, sheet_row FROM guest")}


def test_migrations_run_once(clean):
    with clean.connection() as conn:
        assert db.migrate(conn) == []


def test_import_returns_links_once_and_keeps_them_on_reimport(clean, settings):
    admin = admin_client(settings, clean)
    first = import_guests(admin)
    assert first.status_code == 200 and first.headers["content-type"].startswith("text/csv")
    assert "attachment" in first.headers["content-disposition"]
    tokens1 = links(first)
    assert set(tokens1) == {"Ivanov family", "Cohen"}

    again = import_guests(admin, GUESTS + "Cohen,8,אבי,he,0\n")
    assert again.status_code == 200 and "No new households" in again.text
    public = TestClient(create_public_app(settings, clean))
    page = public.get(f"/r/{tokens1['Cohen']}")
    assert page.status_code == 200 and "אבי" in page.text  # same link, new guest added


def test_bad_import_changes_nothing(clean, settings):
    admin = admin_client(settings, clean)
    r = import_guests(admin, "household,sheet_row,name,language,plus_ones\nA,1,x,ru,0\nB,1,y,ru,0\n")
    assert r.status_code == 400 and "nothing changed" in r.text
    with clean.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM household").fetchone()["n"] == 0


def test_guest_answers_and_changes_them(clean, settings):
    tok = links(import_guests(admin_client(settings, clean)))["Ivanov family"]
    public = TestClient(create_public_app(settings, clean), follow_redirects=False)
    page = public.get(f"/r/{tok}")
    assert page.status_code == 200
    assert 'lang="ru"' in page.text and "Анна" in page.text and "Мясо" in page.text  # household language
    assert 'dir="rtl"' in public.get(f"/r/{tok}?lang=he").text

    ids = guest_ids(clean)
    g3, g4 = f"g{ids[3]}", f"g{ids[4]}"
    data = {
        "form_key": form_key(page.text),
        "lang": "ru",
        f"{g3}_coming": "yes",
        f"{g3}_meal": "fish",
        f"{g3}_diet": "без орехов",
        f"{g4}_coming": "no",
        "p1_coming": "yes",
        "p1_meal": "veg",
        "message": "Ура!",
    }
    r = public.post(f"/r/{tok}", data=data)
    assert r.status_code == 303 and r.headers["location"] == f"/r/{tok}?lang=ru&saved=1"
    saved = public.get(r.headers["location"])
    assert "Спасибо" in saved.text and "без орехов" in saved.text

    data[f"{g4}_coming"] = "yes"
    data[f"{g4}_meal"] = "meat"
    assert public.post(f"/r/{tok}", data=data).status_code == 303

    export = admin_client(settings, clean).get("/export/guests.csv")
    assert export.content.startswith(b"\xef\xbb\xbf")
    rows = {r["sheet_row"]: r for r in csv.DictReader(io.StringIO(export.content.decode("utf-8-sig")))}
    assert rows["3"]["coming"] == "1" and rows["3"]["food"] == "Рыба; без орехов"
    assert rows["4"]["coming"] == "1" and rows["4"]["food"] == "Мясо"
    assert rows["7"]["coming"] == "" and rows["7"]["food"] == ""
    plus = admin_client(settings, clean).get("/export/plus-ones.csv").content.decode("utf-8-sig")
    assert "Ivanov family,1,1,Вегетарианское" in plus

    index = admin_client(settings, clean).get("/")
    assert index.status_code == 200 and "1 of 2 households answered" in index.text


def test_missing_answers_and_stale_forms_are_refused(clean, settings):
    tok = links(import_guests(admin_client(settings, clean)))["Cohen"]
    public = TestClient(create_public_app(settings, clean), follow_redirects=False)
    key = form_key(public.get(f"/r/{tok}").text)
    assert public.post(f"/r/{tok}", data={"form_key": key}).status_code == 400
    gid = guest_ids(clean)[7]
    assert public.post(f"/r/{tok}", data={"form_key": "0" * 64, f"g{gid}_coming": "no"}).status_code == 400
    assert public.post(f"/r/{tok}", data={"form_key": key, f"g{gid}_coming": "no"}).status_code == 303


def test_one_household_cannot_write_another(clean, settings):
    toks = links(import_guests(admin_client(settings, clean)))
    public = TestClient(create_public_app(settings, clean), follow_redirects=False)
    cohen = guest_ids(clean)[7]
    page = public.get(f"/r/{toks['Ivanov family']}").text
    ids = guest_ids(clean)
    data = {"form_key": form_key(page), f"g{ids[3]}_coming": "no", f"g{ids[4]}_coming": "no", f"g{cohen}_coming": "yes"}
    assert public.post(f"/r/{toks['Ivanov family']}", data=data).status_code == 303
    with clean.connection() as conn:
        assert conn.execute("SELECT attending FROM guest WHERE id = %s", (cohen,)).fetchone()["attending"] is None


def test_unknown_token_is_the_plain_404(clean, settings):
    public = TestClient(create_public_app(settings, clean))
    unknown = public.get("/r/AAAAAAAAAAAAAAAAAAAAAA")
    assert unknown.status_code == 404 and unknown.text == public.get("/nope").text


def test_after_the_deadline_the_form_is_closed(clean):
    open_settings = make_settings()
    tok = links(import_guests(admin_client(open_settings, clean)))["Cohen"]
    closed = make_settings(RSVP_DEADLINE="2000-01-01T00:00:00+00:00")
    public = TestClient(create_public_app(closed, clean), follow_redirects=False)
    page = public.get(f"/r/{tok}")
    assert page.status_code == 200 and "<form" not in page.text
    gid = guest_ids(clean)[7]
    key = form_key(TestClient(create_public_app(open_settings, clean)).get(f"/r/{tok}").text)
    assert public.post(f"/r/{tok}", data={"form_key": key, f"g{gid}_coming": "yes"}).status_code == 403


def test_reissue_replaces_the_link(clean, settings):
    admin = admin_client(settings, clean)
    old = links(import_guests(admin))["Cohen"]
    with clean.connection() as conn:
        hid = conn.execute("SELECT id FROM household WHERE display_name = 'Cohen'").fetchone()["id"]
    r = admin.post(f"/households/{hid}/reissue")
    new = re.search(r"/r/([A-Za-z0-9_-]{22})", r.text).group(1)
    public = TestClient(create_public_app(settings, clean))
    assert public.get(f"/r/{old}").status_code == 404
    assert public.get(f"/r/{new}").status_code == 200


def test_admin_refuses_cross_site_posts(clean, settings):
    admin = admin_client(settings, clean)
    r = admin.post("/purge-health", data={"confirm": "purge"}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    r = admin.post("/purge-health", data={"confirm": "purge"}, headers={"sec-fetch-site": "cross-site"})
    assert r.status_code == 403
    r = admin.post("/purge-health", data={"confirm": "purge"}, headers={"origin": "http://wedding-admin.test"})
    assert r.status_code == 200


def test_purge_blanks_dietary_notes(clean, settings):
    with clean.connection() as conn:
        csvio.apply_import(conn, csvio.parse_import(GUESTS.encode()))
        conn.execute("UPDATE guest SET attending = true, dietary_note = 'gluten'")
        assert db.purge_health(conn) == 3
        assert conn.execute("SELECT count(*) AS n FROM guest WHERE dietary_note IS NOT NULL").fetchone()["n"] == 0
