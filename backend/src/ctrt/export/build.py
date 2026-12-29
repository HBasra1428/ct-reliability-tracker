"""Build every file in docs/plan.md section 5 from the database."""

import json
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from itertools import groupby
from pathlib import Path

from ctrt.config import Settings
from ctrt.export import queries as q
from ctrt.export.models import write_schemas
from ctrt.export.stats import stats
from ctrt.export.writer import Tree, safe_id
from ctrt.timeutil import day_type, service_day_anchor

MIN_OBS = 500
GROUPS = {  # --only group -> paths it owns
    "meta": ["meta.json"],
    "routes": ["routes.json", "routes"],
    "leaderboard": ["leaderboard"],
    "stops": ["stops"],
    "trips": ["trips"],
    "coverage": ["coverage.json"],
}
# Labels for ctrt.timeutil.time_band, the source of the band edges.
BANDS = [
    (0, "Early morning", "04:00", "07:00"),
    (1, "AM peak", "07:00", "09:00"),
    (2, "Midday", "09:00", "15:00"),
    (3, "PM peak", "15:00", "18:00"),
    (4, "Evening", "18:00", "22:00"),
    (5, "Night", "22:00", "28:00"),
]


def _by(rows, key):
    out = defaultdict(list)
    for r in rows:
        out[key(r)].append(r)
    return out


def scorecard(rows, start: date, end: date) -> dict:
    rows = [r for r in rows if start <= r["service_date"] <= end]
    by_dt = _by(rows, lambda r: day_type(r["service_date"]))
    by_band = _by(rows, lambda r: (day_type(r["service_date"]), r["time_band"]))
    return {
        "from": start,
        "to": end,
        "overall": stats(rows),
        "by_day_type": [{**stats(by_dt[k]).model_dump(), "day_type": k} for k in sorted(by_dt)],
        "by_band": [
            {**stats(by_band[k]).model_dump(), "day_type": k[0], "time_band": k[1]}
            for k in sorted(by_band)
        ],
    }


def _window(rows, last: date, days: int) -> list[dict]:
    return [r for r in rows if r["service_date"] > last - timedelta(days=days)]


def build_routes(tree: Tree, conn, rollup, last: date | None):
    ref = {r["key"]: r for r in q.routes_ref(conn)}
    by_route = _by(rollup, lambda r: r["route_key"])
    for k in by_route.keys() - ref.keys():  # rolled-up route absent from every schedule version
        ref[k] = {"key": k, "short_name": k, "long_name": None, "route_type": None, "color": None}
    items = []
    for key in sorted(ref):
        info = {
            "route_id": key,
            **{f: ref[key][f] for f in ("short_name", "long_name", "route_type", "color")},
        }
        rows = by_route.get(key, [])
        items.append({**info, "last28": stats(_window(rows, last, 28)) if rows else None})
        if rows:
            daily = _by(rows, lambda r: r["service_date"])
            tree.put(
                f"routes/{safe_id(key)}.json",
                "route",
                {
                    "route": info,
                    "windows": {
                        f"{d}d": scorecard(rows, last - timedelta(days=d - 1), last)
                        for d in (7, 28, 90)
                    },
                    "daily": [
                        {**stats(daily[d]).model_dump(), "service_date": d} for d in sorted(daily)
                    ],
                },
            )
    tree.put("routes.json", "routes", items)


def build_leaderboard(tree: Tree, rollup):
    months = _by(rollup, lambda r: r["service_date"].strftime("%Y-%m"))
    index = []
    for month in sorted(months, reverse=True):
        per_route = {k: stats(v) for k, v in _by(months[month], lambda r: r["route_key"]).items()}
        ranked = {k: s for k, s in per_route.items() if s.n >= MIN_OBS}
        # Worst first: lowest on-time, then highest p90, then name (deterministic).
        # p90 None (should not happen at n >= MIN_OBS) sorts last in both lists.
        worst = sorted(
            ranked,
            key=lambda k: (
                ranked[k].on_time_pct,
                ranked[k].p90_delay_secs is None,
                -(ranked[k].p90_delay_secs or 0),
                k,
            ),
        )
        best = sorted(
            ranked,
            key=lambda k: (
                -ranked[k].on_time_pct,
                ranked[k].p90_delay_secs is None,
                ranked[k].p90_delay_secs or 0,
                k,
            ),
        )

        def rows(keys, ranked=ranked):
            return [
                {**ranked[k].model_dump(), "rank": i, "route": k}
                for i, k in enumerate(keys[:10], 1)
            ]

        tree.put(
            f"leaderboard/{month}.json",
            "leaderboard",
            {
                "month": month,
                "min_obs": MIN_OBS,
                "worst": rows(worst),
                "best": rows(best),
                "excluded_low_volume": sorted(per_route.keys() - ranked.keys()),
            },
        )
        index.append({"month": month, "routes_ranked": len(ranked)})
    tree.put("leaderboard/index.json", "leaderboard_index", index)


