"""Tests that need no database."""

from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from rsvp import config, csvio, db, i18n, tokens
from rsvp.web import create_public_app, parse_answers

from .conftest import make_settings


def test_settings_reject_bad_values():
    with pytest.raises(config.ConfigError):
        make_settings(RSVP_SECRET="short")
    with pytest.raises(config.ConfigError):
        make_settings(RSVP_DEADLINE="2027-05-05T23:59:00")  # no offset
    with pytest.raises(config.ConfigError):
        make_settings(RSVP_MEALS=json.dumps([{"id": "a"}, {"id": "a"}]))
    with pytest.raises(config.ConfigError):
        make_settings(RSVP_COUPLE=json.dumps({"de": "x"}))


def test_meal_labels_fall_back_to_english(settings):
    assert settings.meal("fish").label("he") == "דג"
    assert config.Meal("x", {"en": "X"}).label("ru") == "X"


def test_tokens_are_long_random_and_hashed():
    a, b = tokens.new_token(), tokens.new_token()
    assert a != b and tokens.well_formed(a)
    assert len(tokens.token_hash(a)) == 32
    assert not tokens.well_formed("../etc/passwd") and not tokens.well_formed("short")


def test_form_key_is_bound_to_the_household():
    s = b"k" * 32
    a, b = tokens.new_token(), tokens.new_token()
    assert tokens.form_key_ok(s, a, tokens.form_key(s, a))
    assert not tokens.form_key_ok(s, b, tokens.form_key(s, a))
    assert not tokens.form_key_ok(s, a, "")


def test_translations_have_the_same_keys():
    keys = set(i18n.strings("en"))
    for lang in config.LANGUAGES:
        assert set(i18n.strings(lang)) == keys, lang
    assert i18n.strings("he")["dir"] == "rtl"


def csv_bytes(text: str, bom: bool = True) -> bytes:
    return ("﻿" if bom else "").encode() + text.encode()


def test_import_groups_rows_into_households():
    planned = csvio.parse_import(
        csv_bytes(
            "household,sheet_row,name,language,plus_ones\n"
            "Ivanov family,3,Анна,ru,0\nIvanov family,4,Пётр,ru,1\nCohen,7,דנה,he,\n\n"
        )
    )
    by_name = {h.display_name: h for h in planned}
    assert by_name["Ivanov family"].guests == [(3, "Анна"), (4, "Пётр")]
    assert by_name["Ivanov family"].plus_ones == 1
    assert by_name["Cohen"].language == "he" and by_name["Cohen"].plus_ones == 0


@pytest.mark.parametrize(
    "rows, problem",
    [
        ("A,0,x,ru,0", "sheet_row"),
        ("A,1,x,de,0", "language"),
        ("A,1,,ru,0", "name"),
        ("A,1,x,ru,11", "plus_ones"),
        ("A,1,x,ru,0\nB,1,y,ru,0", "already on line 2"),
        ("A,1,x,ru,0\nA,2,y,he,0", "two languages"),
    ],
)
def test_import_refuses_the_whole_file_on_any_problem(rows, problem):
    with pytest.raises(csvio.ImportError_) as exc:
        csvio.parse_import(csv_bytes("household,sheet_row,name,language,plus_ones\n" + rows + "\n"))
    assert problem in str(exc.value)


def test_import_needs_the_header():
    with pytest.raises(csvio.ImportError_):
        csvio.parse_import(b"name,row\nx,1\n")


def household(*people: db.Person) -> db.Household:
    return db.Household(1, "Test", "en", None, None, list(people))


def test_answers_need_every_named_guest_and_a_meal(settings):
    hh = household(db.Person("g1", "Anna", None, None, None), db.Person("p1", None, None, None, None))
    _, _, err = parse_answers({"g1_coming": ""}, hh, settings)
    assert err == "error_answer"
    _, _, err = parse_answers({"g1_coming": "yes", "g1_meal": "lobster"}, hh, settings)
    assert err == "error_meal"
    answers, msg, err = parse_answers(
        {"g1_coming": "yes", "g1_meal": "fish", "g1_diet": " no nuts ", "message": ""}, hh, settings
    )
    assert err is None and msg is None
    assert answers["g1"].attending and answers["g1"].meal == "fish" and answers["g1"].dietary_note == "no nuts"
    assert answers["p1"].attending is None  # plus-one places may stay empty


def test_declining_drops_meal_and_note(settings):
    hh = household(db.Person("g1", "Anna", None, None, None))
    answers, _, err = parse_answers({"g1_coming": "no", "g1_meal": "fish", "g1_diet": "nuts"}, hh, settings)
    assert err is None and answers["g1"].meal is None and answers["g1"].dietary_note is None


def test_long_texts_are_refused(settings):
    hh = household(db.Person("g1", "Anna", None, None, None))
    _, _, err = parse_answers({"g1_coming": "yes", "g1_meal": "veg", "g1_diet": "x" * 201}, hh, settings)
    assert err == "error_long"
    _, _, err = parse_answers({"g1_coming": "no", "message": "x" * 501}, hh, settings)
    assert err == "error_long"


@pytest.fixture
def public(settings):
    return TestClient(create_public_app(settings, pool=None))


def test_public_site_answers_404_for_everything_but_tokens(public):
    pages = [public.get(p) for p in ("/", "/admin", "/r/short", "/r/../x", "/export/guests.csv", "/import")]
    assert {r.status_code for r in pages} == {404}
    assert len({r.text for r in pages}) == 1  # one identical page: nothing to tell paths apart
    assert public.post("/import").status_code == 404


def test_public_site_headers(public):
    r = public.get("/healthz")
    assert r.status_code == 200
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"
    assert "noindex" in r.headers["x-robots-tag"]
    assert "server" not in r.headers or "uvicorn" not in r.headers["server"]
    css = public.get("/static/style.css")
    assert css.status_code == 200 and "no-store" not in css.headers.get("cache-control", "")
