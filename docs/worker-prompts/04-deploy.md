# W4: Run the collector in production on the lead's own machine (install, auto-start, monitoring, runbook)

**Wave C · needs W2 + W3 merged and Gate B passed · model: Sonnet 5.5 (`claude-sonnet-5-5`) · branch `w4-deploy` · ~3–4 h**

---

You are the senior engineer taking the Edmonton Transit (ETS) reliability tracker's collector to production. Per the spec this is **the project's real deadline**: the dataset only accumulates once this is live. Read `spec.md` ("Deployment and cost") and `docs/plan.md` first, especially §1 **D7**, §3, §7 Gate C, §8 and §9.

**Host: the lead's own always-on machine. Budget: $0.** The collector is **outbound-only**: it polls the feed, writes to Neon and pings healthchecks.io. No web server, no open ports, no port forwarding, no domain. **First ask the lead which OS the machine runs.** Support both paths below either way, because the lead may move the collector later:
- **Linux path** (Ubuntu/Debian/Raspberry Pi OS 64-bit): Docker Engine + compose.
- **Windows path** (Windows 10/11, including IoT Enterprise): native Python via `uv`, started by **Task Scheduler at boot whether or not anyone is logged on**. Don't use Docker Desktop for this: it only starts after a user logs in, so it fails the reboot test.

**You cannot create accounts or handle secret values.** Where a step needs the human (healthchecks.io signup, writing the `.env`, entering the Windows service-account password, GitHub secrets), write the exact command into the runbook and list it under "needs from lead". Never put secret values in files you commit, or in logs. Any script that changes system settings (power plan, scheduled tasks, Docker install) prints what it will change and asks for confirmation before doing it.

## Your files
`backend/Dockerfile`, `backend/.dockerignore`, `backend/deploy/linux/**`, `backend/deploy/windows/**`, `backend/deploy/README.md`, `.github/workflows/collector-image.yml`, `.github/workflows/freshness.yml`, `backend/src/ctrt/ops.py` (`check-freshness` and `healthcheck` subcommands), `backend/tests/test_ops.py`, `docs/runbook.md`.

## Shared behaviour you rely on (from W3; check it's there and flag it if not)
- `ctrt collect` exits 0 after a final flush on SIGTERM/SIGINT **or** when `STOP_FILE` appears. It exits non-zero if its internal watchdog sees the loop hung for more than 300 s. Either way, the supervisor below restarts it.
- It touches `HEARTBEAT_FILE` every iteration and pings `HEALTHCHECK_URL` after each successful flush.

