# Collector runbook

The collector (`ctrt collect`) is the only always-on process. It is **outbound-only**: it polls the
ETS feed every 60 s, writes to Neon every 15 min, and pings healthchecks.io. No ports, no domain.

**Volume facts.** The feed is ~0.8 MB per poll, uncompressed (~1.2 GB/day downloaded at 60 s; mind any
metered link). Memory: ~76 MB RSS live, ~145 MB with a full-day buffer. Flushes take 0.8–2.5 s.
Until W5 (rollup + prune) ships, raw rows only accumulate: watch the size query below.

## Needs from lead (human-only steps)
1. **healthchecks.io** (free): sign up, create a check with period **15 min**, grace **30 min**, email
   alert. Copy its ping URL; it goes into `.env` as `HEALTHCHECK_URL`.
2. **`.env`** on the collector machine: `DATABASE_URL` = the Neon **production** *direct* (non-pooled)
   connection string, plus `HEALTHCHECK_URL`. Type these yourself; never commit or paste them.
3. **GitHub repo secret `DATABASE_URL`** (Settings → Secrets and variables → Actions → New repository
   secret): the same production direct string. Used by `freshness.yml` and `import-schedule.yml`.
4. **Windows only:** run the installer with `-Account SYSTEM` (no password to manage),
   the shutdown script in `gpedit.msc`, and Windows Update restart hours (below).
5. **Gate C checks:** reboot test, kill test, stop → alert email, `freshness.yml` green on a manual run
   (Actions → freshness → Run workflow), `import-schedule.yml` run twice (second run must skip).

## `.env` variables the collector uses (defaults in `docs/plan.md` §3)
| Var | Notes |
|---|---|
| `DATABASE_URL` | **required**, direct string |
| `HEALTHCHECK_URL` | empty disables pings |
| `FEED_URL`, `AGENCY_TZ`, `USER_AGENT`, `HTTP_TIMEOUT_SECONDS` | leave default |
| `POLL_SECONDS` (60), `FLUSH_SECONDS` (900) | don't lower `FLUSH_SECONDS` in production: it keeps Neon awake |
| `WATCHDOG_SECS` (300) | loop hung longer than this → exit code 3 → supervisor restarts |
| `HEARTBEAT_FILE`, `STOP_FILE` | set automatically by `run-collector.ps1` (Windows: `C:\ctrt\data\heartbeat`, `stop`) and the Dockerfile (`/tmp/...`) |

---
## Windows (the real host: Windows 11, Task Scheduler, no Docker)

Layout: `C:\ctrt\{app,data,logs,bin,python,uv-cache}`. `uv`, Python and the venv all live under
`C:\ctrt`, so any account can run it. Docker Desktop is **not** used (it starts only after login).

### First-time install
Prerequisites (run yourself if missing): `winget install Git.Git`, `winget install astral-sh.uv`.
The installer clones from `origin/main`, so **W4 must be merged and pushed to `main` first**. Then, in an **Administrator** PowerShell, from a checkout of the repo:
```powershell
powershell -ExecutionPolicy Bypass -File backend\deploy\windows\install.ps1 -Account SYSTEM
```
**Use `-Account SYSTEM`.** On the real host (2026-12-15) a task running as the `ctrt-svc` standard user with a stored password never started: `Start-ScheduledTask` returned nothing, `LastRunTime` stayed at 1999-11-30 and `LastTaskResult` stayed `267011` (has not run). Switching the task to SYSTEM fixed it at once. The collector only makes outbound connections, so running it as SYSTEM is an accepted risk.
Each step is printed and asks y/N: folders + clone + `uv sync`; service account (default new standard
user `ctrt-svc`; or `-Account SYSTEM` for no password; or an existing username); ACLs and `.env`
template; AC sleep/hibernate off; the `ctrt-collector` task. Then edit the `.env` and start:
```powershell
notepad C:\ctrt\app\backend\.env
Start-ScheduledTask ctrt-collector
```
Check it actually started: `Get-ScheduledTaskInfo ctrt-collector` should show a fresh `LastRunTime` and `LastTaskResult` `267009` (running). `267011` with a 1999 date means it never ran.

