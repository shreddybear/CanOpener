# How to add a source

CanOpener reads Canadian federal open-data sources through **connectors**.
This guide walks through adding one, using the [travel](../connectors/travel.py)
connector as the template — a plain official CSV, the most common case.
Pull requests are welcome.

A source is wired up in three places:

1. **A connector** in `connectors/<id>.py` — reads the official file and
   writes records + entities. (Auto-discovered; no registry edit.)
2. **A fetch function** in `core/setup.py` — downloads the official file.
3. **A manifest entry** in `core/setup.py` — ties the two together.

Pick a short lowercase `id` (e.g. `travel`). It becomes the `source_id`
everywhere.

## 1. The connector (`connectors/<id>.py`)

Copy `connectors/travel.py` to `connectors/<id>.py` and change:

- **`SPEC`** — the source's identity. Set `source_id`, a plain
  `display_name`, `source_class` (`A` = bulk file, `B` = on-demand lookup),
  the official `live_url`, and the `license` / `tos_notes`. These strings
  appear in the app's Sources tab, so keep them plain and accurate.
- **`load(self, con)`** — read the official file and insert records.
  - `pd.read_csv(...)` the file (encoding `utf-8-sig`, `dtype=str`,
    `keep_default_na=False`, `na_values=["null", ""]`).
  - Build a stable record id: `'rec-' || substr(sha256('<id>|' || <stable
    columns>), 1, 24)`. Use columns that don't change when the source is
    re-published (a reference number, not a row position).
  - `INSERT INTO records` with the provenance columns in order:
    `record_id, source_id, source_ref, source_url, mirror_url, snapshot_at,
    record_date, capture_date, fetch_method, content_hash, title, amount,
    currency, keep_flag, extra`. `capture_date` is `now()`; `content_hash`
    is a `sha256(...)` of the stable columns; `extra` is `to_json({...})` of
    the human-readable fields.
  - `INSERT INTO entity_mentions` for each searchable entity:
    `record_id, entity_norm, entity_raw, entity_type, role`. Normalize the
    name (usually `UPPER(...)`), skip empties.
  - `DROP TABLE` the temp table at the end.

Keep the provenance promise: every record must trace back to its official
source (`source_url`, `source_ref`, `fetch_method`, `capture_date`).

## 2. The fetch function (`core/setup.py`)

Add a `fetch_<id>(dest, print)` that downloads the official file into
`dest/<filename>`. Follow the existing fetchers: prefer the official
endpoint, verify the file landed (size / `Last-Modified`), and skip if the
file is already cached (`_cached(...)`). Use the helpers already in the
module (`_get_to_file`, `_ckan_resource`, `_wayback`, `_retry`).

```python
def fetch_<id>(dest: pathlib.Path, print=print) -> pathlib.Path:
    if _cached(dest / "<filename>", <min_bytes>, "<id>", print):
        return dest
    url = <official url>
    print(f"  <id>: downloading {url}")
    _get_to_file(url, dest / "<filename>", timeout=1800)
    return dest
```

## 3. The manifest entry (`core/setup.py`)

Add one line to `MANIFEST`:

```python
"<id>": {"note": "<what it is + rough size>", "fetch": fetch_<id>},
```

Add `"long": True` if the download is a long job (it resumes on re-run).

## 4. Where it shows up (optional)

- `DATA_SOURCE_ORDER` — the display order on the Data screen. Add `"<id>"`.
- The preset themes (the list just above `DATA_SOURCE_ORDER`) — group it
  with the sources it belongs to.

## Verify before you open the PR

- `python -m py_compile connectors/<id>.py core/setup.py`
- Run the build for just your source and confirm records land with the
  right provenance:
  `canopy.py setup <id>` (or the app's Data screen → select the source →
  Get).
- Spot-check a few records against the official source.

See `.github/CONTRIBUTING.md` for what makes a good PR.