def build_stops(tree: Tree, conn):
    ref = {s["stop_id"]: s for s in q.stops_ref(conn)}
    tree.put("stops/index.json", "stops_index", list(ref.values()))
    for stop_id, rows in groupby(q.profile_rows(conn), key=lambda r: r["stop_id"]):
        rows = list(rows)
        if stop_id not in ref:
            continue

        def hours(dt, rows=rows):
            return {
                "hours": [
                    {
                        "hour": r["hour"],
                        "n": r["n"],
                        "on_time_pct": round(100 * r["n_on_time"] / r["n"], 1) if r["n"] else None,
                        **{p: r[p] for p in ("p10", "p25", "p50", "p75", "p90")},
                    }
                    for r in rows
                    if r["day_type"] == dt
                ]
            }

        tree.put(
            f"stops/{safe_id(stop_id)}.json",
            "stop",
            {
                "stop": ref[stop_id],
                "window_start": rows[0]["window_start"],
                "window_end": rows[0]["window_end"],
                "routes": sorted({x for r in rows for x in r["route_ids"]}),
                "weekday": hours(0),
                "weekend": hours(1),
            },
        )


def _trip(first, stops, cancelled, max_lead):
    cols = {
        k: [] for k in ("seq", "stop_id", "sched_secs", "delay", "n_updates", "rel", "low_conf")
    }
    final = None
    for s in stops:
        cols["seq"].append(s["stop_sequence"])
        cols["stop_id"].append(s["stop_id"])
        cols["sched_secs"].append(s["scheduled_secs"])
        cols["delay"].append(s["delay_secs"])
        cols["n_updates"].append(s["n_updates"])
        cols["rel"].append(s["stop_rel"])
        cols["low_conf"].append(int(s["lead_secs"] is not None and s["lead_secs"] > max_lead))
        if s["delay_secs"] is not None:
            # A far-ahead prediction is no result: the bus may not have run yet.
            final = None if cols["low_conf"][-1] else s["delay_secs"]
    return {
        "trip_id": first["trip_id"],
        "headsign": first["headsign"],
        "direction_id": first["direction_id"],
        "first_scheduled_secs": cols["sched_secs"][0]
        if cols["sched_secs"]
        else first.get("first_secs"),
        "final_delay_secs": final,
        "cancelled": cancelled,
        "stops": cols,
    }


def build_trips(tree: Tree, conn, s: Settings) -> list[date]:
    days = q.timeline_dates(conn, s.timeline_days)
    for day in days:
        cancelled = {c["trip_idx"]: c for c in q.cancelled_trips(conn, day)}
        routes = defaultdict(list)
        seen = set()
        for (route, trip_idx), stops in groupby(
            q.stream_observations(conn, day), key=lambda r: (r["route_key"], r["trip_idx"])
        ):
            stops = list(stops)
            seen.add(trip_idx)
            routes[route].append(
                _trip(stops[0], stops, trip_idx in cancelled, s.max_pred_lead_secs)
            )
        for idx, c in cancelled.items():
            if idx not in seen:
                routes[c["route_key"]].append(_trip(c, [], True, s.max_pred_lead_secs))
        anchor = service_day_anchor(day, s.agency_tz)
        for route, trips in routes.items():
            tree.put(
                f"trips/{day}/{safe_id(route)}.json",
                "trips",
                {"route": route, "service_date": day, "anchor": anchor, "trips": trips},
            )
    return sorted(days)


def build_meta(tree: Tree, conn, s: Settings, rollup, timeline: list[date]):
    version, flush = q.meta_rows(conn)
    dates = [r["service_date"] for r in rollup]
    tree.put(
        "meta.json",
        "meta",
        {
            "generated_at": datetime.now(UTC),
            "data_start": min(dates, default=None),
            "data_end": max(dates, default=None),
            "last_rollup_date": max(dates, default=None),
            "on_time_window": {"min_secs": s.on_time_min_secs, "max_secs": s.on_time_max_secs},
            "time_bands": [
                {"id": i, "label": label, "start": a, "end": b} for i, label, a, b in BANDS
            ],
            "retention_days": s.retention_days,
            "timeline_days": s.timeline_days,
            "timeline_dates": timeline,
            "schedule_version": version,
            "collector": flush,
        },
    )


def _timeline_from_existing(tree: Tree) -> list[date]:
    p = tree.tmp / "meta.json"
    return (
        [date.fromisoformat(d) for d in json.loads(p.read_text())["timeline_dates"]]
        if p.exists()
        else []
    )


def export(conn, s: Settings, out: Path, only: set[str] | None = None, check: bool = False) -> None:
    only = only or set(GROUPS)
    tree = Tree(out, keep=only != set(GROUPS) and not check)
    prev_timeline = _timeline_from_existing(tree)  # before --only drops meta.json
    try:
        for g in only:
            for rel in GROUPS[g]:
                tree.drop(rel)
        write_schemas(tree.tmp)
        rollup = q.rollup_rows(conn)
        last = max((r["service_date"] for r in rollup), default=None)
        if "routes" in only:
            build_routes(tree, conn, rollup, last)
        if "leaderboard" in only:
            build_leaderboard(tree, rollup)
        if "stops" in only:
            build_stops(tree, conn)
        if "coverage" in only:
            cov = q.coverage_rows(conn)
            for r in cov:  # 0-100 like every other rate in the files
                r["coverage"] = (
                    None if r["coverage"] is None else round(100 * float(r["coverage"]), 1)
                )
            tree.put("coverage.json", "coverage", cov)
        timeline = build_trips(tree, conn, s) if "trips" in only else prev_timeline
        if "meta" in only:
            build_meta(tree, conn, s, rollup, timeline)
        tree.check_budget()
        if check:
            tree.discard()
        else:
            tree.commit()
    except BaseException:
        tree.discard()
        raise
