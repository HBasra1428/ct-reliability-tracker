# Test fixtures (Edmonton Transit Service, captured 2026-12-14/15)

| Path | What | Source |
|---|---|---|
| `rt/snap_20261215T001354Z.pb`, `snap_20261215T001424Z.pb`, `snap_20261215T001454Z.pb` | 3 consecutive real GTFS-RT trip-update snapshots (30 s apart; Mon 18:13-18:14 local, PM peak). Each has 1 CANCELED trip, 2 ADDED, 2 DUPLICATED, ~152 SKIPPED stops, ~93 `modified_trip` entities and duplicate entities. | `https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/TripUpdate/TripUpdates.pb` |
| `rt/error_502_edge.html` | A real 502 error body (219 B, from the Calgary edge during its outage). Must be logged as a failed fetch and never decoded. | Calgary host, 2026-12-14 |
| `gtfs-mini/*.txt` | Trimmed static GTFS (no `calendar.txt`: the source has none) holding **every trip referenced by the snapshots** (829) plus two trips with times >= 24:00:00, with their routes, stops, calendar_dates, agency, feed_info. 1.75 MB. | `https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/GTFS/gtfs.zip`, sha256 `7705458b...deb0a`, feed_version `261126_1307` |

Not in the capture, so build synthetically: an **after-midnight trip** (the capture is 18:09-18:54 local). Seven SCHEDULED trips in the snapshots are absent from the zip itself (`34135967 34135968 34635964 34636229 34636406 34636540 34636558`): they are intentional unmatched-trip cases. `*.pb` is binary (`.gitattributes`).

## Regenerate
All commands run from the repo root; deps are throwaway (`uv run --with`), not in `backend/pyproject.toml`. `SPIKE_DIR` is a scratch folder outside the repo; Windows needs `tzdata`.

```powershell
$env:UV_PYTHON_INSTALL_DIR = "C:\Users\<you>\uv-pythons"     # only if uv's default install dir misbehaves
$env:SPIKE_DIR = "C:\Users\<you>\ctrt-spike-scratch"
$r = "uv run --python 3.12 --with gtfs-realtime-bindings --with httpx --with polars --with tzdata python notebooks/spike.py"
Invoke-Expression "$r static"        # download + extract the static zip into $SPIKE_DIR\static\x
Invoke-Expression "$r poll 30 45"    # one snapshot per 30 s into $SPIKE_DIR\snaps (~1 MB each)
# pick 3 consecutive snapshots that contain a CANCELED trip, then:
Invoke-Expression "$r fixtures <snapA.pb> <snapB.pb> <snapC.pb>"   # writes rt\snap_<UTC>.pb and gtfs-mini\
```
New captures will not be byte-identical (the feed is live); the fixtures in git are the reference.

## Related measurements (not fixtures)
Same script, other commands: `sched_per_day` (trips and trip-stops per service date), `obsfrac` (share of scheduled trip-stops seen), `s2` (S2 table sizes in a local Postgres 16, `PG_DSN`), `projection` (retention table). Results: `docs/feed-findings.md`.

## Check
```powershell
uv run --with gtfs-realtime-bindings python -c "import glob; from google.transit import gtfs_realtime_pb2 as r; [print(f, len(m.entity)) for f in glob.glob('backend/tests/fixtures/rt/snap_*.pb') for m in [r.FeedMessage()] if not m.ParseFromString(open(f,'rb').read())]"
```