Already installed with `ctrt-svc`? Switch the task in place (Administrator PowerShell):
```powershell
Set-ScheduledTask ctrt-collector -Principal (New-ScheduledTaskPrincipal -UserId SYSTEM -LogonType ServiceAccount -RunLevel Limited)
Start-ScheduledTask ctrt-collector
```
To keep a standard user instead, give it "Log on as a batch job" (`secpol.msc` → Local Policies → User Rights Assignment) and re-enter its password; this is untested on the real host.

### Shutdown flush (so a reboot loses nothing)
Windows sends no SIGTERM to a windowless process, so a reboot would lose up to 15 min of buffer. Add
a shutdown script (Pro/Enterprise/IoT Enterprise have `gpedit.msc`):
`gpedit.msc` → Computer Configuration → Windows Settings → Scripts (Startup/Shutdown) → **Shutdown** →
PowerShell Scripts tab → Add: `C:\ctrt\app\backend\deploy\windows\stop-collector.ps1`
(or Scripts tab: `powershell.exe`, parameters `-NoProfile -ExecutionPolicy Bypass -File C:\ctrt\app\backend\deploy\windows\stop-collector.ps1`).
Verify after a reboot (queries below): a `flush_log` row stamped seconds before the `fetch_log` gap.
No gpedit? The loss (≤15 min of buffer) is accepted; the gap stays visible in `fetch_log`.

### Windows Update
Settings → Windows Update → Advanced options → **Active hours** (set so restarts avoid the day) and
schedule restarts for **03:00–04:00**, the quietest service hours. Update reboots then show as short,
visible gaps, not silent ones.

### Start / stop / status / logs
```powershell
Start-ScheduledTask ctrt-collector
powershell -File C:\ctrt\app\backend\deploy\windows\stop-collector.ps1      # flush + exit, waits up to 90 s
Get-ScheduledTask ctrt-collector | Get-ScheduledTaskInfo                    # LastRunTime, LastTaskResult
Get-Content -Wait -Tail 50 (Get-ChildItem C:\ctrt\logs\collector-*.log | Sort LastWriteTime | Select -Last 1)
cd C:\ctrt\app\backend; $env:HEARTBEAT_FILE='C:\ctrt\data\heartbeat'; C:\ctrt\bin\uv.exe run --frozen --no-sync ctrt healthcheck
```
Each collector start writes a new log file `collector-YYYYMMDD-HHMMSS.log`; files older than 14 days are deleted. The task restarts the supervisor on failure; the
supervisor restarts the collector 15 s after any non-zero exit (including watchdog exit 3). Kill test:
`Stop-Process -Name python -Force` → back in ~20 s. Note `stop-collector.ps1` uses the heartbeat to see
whether the collector is running.

### Upgrade
```powershell
powershell -ExecutionPolicy Bypass -File C:\ctrt\app\backend\deploy\windows\upgrade.ps1   # Administrator
```
(stop → `git pull --ff-only` → `uv sync --frozen --no-dev` → `ctrt migrate` → start task.)

### Rotate the DB password
Neon console → role → reset password (or `reset_postgres_role_password`) → edit `C:\ctrt\app\backend\.env`
→ stop-collector.ps1 → `Start-ScheduledTask ctrt-collector`. Also update the GitHub secret `DATABASE_URL`.

### Move to another machine
1. **Stop the old one first** (two collectors both write): `stop-collector.ps1`, then
   `Disable-ScheduledTask ctrt-collector`. 2. Run `install.ps1` on the new machine, copy the `.env` by
   hand. 3. Start it; the gap is visible in `fetch_log`.

---
## Linux (Docker; secondary path)
Needs Docker Engine + compose, sleep disabled (`sudo systemctl mask sleep.target suspend.target
hibernate.target hybrid-sleep.target`), NTP on (`timedatectl`), `sudo systemctl enable docker`.
```bash
git clone <repo> && cd ct-reliability-tracker/backend/deploy/linux
cp /path/to/.env .env && chmod 600 .env       # DATABASE_URL, HEALTHCHECK_URL
docker compose build && docker compose run --rm migrate && docker compose up -d
docker compose ps                              # healthy = heartbeat < 180 s old
docker compose logs -f --tail 50 collector
# upgrade
git pull && docker compose build && docker compose run --rm migrate && docker compose up -d
```
`restart: unless-stopped` + enabled Docker gives restart on reboot and on kill. `docker compose stop`
flushes first (SIGTERM, 60 s grace).

