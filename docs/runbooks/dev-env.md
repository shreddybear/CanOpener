# Dev environment

- Python 3.12
- `python3 -m venv .venv && . .venv/bin/activate`
- `pip install duckdb flask pandas`
- Local DB: `data/canopener.duckdb` (created on first `init`; never committed; override with `CANOPENER_DB`)

## CLI

```
python canopy.py init
python canopy.py setup --list                 # coverage choice: what to download
python canopy.py setup estimates grants       # download + ingest chosen sources
python canopy.py ingest hansard --dir /tmp/opencode/hansard_xml   # after: canopy.py setup hansard

# Fresh machine: ./install.sh (or install.bat on Windows)
# = venv + deps + init; `--full` also downloads every auto-fetchable source.
python canopy.py sources
python canopy.py search "Telesat" --entity "Barton" --date-from 2024-01-01
python canopy.py policy preview
python canopy.py policy mark
python canopy.py purge --grace-seconds 86400
```

## Retrieval paths

- Class A (bulk): official bulk files. If the live host is bot-protected from the
  machine (e.g. Cloudflare challenge), an archived copy of the same public file
  (Wayback Machine) is a valid retrieval path. Record `fetch_method` states which
  path was used: `bulk_live` | `bulk_archived` | `on_demand` | `user_supplied`.
- Class B (portal-search-only): on-demand live lookup against the official
  search portal (`search.open.canada.ca`) with the user's consent; results are
  cached locally and follow one-shot retention (removed after N days unless
  flagged Keep). `core/live.py` + `POST /api/live/<section>`.

## Web app

```bash
. .venv/bin/activate
python app.py                 # desktop window (Qt WebEngine); closes = stops
python app.py --server        # headless, LAN-only server (binds the LAN IP)
python app.py --host 0.0.0.0  # every interface (explicit, off by default)
```

The window runs the server in-process on `127.0.0.1:8321` (attaches if one
is already there). `--server` binds the machine's own LAN address (auto-
detected) plus loopback — reachable from the local network, nowhere else.
The window backend needs `runtime/libminizip/` on systems missing
`libminizip.so.1` (some Linux systems, e.g. minimal ARM boxes).

The app holds an exclusive lock on `data/canopener.duckdb` — stop the app
(`kill $(ss -ltnp | grep 8321 | grep -oP 'pid=\K[0-9]+')`, or Ctrl+C) before
running `canopy.py` commands.
