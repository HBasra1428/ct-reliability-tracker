"""ctrt export: stats maths, file names, exact JSON from hand-built rows, atomic write, budget."""

import json
from datetime import date
from pathlib import Path
from urllib.parse import unquote

import pytest

from ctrt.config import Settings
from ctrt.export import build, writer
from ctrt.export import queries as q
from ctrt.export.models import ADAPTERS, write_schemas
from ctrt.export.stats import stats
from ctrt.export.writer import BudgetError, safe_id
from ctrt.rollup.hist import percentile

ROOT = Path(__file__).resolve().parents[2]
VECTORS = json.loads((ROOT / "frontend/src/lib/safeId.test-vectors.json").read_text("utf-8"))


def h(**bins):
    out = [0] * 42
    for i, c in bins.items():
        out[int(i[1:])] = c
    return out


def row(**kw):
    base = dict(n=0, n_on_time=0, n_early=0, n_late=0, n_low_conf=0, delay_hist=h(),
                trips_scheduled=0, trips_observed=0, trips_cancelled=0, coverage=0,
                in_feed=True)  # fmt: skip
    return base | kw


# ---- stats ----------------------------------------------------------------------------------


def test_merged_percentiles_equal_hand_calculation():
    # Day A: 10 delays in [120,180) (bin 13); day B: 10 in [180,240) (bin 14). Merged n = 20.
    # p50: target 10 is the top of bin 13 -> 180. p90: target 18 -> 8/10 into bin 14 = 180 + 48.
    s = stats([row(n=10, delay_hist=h(b13=10)), row(n=10, delay_hist=h(b14=10))])
    assert (s.p50_delay_secs, s.p90_delay_secs) == (180, 228)


def test_percentile_overflow_bins_use_their_finite_edge():
    assert percentile(h(b0=5), 0.5) == -600
    assert percentile(h(b41=5), 0.5) == 1800


def test_rates_come_from_sums_and_coverage_is_trip_weighted():
    s = stats([
        row(n=600, n_on_time=540, n_early=10, n_late=50, trips_scheduled=10, trips_observed=9,
            trips_cancelled=1, coverage="0.9", delay_hist=h(b13=600)),
        row(n=600, n_on_time=480, n_early=20, n_late=100, trips_scheduled=30, trips_observed=20,
            trips_cancelled=2, coverage="0.5", delay_hist=h(b14=600)),
    ])  # fmt: skip
    assert (s.on_time_pct, s.early_pct, s.late_pct) == (85.0, 2.5, 12.5)
    assert s.cancel_rate == 7.5  # 3/40: not an average of rows
    assert s.coverage == 60.0  # (0.9*10 + 0.5*30) / 40


def test_missing_rate_ignores_bands_the_collector_did_not_cover():
    covered = row(trips_scheduled=20, trips_observed=17, trips_cancelled=1, coverage="0.95")
    down = row(trips_scheduled=100, trips_observed=0, coverage="0.949")
    assert stats([covered, down]).missing_rate == 10.0  # 2/20, not 102/120
    assert stats([down]).missing_rate is None  # unknown, not 100% or 0%


def test_missing_rate_is_null_only_for_routes_never_in_the_feed(db):
    for key, day, observed in (("LRT", 14, 0), ("5", 13, 9), ("5", 14, 0)):
        db.execute(
            "insert into route_daily_rollup values"
            " (%s,%s,1,0,0,0,0,0,0,null,null,%s::smallint[],10,%s,0,1)",
            (date(2026, 12, day), key, h(), observed),
        )
    got = {(r["route_key"], r["service_date"].day): stats([r]) for r in q.rollup_rows(db)}
    assert got["LRT", 14].missing_rate is None
    assert got["5", 14].missing_rate == 100.0  # seen on another day: really missing


def test_empty_gives_nulls_not_zeros():
    s = stats([row(trips_scheduled=0)])
    assert s.n == 0
    assert all(
        getattr(s, f) is None
        for f in ("on_time_pct", "early_pct", "late_pct", "p50_delay_secs", "p90_delay_secs",
                  "cancel_rate", "missing_rate", "coverage")
    )  # fmt: skip


