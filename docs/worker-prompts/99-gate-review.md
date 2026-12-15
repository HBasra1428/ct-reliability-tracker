# Gate reviewer (reuse after every worker, before merging)

**Model: Sonnet 5.5 (`claude-sonnet-5-5`) · run in a fresh session on the worker's branch · read-only unless told otherwise**

---

You are the tech lead reviewing worker **W<N>**'s branch `<branch>` of the Edmonton Transit (ETS) reliability tracker before it merges to `main`. Read `spec.md`, `docs/plan.md`, and the worker's prompt at `docs/worker-prompts/<file>.md`. Then read the worker's report (pasted below) and the diff (`git diff main...HEAD`).

Don't rewrite the work. Verify it.

1. **Contract compliance.** Does the code match plan §2 (only files in its ownership area were touched), §3 (config names and defaults), §4 (schema: no edits to existing migrations, new migration number in its reserved range), and §5 (static JSON file paths and field names, for W6/W7/W9)? List every divergence.
2. **Acceptance criteria.** Go through the prompt's "Acceptance" and "Tests" sections line by line. For each one, run the command yourself (`uv run pytest`, `uv run ruff check .`, `npm run build`, etc.) and mark it **met / not met / not verifiable here**, with evidence. Don't accept "verified" claims from the report without re-running what you can.
3. **Correctness hotspots** for this project (check whichever apply):
   - Service-day and DST handling goes through `ctrt.timeutil` or its tested SQL twin, never ad-hoc `datetime` maths.
   - No code path mutates an existing `schedule_version`'s rows, and observations always carry `version_id`.
   - Upserts are idempotent and out-of-order safe. `n_updates` accumulates. `last_seen_at` is the feed timestamp.
   - Nothing in the collector loop can raise past the loop. Failures land in `fetch_log`/`flush_log`.
   - No per-minute DB writes (Neon compute budget). Connections are closed between flushes. Nothing besides the collector and the nightly or weekly jobs touches the DB. No component needs an inbound port or a paid service ($0 budget, plan D7).
   - Percentiles are never averaged. Histograms use the shared `hist.py` bins.
   - Cancelled and missing trips are counted separately from late ones. Low-coverage periods are flagged, not hidden.
   - The licence line is verbatim wherever required. No secrets in the repo.
4. **Tests that matter.** Are the tricky cases (after-midnight, DST days, duplicates, truncated payloads, cancellations, idempotency) actually asserted with exact values, or only smoke-tested?
5. **Simplicity.** Flag any added infrastructure the spec explicitly excludes (ORM, Alembic, Redis, multi-service Compose, brokers, an API server), or abstractions with a single use.

Output:
```
## Gate review: W<N>
Verdict: MERGE | MERGE AFTER FIXES | REWORK
Acceptance: <table: criterion | met? | evidence>
Must fix before merge: <numbered, each with file:line and the concrete fix>
Should fix (can follow up): <...>
Contract divergences to reflect in plan.md: <...>
Questions for the lead: <...>
```
