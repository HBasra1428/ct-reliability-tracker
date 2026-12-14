# ctrt backend

Python 3.12, managed with [uv](https://docs.astral.sh/uv/). Package `ctrt` lives in `src/ctrt`.

```
uv sync                 # install (pins Python via .python-version)
cp .env.example .env    # then set DATABASE_URL
uv run ctrt --help
uv run ctrt migrate            # apply SQL migrations (idempotent)
uv run ctrt migrate --status
```

## Tests

Pure-Python tests (e.g. `timeutil`) need nothing. DB tests need Postgres 16 at `TEST_DATABASE_URL`
(default `postgresql://postgres:postgres@localhost:5432/ctrt_test`) and are skipped, with a reason
in the output, when there is none. **They drop and recreate schema `public`**; the database name
must contain `test`.

```
docker run -d --name ctrt-pg -p 5432:5432 -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=ctrt_test postgres:16
```

```
uv run pytest --cov=ctrt                  # set CTRT_REQUIRE_DB=1 to fail instead of skip without a DB
uv run ruff check . && uv run ruff format --check .
```

## Adding things

* **CLI command:** create your module with `register(subparsers)`; its path is already listed in
  `MODULES` in `src/ctrt/cli.py`. Replaces the "not implemented" stub automatically.
* **Migration:** add the next reserved number (`0002_*.sql`, ...). Never edit an applied file: the
  runner stores a sha256 and refuses to run if it changes.
* **Service-day maths** lives only in `ctrt.timeutil`.