# ---- safe_id --------------------------------------------------------------------------------


@pytest.mark.parametrize("v", VECTORS, ids=lambda v: v["id"] or "empty")
def test_safe_id_vectors_and_round_trip(v):
    assert safe_id(v["id"]) == v["safe"]
    assert unquote(v["safe"]) == v["id"]


def test_committed_schema_is_current(tmp_path):
    write_schemas(tmp_path)
    for name in ADAPTERS:
        f = f"schema/{name}.schema.json"
        assert read(tmp_path / f) == read(ROOT / "backend" / f), (
            f"{f} is stale: run `uv run ctrt export --schema-only --out .` in backend/"
        )


# ---- database -------------------------------------------------------------------------------

D = date(2026, 12, 14)


def seed(db):
    vid = db.execute(
        "insert into schedule_version (feed_hash, source_url, start_date, end_date)"
        " values ('x', 'u', '2026-12-01', '2027-01-31') returning id"
    ).fetchone()[0]
    db.execute(
        "insert into route (version_id, route_id, short_name, long_name, route_type, color)"
        " values (%s,'1-20800','1','Downtown','3','FF0000'), (%s,'2','2','Other',3,null)",
        (vid, vid),
    )
    for sid in ("S1", "S2", "S3"):
        db.execute(
            "insert into stop (version_id, stop_id, name) values (%s,%s,%s)", (vid, sid, sid)
        )
    idx = {}
    for tid, rid, head in (("T1", "1-20800", "Downtown"), ("T2", "2", "Mall")):
        idx[tid] = db.execute(
            "insert into trip (version_id, trip_id, route_id, service_id, direction_id, headsign)"
            " values (%s,%s,%s,'wk',0,%s) returning trip_idx",
            (vid, tid, rid, head),
        ).fetchone()[0]
        db.execute(
            "insert into trip_schedule select %s, '{1,2,3}', array_agg(stop_idx order by stop_id),"
            " '{28800,29400,30000}' from stop where version_id = %s",
            (idx[tid], vid),
        )
    obs = [(1, 120, 0, 28620), (2, 700, 0, 29200), (3, None, 1, 0)]  # stop 2 predicted 900 s ahead
    for seq, delay, rel, seen in obs:
        db.execute(
            "insert into observation (service_date, trip_idx, stop_sequence, delay_secs, stop_rel,"
            " last_seen_secs) values (%s,%s,%s,%s,%s,%s)",
            (D, idx["T1"], seq, delay, rel, seen),
        )
    db.execute(
        "insert into trip_cancellation (service_date, trip_idx, first_seen_at, last_seen_at)"
        " values (%s,%s,now(),now())",
        (D, idx["T2"]),
    )

    def rollup(day, key, band, n, on, early, late, hist, sched, obs_, canc, cov):
        db.execute(
            "insert into route_daily_rollup values"
            " (%s,%s,%s,%s,%s,%s,%s,0,0,null,null,%s::smallint[],"
            "%s,%s,%s,%s)",
            (day, key, band, n, on, early, late, hist, sched, obs_, canc, cov),
        )

    rollup(date(2026, 12, 12), "1", 1, 600, 540, 10, 50, h(b13=600), 10, 9, 1, "0.9")  # Saturday
    rollup(D, "1", 1, 600, 480, 20, 100, h(b14=600), 10, 8, 1, "0.5")
    rollup(D, "2", 1, 1200, 1020, 30, 150, h(b13=600, b14=600), 20, 17, 2, "0.7")
    rollup(D, "3", 1, 10, 10, 0, 0, h(b13=10), 1, 1, 0, "1.0")
    db.execute(
        "insert into stop_hour_profile values ('S1',0,8,'2026-11-17','2026-12-14',40,30,"
        "-60,0,30,90,200,'{1}')"
    )
    db.execute("insert into daily_coverage values (%s, 0.987, 5, 3, 1418, 1440)", (D,))
    db.execute("insert into flush_log values (now(),1,1,1,1,0,0,5,true,null)")


