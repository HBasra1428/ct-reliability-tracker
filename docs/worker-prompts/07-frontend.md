# W7: Frontend dashboard (React + Vite + TypeScript + Tailwind)

**Wave D · parallel with W5 and W6 · needs Gate C passed · model: Sonnet 5.5 (`claude-sonnet-5-5`) · branch `w7-frontend` · ~8 h**

---

You are the senior frontend engineer for the Edmonton Transit (ETS) reliability tracker, a site that answers *"is this route always late, or just late today?"*. Read `spec.md` ("What it is", "Features", the "Deliberately excluded" list, "README and resume positioning", the caveat paragraph) and `docs/plan.md` §1 (charts decision) and **§5 (static API contract)**. There is no API server: the data is static JSON files that W6's nightly export writes into `frontend/dist/data/`, served by GitHub Pages from the same origin as the site (plan §1 D7, §2 build contract). W6 is building the export at the same time, so build against hand-written fixture files first and switch to a real export at the end.

**Spec rule: one view done properly before starting the next.** Build order: (1) Route scorecard → (2) Leaderboard (home) → (3) Stop drill-down → (4) Single-trip timeline → (5) Methodology page. Don't scaffold all five shallowly.

## Your files
`frontend/**` and `.github/workflows/frontend-ci.yml`. **Deployment is W6's `publish.yml`**, which runs `npm run build` and then drops `data/` into `dist/`. Your contract: `npm run build` outputs a working static site to `frontend/dist/` and makes no network calls at build time.