## Linux path: `deploy/linux/`
1. **`Dockerfile`** (in `backend/`): multi-stage with `ghcr.io/astral-sh/uv` for the build and `python:3.12-slim` for runtime. `uv sync --frozen --no-dev`, non-root user, `PYTHONUNBUFFERED=1`, `ARG GIT_SHA` logged at startup. `ENTRYPOINT ["ctrt"]`, `CMD ["collect"]`, `STOPSIGNAL SIGTERM`. A `HEALTHCHECK` running `ctrt healthcheck` (passes if `HEARTBEAT_FILE` is < 180 s old). Image < 250 MB.
2. **`collector-image.yml`**: on push to `main` touching `backend/**` and on `workflow_dispatch`. Tests first, then build **multi-arch (`linux/amd64,linux/arm64`)** with QEMU + `docker/build-push-action`, and push to **GHCR** (`ghcr.io/<owner>/ct-reliability-tracker-collector`, tags `latest` and `sha-<short>`) with `GITHUB_TOKEN`. Making the package public is a lead step (it's free for public packages).
3. **`compose.yaml`**: service `collector`, `restart: unless-stopped`, `env_file: .env`, `stop_grace_period: 60s`, `mem_limit: 400m`, json-file logging with rotation (10 MB × 5), no ports. Service `migrate` under `profiles: [ops]`.
4. **`install.sh`**: idempotent. Installs Docker Engine (prints the official command and asks first), enables Docker at boot, creates `/opt/ctrt` with `compose.yaml` and a `.env` template (mode 600), and **disables sleep** (`systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target`, after confirmation). It also checks that NTP sync is on (`timedatectl`).
5. Upgrade: `docker compose pull && docker compose run --rm migrate && docker compose up -d`.

## Windows path: `deploy/windows/` (PowerShell 5.1-compatible, no third-party service wrappers)
1. **`install.ps1`** (run as Administrator; every step idempotent, printed, and confirmed):
   - Checks for `git` and `uv` (if missing, prints `winget install astral-sh.uv` / `winget install Git.Git` for the lead to run). Clones or updates the repo to `C:\ctrt\app` at the latest tag or `main`, then runs `uv sync --frozen --no-dev` in `backend`.
   - Creates `C:\ctrt\data` (heartbeat, stop file) and `C:\ctrt\logs`. Writes a `.env` template to `C:\ctrt\app\backend\.env` if absent, and restricts its ACL with `icacls` to the service account and Administrators.
   - Creates a dedicated **standard local user** `ctrt-svc` if the lead agrees, for least privilege (the lead types the password; prompt with `Get-Credential` and never echo or store it in a file). Alternatively, the lead can choose their own account.
   - **Power:** `powercfg /change standby-timeout-ac 0` and `hibernate-timeout-ac 0` (the AC values only). Print the current values before changing them.
   - Registers scheduled task `ctrt-collector` with `Register-ScheduledTask`: trigger **AtStartup** with a 60 s delay (network up); principal = the service account, "run whether user is logged on or not"; settings `-RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries`. Action: run `run-collector.ps1` via `powershell.exe -NoProfile -ExecutionPolicy Bypass -File`.
2. **`run-collector.ps1`**: the supervisor loop. Removes a stale `STOP_FILE`. Starts `uv run --frozen ctrt collect` from `C:\ctrt\app\backend` with stdout and stderr appended to `C:\ctrt\logs\collector-YYYYMMDD.log`. When it exits: if the stop file exists, exit cleanly; otherwise log the exit code, wait 15 s, and restart. Deletes log files older than 14 days once a day.
3. **`stop-collector.ps1`**: creates `STOP_FILE`, waits up to 90 s for the process to finish its final flush, then reports. Use it before upgrades.
4. **Shutdown flush (do this):** Windows doesn't deliver SIGTERM to a windowless process at shutdown, so without help a reboot loses up to 15 min of buffer. Register a **shutdown script** that calls `stop-collector.ps1` (Group Policy → Computer Configuration → Windows Settings → Scripts → Shutdown; `gpedit.msc` exists on Pro, Enterprise and IoT Enterprise). Document the manual steps, and how to verify it worked: after a reboot, a `flush_log` row should appear seconds before the gap. If the edition has no gpedit, document the loss as accepted.
5. **Windows Update:** document setting Active hours and a preferred restart time around 03:00–04:00 local, so update reboots land in the quietest service hours. Note that these are visible gaps, not silent ones.
6. **`upgrade.ps1`**: stop-collector → `git pull` → `uv sync --frozen --no-dev` → `uv run ctrt migrate` → `Start-ScheduledTask ctrt-collector`.

## Monitoring (both paths)
- **healthchecks.io** (free): document creating the check (period 15 min, grace 30 min, email). Put the ping URL into `.env` as `HEALTHCHECK_URL`.
- **`ctrt healthcheck`**: exits 0 if `HEARTBEAT_FILE` is < 180 s old, else 1. Docker uses it; on Windows the runbook uses it for a manual check.
- **`ctrt check-freshness`**: connects to Neon and exits non-zero with a clear message if the newest ok `flush_log` row is older than 60 min, or if the last 24 h of `fetch_log` is < 90% ok. It prints the numbers either way.
- **`freshness.yml`**: daily cron `15 15 * * *` plus `workflow_dispatch`, running `ctrt check-freshness` with `DATABASE_URL` from secrets. A failure makes GitHub email the repo owner. That's the backstop.

## `docs/runbook.md`
Concise, copy-pasteable, with a Linux section and a Windows section (PowerShell). Cover: first-time install, writing `.env` (every §3 var the collector uses), start/stop/status (`Get-ScheduledTask ctrt-collector | Get-ScheduledTaskInfo`, `docker compose ps`), tail logs (`Get-Content -Wait -Tail 50` / `docker compose logs -f`), upgrade, rotating the DB password, **moving to another machine** (stop the old one first, since two collectors would both write), the cloud-VM fallback from plan §1 in five lines, checking Neon compute-hours and storage, a per-table size query (`pg_total_relation_size`), what to do when `flush_log` shows repeated failures, and a SQL query that lists `fetch_log` gaps > 5 min in the last 7 days. Note that until W5 ships, raw rows accumulate, so watch the size query.

## Tests (`test_ops.py`)
`check-freshness` passes on fresh fixture rows, and fails on stale ones with the right exit code and message. `healthcheck` handles fresh, stale and missing heartbeat files. If the lead's machine is Windows, also run `run-collector.ps1` against the Neon `dev` branch with a 2-minute `FLUSH_SECONDS` and show the stop-file path producing a final flush.

## Acceptance (Gate C, with the lead)
- The collector runs on the lead's machine for 48 h, with `flush_log` rows every ~15 min, all ok.
- **Reboot test without logging in:** the collector is back within ~3 min and the gap shows in `fetch_log`. If the shutdown flush is set up, a flush row appears right before the gap.
- **Kill test:** kill the Python process (or the container), and it's back within ~2 min.
- Stopping the collector produces a healthchecks.io alert email. `freshness.yml` is green on a manual run and red against a stale `dev` branch.
- `import-schedule.yml` triggered manually against prod: it imports once, then a second manual run skips as unchanged.
- Neon is on track for < 100 CU-h/month. Put the number in your report.

End with the report format from `docs/plan.md` §6, listing every human step clearly under "needs from lead".
