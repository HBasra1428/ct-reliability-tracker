# W1: Foundation: repo scaffold, schema, migrations, time utilities, CI

**Wave A · runs in parallel with W0 · model: Sonnet 5.5 (`claude-sonnet-5-5`) · branch `w1-foundation` · ~3–4 h**

---

You are the senior backend engineer setting up the foundation that six other workers will build on in parallel. Read `spec.md` and `docs/plan.md` in full first. `docs/plan.md` §2 (layout), §3 (config) and §4 (schema) are **contracts**: implement them exactly. If you think one is wrong, implement it anyway and raise it in your report.

## Your files
Everything in the scaffold **except** W0's files (`notebooks/`, `docs/feed-findings.md`, `backend/tests/fixtures/`). Don't create those, because W0 is writing them right now.

## Tasks

1. **Python project** in `backend/` with `uv`: Python 3.12+, package `ctrt` under `src/`. Runtime deps: `psycopg[binary]>=3.2`, `psycopg-pool`, `pydantic>=2`, `pydantic-settings`, `httpx`, `gtfs-realtime-bindings`, `protobuf`. (No FastAPI or uvicorn: the project has no web server; see plan D7.) Dev deps: `pytest`, `pytest-cov`, `ruff`. Ruff config: line length 100, rules `E,F,I,B,UP,SIM,RUF`. Add the console script `ctrt = "ctrt.cli:main"`.

2. **`ctrt/config.py`**: `Settings` (pydantic-settings, reads env and `backend/.env`) with every variable in plan §3 and its default. Add `get_settings()` with `lru_cache`. Write `.env.example` with comments.

3. **`ctrt/db.py`**: `connect()` returns a sync `psycopg.Connection` from `DATABASE_URL` (autocommit off, `application_name='ctrt-<component>'`), plus a `transaction()` context manager. Keep it tiny. No ORM, no query builder. Add `copy_rows(cur, table, columns, rows)` as a thin wrapper over `cursor.copy(...)` with `write_row`, since the importer and collector both use it.

4. **Migrations**: `ctrt/migrations/0001_init.sql` = plan §4 verbatim, including `schema_migrations`. The runner `ctrt/migrations/runner.py`:
   - applies `NNNN_*.sql` files in lexical order, each in its own transaction;
   - records `version` and a sha256 `checksum`;
   - **refuses to run** if an already-applied file's checksum changed (prints which one);
   - takes a Postgres advisory lock so two runners can't race;
   - `ctrt migrate` and `ctrt migrate --status`.

5. **`ctrt/timeutil.py`**: the only place service-day maths lives (pitfall #2). Implement and fully test:
   - `parse_gtfs_time("25:10:05") -> int` (seconds; accepts H:MM:SS and hours ≥ 24; rejects garbage with a clear error)
   - `service_day_anchor(service_date, tz) -> datetime`: local noon minus 12 h, timezone-aware UTC result
   - `scheduled_ts(service_date, secs, tz) -> datetime`
   - `parse_service_date("20261213") -> date`
   - `service_hour(service_date, ts, tz) -> int` (hours since anchor, so may be > 23), `time_band(hour) -> int` per plan §4 bands, `day_type(service_date) -> 0|1`
   Tests must include: **the 2026-03-08 spring-forward in America/Edmonton** (the 23 h day, with times 01:30, 02:30, 03:30 and 25:30), and **a 25 h fall-back day on America/Denver 2026-11-01**. Since tzdata 2026f, Alberta stays on UTC−6 permanently after 2026-03-08, so Edmonton has no fall-back. Also pin Edmonton = UTC−6 on 2026-12-14. Nothing may hardcode an offset, a 24:40:00 trip on a Saturday service day landing on Sunday 00:40 local, and round-trips. Use `zoneinfo`, not pytz.

6. **`ctrt/cli.py`**: an argparse-based dispatcher with subcommand registration so other workers add `import-schedule`, `collect`, `rollup`, `report`, `prune`, `export`, `check-freshness` without merge conflicts. One `register(subparsers)` function per module, imported in a single list in `cli.py`. Stub the not-yet-built commands with a clear "not implemented (W<n>)" message.

7. **Testing infrastructure**: `tests/conftest.py` with a session-scoped fixture that connects to `TEST_DATABASE_URL` (default `postgresql://postgres:postgres@localhost:5432/ctrt_test`), drops and recreates the `public` schema, runs migrations, and yields a connection. Each test runs in a transaction that's rolled back. Add a schema test that asserts every table and PK in plan §4 exists. Provide `docker compose`-free local instructions: a one-line `docker run postgres:18` command in `backend/README.md`.

8. **CI**: `.github/workflows/ci.yml` on push and PR. A `postgres:18` service container, `astral-sh/setup-uv`, `uv sync --frozen`, `ruff check`, `ruff format --check`, `pytest --cov=ctrt`. Path filter: backend changes only (W7 adds its own frontend job).

9. **Repo hygiene**: `.gitignore` (Python, Node, `.env`, notebooks checkpoints, `*.zip`), `.editorconfig`, and a root `README.md` **stub** with the one-sentence pitch and the licence line verbatim: `Contains information made available by the City of Edmonton under its Open Data Terms of Use. (W8 confirms the exact attribution wording the City asks for.)` W8 writes the real README later.

10. **Cross-platform:** the collector may run on a Windows machine in production (plan §1). Keep `config`, `db`, `timeutil` and the runner OS-neutral (`pathlib`, no shell-outs). Make the `ci.yml` pytest job a matrix over `ubuntu-latest` and `windows-latest`. On Windows, skip the DB-backed tests if no Postgres service is available, and say so in the job log. Pure-Python tests, `timeutil` especially (Windows needs the `tzdata` package for `zoneinfo`; add it as a dependency), must run on both.

## Constraints
- Don't write importer, collector, API or rollup logic. Those are other workers' packages. Create empty `__init__.py` package dirs only.
- No ORM, no Alembic, no Docker Compose.
- Keep `db.py` and the runner under ~150 lines each. Boring and obvious beats clever.

## Acceptance
- `uv run ctrt migrate` against an empty Postgres creates every table in plan §4. A second run is a no-op. Editing `0001` after applying makes it refuse with a clear message.
- `uv run pytest` green locally and in CI. `timeutil` coverage is 100%.
- `uv run ruff check . && uv run ruff format --check .` clean.

End with the report format from `docs/plan.md` §6.
