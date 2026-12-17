"""Database access. Connection settings come from libpq's PG* environment variables."""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import resources

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import tokens

# Any constant works; it only has to be the same for every replica.
MIGRATION_LOCK = 7_316_205_011


def open_pool(conninfo: str = "", **kwargs) -> ConnectionPool:
    pool = ConnectionPool(conninfo, min_size=1, max_size=4, kwargs={"row_factory": dict_row}, open=False, **kwargs)
    pool.open(wait=True, timeout=30)
    return pool


def migrate(conn: psycopg.Connection) -> list[str]:
    """Apply migrations/NNN_*.sql in order, once each, under an advisory lock."""
    applied: list[str] = []
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migration "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {r["name"] for r in conn.execute("SELECT name FROM schema_migration").fetchall()}
        files = sorted(
            (f for f in resources.files("rsvp.migrations").iterdir() if f.name.endswith(".sql")), key=lambda f: f.name
        )
        for f in files:
            if f.name in done:
                continue
            conn.execute(f.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migration (name) VALUES (%s)", (f.name,))
            applied.append(f.name)
    return applied


@dataclass
class Person:
    """A guest (key 'g<id>') or a plus-one place (key 'p<slot>') on the household form."""

    key: str
    name: str | None
    attending: bool | None
    meal: str | None
    dietary_note: str | None


@dataclass
class Household:
    id: int
    display_name: str
    language: str
    message: str | None
    answered_at: object
    people: list[Person] = field(default_factory=list)


def household_by_token(conn: psycopg.Connection, token: str) -> Household | None:
    row = conn.execute(
        "SELECT id, display_name, language, message, answered_at FROM household WHERE token_sha256 = %s",
        (tokens.token_hash(token),),
    ).fetchone()
    if row is None:
        return None
    hh = Household(**row)
    for g in conn.execute(
        "SELECT id, name, attending, meal, dietary_note FROM guest WHERE household_id = %s ORDER BY sheet_row",
        (hh.id,),
    ):
        hh.people.append(Person(f"g{g['id']}", g["name"], g["attending"], g["meal"], g["dietary_note"]))
    for p in conn.execute(
        "SELECT slot, attending, meal, dietary_note FROM plus_one WHERE household_id = %s ORDER BY slot", (hh.id,)
    ):
        hh.people.append(Person(f"p{p['slot']}", None, p["attending"], p["meal"], p["dietary_note"]))
    return hh


def save_answers(conn: psycopg.Connection, hh: Household, answers: dict[str, Person], message: str | None) -> None:
    with conn.transaction():
        for key, a in answers.items():
            if key.startswith("g"):
                conn.execute(
                    "UPDATE guest SET attending = %s, meal = %s, dietary_note = %s WHERE id = %s AND household_id = %s",
                    (a.attending, a.meal, a.dietary_note, int(key[1:]), hh.id),
                )
            else:
                conn.execute(
                    "UPDATE plus_one SET attending = %s, meal = %s, dietary_note = %s "
                    "WHERE slot = %s AND household_id = %s",
                    (a.attending, a.meal, a.dietary_note, int(key[1:]), hh.id),
                )
        conn.execute("UPDATE household SET message = %s, answered_at = now() WHERE id = %s", (message, hh.id))


def set_token(conn: psycopg.Connection, household_id: int) -> str:
    token = tokens.new_token()
    conn.execute("UPDATE household SET token_sha256 = %s WHERE id = %s", (tokens.token_hash(token), household_id))
    return token


def purge_health(conn: psycopg.Connection) -> int:
    with conn.transaction():
        n = conn.execute("UPDATE guest SET dietary_note = NULL WHERE dietary_note IS NOT NULL").rowcount
        n += conn.execute("UPDATE plus_one SET dietary_note = NULL WHERE dietary_note IS NOT NULL").rowcount
    return n
