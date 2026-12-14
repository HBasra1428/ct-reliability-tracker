# Test fixtures

**Status: not yet generated.** The realtime feed was unreachable from the spike machine, so `rt/` and `gtfs-mini/` are empty. No synthetic stand-ins were created.

## How they are made (once the feed is reachable)
All from `notebooks/spike.py` (throwaway deps, outside `backend/pyproject.toml`):

```powershell
$env:UV_PYTHON_INSTALL_DIR="C:\Users\<you>\uv-pythons"; $env:SPIKE_DIR="<scratch dir outside the repo>"
$run = "uv run --python 3.12 --with gtfs-realtime-bindings --with httpx --with polars --with tzdata python notebooks/spike.py"
Invoke-Expression "$run static"      # download + extract the static zip into $SPIKE_DIR\static\x
Invoke-Expression "$run poll 30 45"  # save every snapshot to $SPIKE_DIR\snaps
Invoke-Expression "$run fixtures <snap1.pb> <snap2.pb> <snap3.pb>"   # copies to rt/snap_<UTC>.pb, builds gtfs-mini/
```
`gtfs-mini` holds every trip referenced by the chosen snapshots plus two after-midnight trips (times >= 24:00:00), with matching routes, stops, calendar and calendar_dates. `*.pb` files are binary (`.gitattributes`).
