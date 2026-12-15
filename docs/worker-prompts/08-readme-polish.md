# W8: README, methodology, screenshots, final polish

**Wave E · after Gate D · model: Haiku 5.5 (`claude-haiku-5-5`) is enough; Sonnet 5.5 if the prose needs work · branch `w8-readme` · ~2–3 h**

---

You are the senior engineer writing the public face of the Edmonton Transit (ETS) reliability tracker. Per the spec, the **README is part of the deliverable**: most reviewers spend under a minute on the repo, and that minute is spent at the top of the README. Read `spec.md` ("README and resume positioning" in full, "Known pitfalls", "Licence"), `docs/plan.md`, `docs/feed-findings.md`, `docs/methodology.md`, `docs/runbook.md`, and the final reports of W2, W3, W5 and W7 (ask the lead to paste them if they aren't in the repo).

## Your files
`README.md`, `docs/methodology.md` (polish, keeping W5's facts), `docs/architecture.md`, `docs/screenshots/*`, `frontend/src/content/methodology.md` (sync copy).

## README: exact order (from the spec)
1. **One sentence**: what it does and why. The "is this route always late, or just late today?" framing.
2. **Live URL** (the Pages site). Mention that the data is browsable as static JSON under `/data/` with JSON Schemas in `/data/schema/`.
3. **Screenshot or short GIF** of the route scorecard, and of a trip timeline if it fits. Take fresh ones from production at 1440 px. A GIF under 5 MB.
4. **Architecture in two sentences** plus a diagram: Mermaid in the README, mirrored in `docs/architecture.md`. Two feeds in; one outbound-only collector container on a free host; Neon; GitHub Actions for the weekly import and the nightly rollup + static export; GitHub Pages serving the frontend and the JSON "API" from one origin. Add a sentence on why there is no API server (the API never aggregates at request time, so it was precomputed all the way down to files) and that the project runs at $0/month.
5. **What was hard**: three pitfalls written honestly and concretely, **with the project's real measured numbers** (pull them from `flush_log`, `ctrt report` and the worker reports; never invent them). For example: snapshot dedup ratio, the after-midnight / service-day bug and how it showed up in Gate B, and survivorship bias with the before/after leaderboard change W5 measured. Each one: the problem, how it showed up, the fix, the number. Short paragraphs.
6. **Data source and licence attribution**: the licence line verbatim: `Contains information made available by the City of Edmonton under its Open Data Terms of Use. (W8 confirms the exact attribution wording the City asks for.)` plus links. Weather attribution if W9 has shipped.
7. **The caveat, stated plainly**: delays are the agency's final prediction before arrival, not confirmed actuals; why that's a legitimate proxy; what the low-confidence filter does.
8. **Setup instructions, last**: local Postgres, `uv sync`, `ctrt migrate`, `ctrt import-schedule`, `ctrt collect`, `ctrt rollup`, `ctrt export`, frontend `npm run dev` (it works against the committed fixture data with no backend). Link to `docs/runbook.md` for production.

Badges: CI and deploy status only. No badge wall.

## Also
- Fill in the three resume bullets from the spec with the **real numbers** (observations collected, routes covered, dedup ratio, ranking change) in a short `docs/resume-notes.md` for the lead (not linked from the README).
- Check the site's methodology page and the README for consistency with each other and with `data/meta.json` (on-time window, retention, bands).
- Spelling and link check (`lychee` or a `markdown-link-check` run). Fix broken links.

## Acceptance
- A cold reader understands what it is, sees it running, and sees what was hard within 60 seconds of scrolling.
- Every number in the README can be traced to a query or a report. List the sources in your report.

End with the report format from `docs/plan.md` §6.
