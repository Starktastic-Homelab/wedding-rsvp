# wedding-rsvp

A small RSVP site for one wedding. Each household gets its own link; there is no search by name and no open form.
Guests answer in Hebrew, Russian or English, choose a meal per person and may add a dietary note for the caterer.
The couple exports a CSV keyed by the planner's row number and pastes it into her guest sheet.

It is deployed from the [apps](https://github.com/Starktastic-Homelab/apps) repo onto the homelab's K3s cluster,
with its data in the shared PostgreSQL.

## How it works

- **Two ports, one process.** `:8080` is the public site and serves only `/r/<token>`, `/static/`, `/healthz` and
  `/readyz`; everything else is the same 404 page. `:8081` is the admin site, reached only through an internal route
  behind the homelab's admin gate.
- **Links.** A token is 128 random bits (`secrets.token_urlsafe(16)`). Only its SHA-256 is stored, so links can't be
  read back: they are shown once, when a household is created or its link is reissued.
- **Stored data.** Household name and language, and per person their name, the planner's row number, coming or not,
  a meal and an optional dietary note. There are no phone numbers, emails or addresses. Dietary notes are health
  data: `purge-health` blanks them after the wedding.
- **Pages.** These are server-rendered, with no JavaScript, no external resources, `Referrer-Policy: no-referrer`
  and `noindex`. Hebrew pages are right-to-left.

## Configuration

| Variable | Meaning |
|---|---|
| `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, ... | libpq connection settings |
| `RSVP_SECRET` | at least 32 random characters, used to sign the form key |
| `RSVP_PUBLIC_BASE_URL` | for example `https://wedding.starktastic.net`; used in exported links |
| `RSVP_DEADLINE` | ISO 8601 time with an offset; after it the form is read-only |
| `RSVP_MEALS` | JSON list: `[{"id": "meat", "he": "בשר", "ru": "Мясо", "en": "Meat"}, ...]` |
| `RSVP_COUPLE`, `RSVP_WHEN` | optional JSON objects of language to text for the page heading |
| `RSVP_EXPORT_LANGUAGE` | language of meal names in the planner's export (default `ru`) |
| `RSVP_PUBLIC_PORT`, `RSVP_ADMIN_PORT` | default 8080 and 8081 |

Commands: `python -m rsvp serve` (applies migrations first), `python -m rsvp migrate`, `python -m rsvp purge-health`.

## Guest import

Upload a CSV on the admin page with the header `household,sheet_row,name,language,plus_ones`:

```csv
household,sheet_row,name,language,plus_ones
Ivanov family,3,Анна,ru,1
Ivanov family,4,Пётр,ru,1
Cohen,7,דנה,he,0
```

Rows with the same `household` form one household. `sheet_row` is the planner's № and must be unique. `plus_ones`
is how many unnamed guests the household may bring. The whole file is checked first, and nothing is applied if any
line is wrong. New households come back as a CSV of their links, to send over WhatsApp. Importing again updates
names and adds guests, and never changes an existing link.

Guest lists and link files are personal data: never commit them (`*.csv` is ignored).

## Export

`/export/guests.csv` has one line per planner row: `sheet_row,name,household,coming,food`. `coming` is `1`, `0` or
empty, and `food` is the meal plus the note. `/export/plus-ones.csv` lists the plus-one places per household. Both
files are UTF-8 with a BOM, so Sheets and Excel read Hebrew and Cyrillic correctly.

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/python -m pytest          # database tests skip unless PG* points at a PostgreSQL
```

CI runs every test against PostgreSQL 18 and fails if any test skips. Pushes to `main` publish
`ghcr.io/starktastic-homelab/wedding-rsvp:main`; a `v*` tag publishes the version that apps pins by digest.
