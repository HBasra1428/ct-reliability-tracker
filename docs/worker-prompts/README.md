# Worker prompts

Paste each file's body (everything below the `---`) into a fresh Claude Code session on its own branch or worktree. Shared contracts live in [`../plan.md`](../plan.md). Workers are told to read it.

| Wave | Worker | File | Depends on | Parallel with | Model |
|---|---|---|---|---|---|
| A | W0 Spike + measurements + fixtures | [00-spike.md](00-spike.md) | none | W1 | Sonnet 5.5 |
| A | W1 Foundation (scaffold, schema, timeutil, CI) | [01-foundation.md](01-foundation.md) | none | W0 | Sonnet 5.5 |
| | **Gate A**: feasibility and storage; set `RETENTION_DAYS` | | | | |
| B | W2 Schedule importer | [02-schedule-importer.md](02-schedule-importer.md) | W0, W1 | W3 | Sonnet 5.5 |
| B | W3 Collector | [03-collector.md](03-collector.md) | W0, W1 | W2 | Sonnet 5.5 |
| | **Gate B**: 24 h local run, `ctrt report`, spot checks | | | | |
| C | W4 Collector on your own machine (Linux/Docker or Windows/Task Scheduler) + monitoring ★ deadline | [04-deploy.md](04-deploy.md) | W2, W3 | none | Sonnet 5.5 |
| | **Gate C**: 48 h in prod, no gaps | | | | |
| D | W5 Rollup + retention | [05-rollup.md](05-rollup.md) | Gate C | W6, W7 | Sonnet 5.5 |
| D | W6 Static API export + Pages publish | [06-static-export.md](06-static-export.md) | Gate C (uses W5's `hist.py` interface) | W5, W7 | Sonnet 5.5 |
| D | W7 Frontend | [07-frontend.md](07-frontend.md) | Gate C (fixture JSON first) | W5, W6 | Sonnet 5.5 |
| | **Gate D**: dashboard live | | | | |
| E | W8 README + polish | [08-readme-polish.md](08-readme-polish.md) | Gate D | none | Haiku 5.5 |
| F | W9 Weather overlay | [09-weather.md](09-weather.md) | ≥ 6 weeks of data | none | Sonnet 5.5 |
| any | Gate reviewer | [99-gate-review.md](99-gate-review.md) | after each worker | none | Sonnet 5.5 |

**Model policy:** no Opus for workers, to keep daily usage down. Sonnet 5.5 for every worker and review; Haiku 5.5 for W8. The safety net for the hard correctness work (W1, W3, W5) is the exact-value tests the prompts require plus the gate review, not a bigger model.