## Cloud-VM fallback (plan §1)
Any free/cheap Linux VM works the same as the Linux path: install Docker, copy `.env`, use the compose
commands above. Stop the home collector first.

## Monitoring
- **healthchecks.io** emails when no ping arrives for 15 + 30 min.
- **`freshness.yml`** (daily 15:15 UTC; secondary to healthchecks.io) runs `ctrt check-freshness`: fails if the newest ok `flush_log`
  row is > 60 min old or the last 24 h of `fetch_log` is < 90% ok. Run it by hand:
  `uv run ctrt check-freshness` (in `backend`, with `DATABASE_URL` set).

## Neon checks (SQL: Neon console SQL editor or `psql`)
Neon console → Projects page. Free limits: 100 CU-hours and **5 GB network transfer** a month (past either
one Neon suspends the database until the 1st, so the collector cannot save), 1 GB storage.
```sql
-- size per table
select relname, pg_size_pretty(pg_total_relation_size(oid)) as size
from pg_class where relkind = 'r' and relnamespace = 'public'::regnamespace
order by pg_total_relation_size(oid) desc;
select pg_size_pretty(pg_database_size(current_database()));

-- gaps > 5 min in the last 7 days (reboots, outages, upstream errors)
select fetched_at as gap_starts, next_at as gap_ends, next_at - fetched_at as gap
from (select fetched_at, lead(fetched_at) over (order by fetched_at) as next_at
      from fetch_log where fetched_at > now() - interval '7 days') t
where next_at - fetched_at > interval '5 minutes' order by 1;

-- recent flushes
select flushed_at, ok, duration_ms, upserted, error from flush_log order by 1 desc limit 12;
```
**Repeated flush failures** (`ok = false` in `flush_log`, "flush failed" in the log): the collector
keeps its buffer and retries with back-off (up to 5 min), so short outages lose nothing. Check, in
order: Neon status page / console (project suspended? storage cap hit?), the password (rotated?),
the machine's network. Fix, then watch the next flush succeed. If the buffer cap is hit (~400k keys),
the oldest keys are dropped and the log says so.

## Gotchas
- **GitHub disables scheduled workflows after 60 days without repo activity** (`freshness.yml`,
  `import-schedule.yml`). Re-enable: repo → Actions → the workflow → "Enable workflow" (or push any
  commit). healthchecks.io is the primary alert; don't rely on `freshness.yml` alone.
- **The 100 CU-h/month cap is per project**, so experiments on the Neon `dev` branch count against
  the same budget as production. Keep `dev` quiet (stop test collectors).
- **Permissions:** `install.ps1` strips inherited ACLs from `C:\ctrt` (otherwise any local user could
  edit scripts that run as SYSTEM at shutdown). The service account can read the code and write only
  `data`, `logs`, `uv-cache`. Keep it that way when adding files.

## Publishing the site (`publish.yml`)
- Runs after a successful `nightly-rollup` (the 12:40 backup publishes only if yesterday is not on
  the live site yet), on pushes to `main` touching `frontend/**` or `backend/src/ctrt/export/**`,
  and by hand. Every run reads a week of raw arrivals from Neon, so batch pushes. It builds the frontend (skipped until
  `frontend/package.json` exists), runs `ctrt export --out frontend/dist/data` (secret
  `DATABASE_URL`, used only in that step) and uploads the Pages artifact.
- **GitHub Pages is off.** The deploy job runs only when the repo variable `PAGES_ENABLED` is
  `true`. When you enable Pages (Settings > Pages > Source: GitHub Actions), also add the variable
  (Settings > Secrets and variables > Actions > Variables).
- The export fails over 300 MB total or 5 MB per file. Lower `TIMELINE_DAYS` if `trips/` is the
  cause. `ctrt export --check --out /tmp/x` prints the size table without writing.
- After a schema change in `ctrt/export/models.py`: `uv run ctrt export --schema-only --out .`
  in `backend/` and commit `backend/schema/` (a test fails when it is stale).