def read(p: Path):
    return json.loads(p.read_text("utf-8"))


@pytest.fixture
def out(db, tmp_path):
    seed(db)
    dest = tmp_path / "data"
    build.export(db, Settings(), dest)
    return dest


def test_meta_exact(out):
    m = read(out / "meta.json")
    assert m.pop("generated_at")
    c = m.pop("collector")
    assert c["flush_ok_24h_pct"] == 100.0 and c["last_flush_at"]
    assert m["schedule_version"].pop("id")
    assert m == {
        "data_start": "2026-12-12", "data_end": "2026-12-14", "last_rollup_date": "2026-12-14",
        "on_time_window": {"min_secs": -60, "max_secs": 300},
        "time_bands": [{"id": 0, "label": "Early morning", "start": "04:00", "end": "07:00"},
                       {"id": 1, "label": "AM peak", "start": "07:00", "end": "09:00"},
                       {"id": 2, "label": "Midday", "start": "09:00", "end": "15:00"},
                       {"id": 3, "label": "PM peak", "start": "15:00", "end": "18:00"},
                       {"id": 4, "label": "Evening", "start": "18:00", "end": "22:00"},
                       {"id": 5, "label": "Night", "start": "22:00", "end": "28:00"}],
        "retention_days": 10, "timeline_days": 7, "timeline_dates": ["2026-12-14"],
        "schedule_version": {"start_date": "2026-12-01", "end_date": "2027-01-31"},
    }  # fmt: skip


def test_route_file_and_routes_list(out):
    r = read(out / "routes/1.json")
    assert r["route"] == {"route_id": "1", "short_name": "1", "long_name": "Downtown",
                          "route_type": 3, "color": "FF0000"}  # fmt: skip
    w = r["windows"]["28d"]
    assert (w["from"], w["to"]) == ("2026-11-17", "2026-12-14")
    assert w["overall"] == {
        "n": 1200, "on_time_pct": 85.0, "early_pct": 2.5, "late_pct": 12.5,
        "p50_delay_secs": 180, "p90_delay_secs": 228, "trips_scheduled": 20, "trips_observed": 17,
        "trips_cancelled": 2, "cancel_rate": 10.0, "missing_rate": None, "coverage": 70.0,
        "n_low_conf": 0,
    }  # fmt: skip
    assert [(d["day_type"], d["on_time_pct"]) for d in w["by_day_type"]] == [(0, 80.0), (1, 90.0)]
    assert [d["service_date"] for d in r["daily"]] == ["2026-12-12", "2026-12-14"]
    assert "7d" in r["windows"] and "90d" in r["windows"]
    routes = {x["route_id"]: x for x in read(out / "routes.json")}
    assert routes["1"]["last28"] == w["overall"]
    assert routes["2"]["short_name"] == "2" and not (out / "routes/1-20800.json").exists()


def test_leaderboard_min_obs_and_tie_break(out):
    lb = read(out / "leaderboard/2026-12.json")
    assert (lb["month"], lb["min_obs"]) == ("2026-12", 500)
    assert lb["excluded_low_volume"] == ["3"]
    # Routes 1 and 2 tie on on_time_pct (85.0) and p90 (228): the route name decides.
    assert [r["route"] for r in lb["worst"]] == ["1", "2"]
    assert [r["rank"] for r in lb["best"]] == [1, 2]
    assert all(r["cancel_rate"] is not None for r in lb["worst"])
    assert read(out / "leaderboard/index.json") == [{"month": "2026-12", "routes_ranked": 2}]


