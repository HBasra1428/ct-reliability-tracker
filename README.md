# Edmonton Transit (ETS) reliability tracker

Is this route always late, or just late today? This project archives Edmonton Transit Service's GTFS-Realtime feed and publishes historical on-time performance, which the official app does not show.

*(Stub. The full README is written in a later wave. See [`spec.md`](spec.md) and [`docs/plan.md`](docs/plan.md).)*

The project was first built for Calgary Transit. It switched to Edmonton on 2026-12-14 after Calgary's realtime feed went down for more than a day. The pipeline is agency-neutral: the feed, schedule and time zone are settings (`FEED_URL`, `SCHEDULE_URL`, `AGENCY_TZ`).

Backend setup and tests: [`backend/README.md`](backend/README.md).

Contains information made available by the City of Edmonton under its Open Data Terms of Use. *(Exact attribution wording to be confirmed in W8.)*
