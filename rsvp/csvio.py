"""Guest-list import and the planner's export. Files never go to git: the repo is public."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

import psycopg

from . import tokens
from .config import LANGUAGES, Settings

IMPORT_COLUMNS = ("household", "sheet_row", "name", "language", "plus_ones")
MAX_PLUS_ONES = 10


class ImportError_(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class PlannedHousehold:
    display_name: str
    language: str
    plus_ones: int
    guests: list[tuple[int, str]] = field(default_factory=list)  # (sheet_row, name)


def parse_import(data: bytes) -> list[PlannedHousehold]:
    """Validate the whole file first; nothing is applied if any line is wrong."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ImportError_(["the file is not UTF-8"]) from exc
    reader = csv.DictReader(io.StringIO(text))
    header = tuple(h.strip() for h in (reader.fieldnames or ()))
    if header[: len(IMPORT_COLUMNS)] != IMPORT_COLUMNS:
        raise ImportError_([f"the header must start with: {','.join(IMPORT_COLUMNS)}"])

    problems: list[str] = []
    households: dict[str, PlannedHousehold] = {}
    rows_seen: dict[int, int] = {}
    for line_no, raw in enumerate(reader, start=2):
        row = {k.strip(): (v or "").strip() for k, v in raw.items() if k}
        if not any(row.values()):
            continue
        name, hh_name, lang = row["name"], row["household"], row["language"]
        try:
            sheet_row = int(row["sheet_row"])
            if sheet_row <= 0:
                raise ValueError
        except ValueError:
            problems.append(f"line {line_no}: sheet_row must be a positive whole number")
            continue
        try:
            plus = int(row["plus_ones"] or 0)
            if not 0 <= plus <= MAX_PLUS_ONES:
                raise ValueError
        except ValueError:
            problems.append(f"line {line_no}: plus_ones must be 0 to {MAX_PLUS_ONES}")
            continue
        if not 1 <= len(hh_name) <= 200:
            problems.append(f"line {line_no}: household is empty or too long")
            continue
        if not 1 <= len(name) <= 200:
            problems.append(f"line {line_no}: name is empty or too long")
            continue
        if lang not in LANGUAGES:
            problems.append(f"line {line_no}: language must be one of {', '.join(LANGUAGES)}")
            continue
        if sheet_row in rows_seen:
            problems.append(f"line {line_no}: sheet_row {sheet_row} already on line {rows_seen[sheet_row]}")
            continue
        rows_seen[sheet_row] = line_no
        hh = households.setdefault(hh_name, PlannedHousehold(hh_name, lang, plus))
        if hh.language != lang:
            problems.append(f"line {line_no}: household {hh_name!r} has two languages")
            continue
        hh.plus_ones = max(hh.plus_ones, plus)
        hh.guests.append((sheet_row, name))
    if problems:
        raise ImportError_(problems)
    if not households:
        raise ImportError_(["the file has no guests"])
    return list(households.values())


@dataclass
class ImportResult:
    created: list[tuple[str, str, str]]  # (display_name, language, token) for new households only
    updated: int


def apply_import(conn: psycopg.Connection, planned: list[PlannedHousehold]) -> ImportResult:
    """Upsert households by name and guests by sheet row. Existing tokens never change."""
    created: list[tuple[str, str, str]] = []
    updated = 0
    with conn.transaction():
        for hh in planned:
            row = conn.execute("SELECT id FROM household WHERE display_name = %s", (hh.display_name,)).fetchone()
            if row is None:
                token = tokens.new_token()
                row = conn.execute(
                    "INSERT INTO household (display_name, language, token_sha256) VALUES (%s, %s, %s) RETURNING id",
                    (hh.display_name, hh.language, tokens.token_hash(token)),
                ).fetchone()
                created.append((hh.display_name, hh.language, token))
            else:
                conn.execute("UPDATE household SET language = %s WHERE id = %s", (hh.language, row["id"]))
                updated += 1
            hid = row["id"]
            for sheet_row, name in hh.guests:
                conn.execute(
                    "INSERT INTO guest (household_id, sheet_row, name) VALUES (%s, %s, %s) "
                    "ON CONFLICT (sheet_row) DO UPDATE SET household_id = EXCLUDED.household_id, name = EXCLUDED.name",
                    (hid, sheet_row, name),
                )
            conn.execute("DELETE FROM plus_one WHERE household_id = %s AND slot > %s", (hid, hh.plus_ones))
            for slot in range(1, hh.plus_ones + 1):
                conn.execute(
                    "INSERT INTO plus_one (household_id, slot) VALUES (%s, %s) ON CONFLICT DO NOTHING", (hid, slot)
                )
    return ImportResult(created, updated)


def _csv(rows: list[list[object]]) -> bytes:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerows(rows)
    # The BOM makes Sheets and Excel read Hebrew and Cyrillic as UTF-8.
    return buf.getvalue().encode("utf-8-sig")


def links_csv(settings: Settings, created: list[tuple[str, str, str]]) -> bytes:
    rows: list[list[object]] = [["household", "language", "link"]]
    rows += [[name, lang, f"{settings.public_base_url}/r/{token}"] for name, lang, token in created]
    return _csv(rows)


def _coming(value: bool | None) -> str:
    return "" if value is None else ("1" if value else "0")


def _food(settings: Settings, meal: str | None, note: str | None) -> str:
    m = settings.meal(meal) if meal else None
    label = m.label(settings.export_language) if m else (meal or "")
    return "; ".join(p for p in (label, note or "") if p)


def export_guests_csv(conn: psycopg.Connection, settings: Settings) -> bytes:
    """One line per planner row: paste 'coming' and 'food' next to her No. column."""
    rows: list[list[object]] = [["sheet_row", "name", "household", "coming", "food"]]
    for r in conn.execute(
        "SELECT g.sheet_row, g.name, h.display_name, g.attending, g.meal, g.dietary_note "
        "FROM guest g JOIN household h ON h.id = g.household_id ORDER BY g.sheet_row"
    ):
        rows.append(
            [r["sheet_row"], r["name"], r["display_name"], _coming(r["attending"]),
             _food(settings, r["meal"], r["dietary_note"])]
        )  # fmt: skip
    return _csv(rows)


def export_plus_ones_csv(conn: psycopg.Connection, settings: Settings) -> bytes:
    rows: list[list[object]] = [["household", "slot", "coming", "food"]]
    for r in conn.execute(
        "SELECT h.display_name, p.slot, p.attending, p.meal, p.dietary_note "
        "FROM plus_one p JOIN household h ON h.id = p.household_id ORDER BY h.display_name, p.slot"
    ):
        rows.append(
            [r["display_name"], r["slot"], _coming(r["attending"]), _food(settings, r["meal"], r["dietary_note"])]
        )
    return _csv(rows)