## Stack and setup
- Vite + React 18+ + TypeScript (strict) + Tailwind. **Observable Plot** (`@observablehq/plot`) for every chart, wrapped in one small `<PlotFigure options=… />` component that renders into a ref and cleans up. Swap to Recharts only if the lead says so.
- Data: `@tanstack/react-query` for fetching and caching. Routing: React Router with **HashRouter** (GitHub Pages has no SPA fallback, and hash URLs keep deep links shareable: `/#/route/201`).
- Types: generate from the JSON Schemas W6 commits at `backend/schema/*.schema.json` with `json-schema-to-typescript` (`npm run gen:types`). **No hand-written response types.** If the schemas don't exist yet, write `src/data/contract.ts` by hand from plan §5 and replace it once W6 commits them.
- Data client `src/data/client.ts`: `getJSON<T>(path)` fetches `${import.meta.env.BASE_URL}data/${path}`, plus one typed helper per §5 file (`getMeta()`, `getRoute(id)`, `getLeaderboard(month)`, `getStopIndex()`, `getStop(id)`, `getTrips(date, routeId)`, `getCoverage()`). Implement `safeId()` in TypeScript and test it against W6's shared vectors in `src/lib/safeId.test-vectors.json` (create the file from §5 if W6 hasn't yet).
- Fixtures: realistic hand-written JSON in `frontend/public/data/` that matches §5 exactly (plausible Edmonton numbers, a route with a high cancellation rate, a stop with an after-midnight hour 24, a low-coverage day, and one trips file). Vite serves them in dev, so the dev server needs no backend at all. **Exclude `public/data/` from the production build** (a small Vite plugin or a post-build delete), so real data from the export never collides with fixtures. Tests read the same fixtures.
- Search is client-side: route search over `routes.json`, stop search over `stops/index.json` (lazy-loaded the first time the search box is focused; a simple normalised substring and prefix match on name and code is enough).
- The realtime feed is plain HTTP, so never call it from the browser (spec's sixth pitfall). The `data/` files are the only data source.
- `vite.config.ts` `base: '/ct-reliability-tracker/'` (confirm the repo name with the lead).

## Views

1. **Route scorecard** `/#/route/:routeId`: the hero view, so polish it.
   - Header: route short and long name, a coloured badge, a window toggle 7 / 28 / 90 days (default 28) that switches between the precomputed `windows` in the route file. There are no arbitrary date ranges, because the export precomputes these three.
   - KPI tiles: on-time %, median delay, p90 delay, **cancellation rate**, missing-trip rate, each with one-line plain-English help. Show coverage if < 95% ("collector was down for part of this period").
   - A weekday vs weekend × time-band grid of on-time % (heatmap or small multiples).
   - Daily on-time % line with cancellation rate as a second series or a strip below. Mark low-coverage days visibly (hatched or greyed) so downtime isn't mistaken for good service.
2. **Home / leaderboard** `/#/`: one-sentence pitch, the 10 worst routes this month (toggle best/worst, month picker), each row with on-time %, cancel rate, p90, n, linked to its scorecard. Route search box. "Data since <date>, last updated <date>" from `meta.json`. If `meta.collector.last_flush_at` is older than 2 hours at export time, show a quiet banner saying the collector is catching up.
3. **Stop drill-down** `/#/stop/:stopId`: stop search (client-side), weekday/weekend toggle, a **box-plot-style chart by hour** (p10–p90 whiskers, p25–p75 box, p50 tick) from `stops/{id}.json`, on-time % by hour, and the routes serving the stop. Label hours ≥ 24 as "00:xx (after midnight)". Show "not enough data" for missing hours instead of zero.
4. **Single-trip timeline** `/#/trip/:serviceDate/:routeId/:tripId`, reached from a route page's "trips on <date>" list (date picker limited to `meta.timeline_dates`; one `trips/{date}/{route}.json` file holds every trip of that route and day). Unpack the columnar `stops`; scheduled time = `anchor + sched_secs`. Chart: x = stop order (stop names from the stop index on hover), y = delay in minutes, a shaded on-time band from `meta.json`, low-confidence points hollow, skipped stops marked. Caption in words: "Left 2 min late, lost 6 min between X and Y, arrived 7 min late." This is the best interview demo, so make it read like a story. For dates older than `timeline_days`, say that per-trip detail is kept for N days while route statistics go back to the start.
5. **Methodology** `/#/methodology`: render `docs/methodology.md` content (copy it into `src/content/` at build time or import it as raw markdown). Must include the prediction-proxy caveat, the on-time window, time bands, and how cancellations and coverage work.

## Everywhere
- Footer, verbatim: `Contains information made available by the City of Edmonton under its Open Data Terms of Use. (W8 confirms the exact attribution wording the City asks for.)` with a link to the licence, plus a link to the methodology page and the GitHub repo.
- Loading skeletons, error states with retry, empty states that explain why (e.g. "route didn't run on weekends").
- Responsive down to 375 px. Keyboard-navigable. Charts get `aria-label` summaries and a "view as table" toggle. Colour-blind-safe palette (don't use red/green alone for on-time/late). Respect `prefers-color-scheme`.
- Times shown in America/Edmonton regardless of the viewer's timezone. Delays shown as `+3:20` / `−0:45`.
- Out of scope, on purpose: live arrival predictions, accounts, maps-as-a-feature (a small static stop map is fine only if it's cheap).

## Tests and CI
- Vitest + Testing Library: formatters (delay, after-midnight hours), the Stats → tile mapping (including null when n = 0), and one render test per view against the fixtures (mock `fetch` to serve `public/data/`), the columnar unpacker, and `safeId` against the shared vectors.
- `frontend-ci.yml`: `npm ci`, `npm run lint` (ESLint + typescript-eslint), `tsc --noEmit`, `vitest run`, `vite build`.
- No deploy workflow here; W6's `publish.yml` deploys. Make sure `npm run build` works from a clean checkout with no env vars.

## Acceptance
- With fixtures: all five views work and look finished at 375 px and 1440 px. Attach screenshots of each in your report (save them under `docs/screenshots/`; W8 uses them).
- Against a real export (run `uv run ctrt export --out frontend/dist/data` against the Neon `dev` branch, then `npx vite preview`), and then on the live Pages site after `publish.yml`: the scorecard for 3 real routes and one trip timeline render with real data. The browser console is clean, and no request leaves the site's origin.
- Lighthouse performance and accessibility ≥ 90 on the home page (report the scores).
- Bundle: initial JS < 250 KB gzip (Plot is tree-shakeable; lazy-load the stop and trip views). Initial data load on home < 200 KB gzip (`meta.json` + `routes.json` + one leaderboard file).

End with the report format from `docs/plan.md` §6.
