from __future__ import annotations

import json
import os

import pytest

from rsvp import config

MEALS = [
    {"id": "meat", "en": "Meat", "he": "בשר", "ru": "Мясо"},
    {"id": "fish", "en": "Fish", "he": "דג", "ru": "Рыба"},
    {"id": "veg", "en": "Vegetarian", "he": "צמחוני", "ru": "Вегетарианское"},
]


def make_settings(**overrides) -> config.Settings:
    env = {
        "RSVP_SECRET": "x" * 40,
        "RSVP_PUBLIC_BASE_URL": "https://wedding.example.test",
        "RSVP_DEADLINE": "2099-05-05T23:59:00+03:00",
        "RSVP_MEALS": json.dumps(MEALS),
        "RSVP_COUPLE": json.dumps({"en": "Alex & Sam", "he": "אלכס וסאם", "ru": "Алекс и Сэм"}),
    }
    env.update(overrides)
    return config.from_env(env)


@pytest.fixture
def settings() -> config.Settings:
    return make_settings()


HAVE_DB = bool(os.environ.get("PGHOST") or os.environ.get("PGDATABASE"))
needs_db = pytest.mark.skipif(not HAVE_DB, reason="needs PostgreSQL (PG* variables); CI provides one")


@pytest.fixture(scope="session")
def pool():
    from rsvp import db

    p = db.open_pool()
    with p.connection() as conn:
        conn.execute("DROP TABLE IF EXISTS plus_one, guest, household, schema_migration CASCADE")
        db.migrate(conn)
    yield p
    p.close()


@pytest.fixture
def clean(pool):
    with pool.connection() as conn:
        conn.execute("TRUNCATE plus_one, guest, household RESTART IDENTITY CASCADE")
    return pool