def test_trips_file_exact_and_cancelled_only_trip(out):
    assert read(out / "trips/2026-12-14/1.json") == {
        "route": "1", "service_date": "2026-12-14", "anchor": "2026-12-14T06:00:00Z",
        "trips": [{
            "trip_id": "T1", "headsign": "Downtown", "direction_id": 0,
            # stop 2 is only a far-ahead prediction, so the trip has no final delay
            "first_scheduled_secs": 28800, "final_delay_secs": None, "cancelled": False,
            "stops": {"seq": [1, 2, 3], "stop_id": ["S1", "S2", "S3"],
                      "sched_secs": [28800, 29400, 30000], "delay": [120, 700, None],
                      "n_updates": [1, 1, 1], "rel": [0, 0, 1], "low_conf": [0, 1, 0]},
        }],
    }  # fmt: skip
    t = read(out / "trips/2026-12-14/2.json")["trips"][0]
    assert (t["cancelled"], t["first_scheduled_secs"], t["stops"]["seq"]) == (True, 28800, [])


def test_stops_and_coverage(out):
    s = read(out / "stops/S1.json")
    assert s["routes"] == ["1"] and s["weekend"] == {"hours": []}
    assert s["weekday"]["hours"] == [
        {"hour": 8, "n": 40, "on_time_pct": 75.0, "p10": -60, "p25": 0, "p50": 30,
         "p75": 90, "p90": 200}
    ]  # fmt: skip
    assert not (out / "stops/S2.json").exists()
    assert len(read(out / "stops/index.json")) == 3
    assert read(out / "coverage.json") == [
        {"service_date": "2026-12-14", "coverage": 98.7, "gap_minutes": 5, "longest_gap_minutes": 3}
    ]


def test_every_written_file_round_trips_through_its_model(out):
    kinds = {"meta.json": "meta", "routes.json": "routes", "coverage.json": "coverage"}
    for f in out.rglob("*.json"):
        rel = f.relative_to(out).as_posix()
        kind = kinds.get(rel) or {
            "routes": "route", "stops": "stop", "trips": "trips", "schema": None,
            "leaderboard": "leaderboard_index" if f.name == "index.json" else "leaderboard",
        }[rel.split("/")[0]]  # fmt: skip
        if rel == "stops/index.json":
            kind = "stops_index"
        if kind:
            ADAPTERS[kind].validate_json(f.read_bytes())
    assert b", " not in (out / "routes.json").read_bytes()  # compact


def test_failed_export_leaves_old_tree_untouched(db, tmp_path, monkeypatch):
    seed(db)
    dest = tmp_path / "data"
    dest.mkdir()
    (dest / "old.json").write_text("old")
    monkeypatch.setattr(
        build, "build_stops", lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    with pytest.raises(RuntimeError):
        build.export(db, Settings(), dest)
    assert [p.name for p in tmp_path.iterdir()] == ["data"]
    assert (dest / "old.json").read_text() == "old"


def test_over_budget_fails_and_check_writes_nothing(db, tmp_path, monkeypatch):
    seed(db)
    dest = tmp_path / "data"
    monkeypatch.setattr(writer, "MAX_TOTAL_BYTES", 100)
    with pytest.raises(BudgetError):
        build.export(db, Settings(), dest)
    assert not dest.exists()
    monkeypatch.setattr(writer, "MAX_TOTAL_BYTES", 10**9)
    build.export(db, Settings(), dest, check=True)
    assert not dest.exists() and [p.name for p in tmp_path.iterdir()] == []


def test_single_file_limit(db, tmp_path, monkeypatch):
    seed(db)
    monkeypatch.setattr(writer, "MAX_FILE_BYTES", 50)
    with pytest.raises(BudgetError):
        build.export(db, Settings(), tmp_path / "data")


def test_empty_database_gives_valid_files(db, tmp_path):
    build.export(db, Settings(), tmp_path / "data")
    assert read(tmp_path / "data/routes.json") == []
    assert read(tmp_path / "data/meta.json")["last_rollup_date"] is None


def test_only_keeps_other_groups(out, db):
    (out / "extra.json").write_text("{}")
    build.export(db, Settings(), out, only={"coverage"})
    assert (out / "extra.json").exists() and (out / "routes/1.json").exists()
    assert read(out / "meta.json")["timeline_dates"] == ["2026-12-14"]
