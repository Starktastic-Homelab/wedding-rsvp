# wedding-rsvp

Household RSVP site; deployed by the apps repo (`services/.../wedding-rsvp`). See README.md for the design.

- The repo is public: never commit guest names, sheet rows, tokens, links or exports. `*.csv` is gitignored.
- Public port 8080 must stay minimal: `/r/<token>`, `/static/`, `/healthz`, `/readyz`; everything else is the one
  404 page (tests check this). Admin features go on port 8081 only.
- Schema changes are new files `rsvp/migrations/NNN_*.sql`; never edit an applied one.
- Strings live in `rsvp/locales/{he,ru,en}.json` with identical keys (a test checks this).
- Checks: `ruff check .`, `ruff format --check .`, `pytest` (database tests need PG*; CI provides PostgreSQL).
- A release is a `vX.Y.Z` tag; apps pins the image as `tag: X.Y.Z@sha256:...`. Push or tag only when asked.
