from __future__ import annotations

import hashlib
import json
import pathlib
import re
from datetime import datetime

import duckdb

from connectors.base import ConnectorBase, SourceSpec

OGC_HOST = "https://open.canada.ca"


def _clean(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


class StatsCanConnector(ConnectorBase):
    """Statistics Canada — the searchable catalogue of Stats Can datasets.

    A metadata index of every Statistics Canada dataset published on the open
    portal (10,000+ datasets: time series back to the 1970s, surveys, census,
    economic accounts). One record per dataset: title, description, subject,
    tags, vintage/modified date, and the canonical data URL. This is the
    "what does Stats Can have on X" search — e.g. 'affordability', 'immigration'.

    The underlying time-series values are fetched on demand from the dataset's
    data URL (the Stats Can site itself is WAF-walled, so the catalog is built
    from the open CKAN mirror, which is authoritative and current).
    """

    SPEC = SourceSpec(
        source_id="statscan",
        display_name="Statistics Canada — dataset catalogue (time series back to the 1970s)",
        source_class="A",
        live_url=f"{OGC_HOST}/data/en/organization/statcan",
        mirror_url="",
        license="Open Government Licence - Canada (metadata); Stats Can data per its terms",
        tos_notes="CKAN enumeration of the Statistics Canada organization; live fetch.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        f = self.dir / "statscan-packages.json"
        if not f.exists():
            raise SystemExit("statscan: statscan-packages.json missing in " + str(self.dir))
        pkgs = json.loads(f.read_bytes().decode("utf-8", "ignore"))
        now = datetime.now()
        rows = []
        ents = []
        for p in pkgs:
            pid = _clean(p.get("id"))
            if not pid:
                continue
            title = _clean(p.get("title"))
            if not title:
                continue
            org = _clean(p.get("organization"))
            desc = _clean(p.get("notes"))
            tags = [t for t in (p.get("tags") or []) if _clean(t)]
            modified = _clean(p.get("modified"))
            created = _clean(p.get("created"))
            rec_date = (modified or created or "")[:10] or None
            key = f"statscan|{pid}"
            rid = "rec-" + hashlib.sha256(key.encode()).hexdigest()[:24]
            extra = {
                "organization": org,
                "description": desc[:600],
                "tags": ", ".join(tags[:16]),
                "resources": p.get("n_resources") or 0,
                "modified": modified[:10] if modified else "",
                "created": created[:10] if created else "",
                "subject": _clean(p.get("subject")),
            }
            extra = {k: v for k, v in extra.items() if v not in ("", None, 0)}
            rows.append(
                (rid, "statscan", pid, f"{OGC_HOST}/data/en/dataset/{pid}",
                 self.mirror_url or None, None, rec_date, now, self.fetch_method,
                 hashlib.sha256(key.encode()).hexdigest(), title, None, None, False,
                 json.dumps(extra))
            )
            if org:
                ents.append((rid, org.upper(), org, "org", "publisher"))
        if rows:
            con.executemany(
                """
                INSERT INTO records
                (record_id, source_id, source_ref, source_url, mirror_url, snapshot_at,
                 record_date, capture_date, fetch_method, content_hash, title, amount, currency, keep_flag, extra)
                 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                rows,
            )
        if ents:
            con.executemany(
                "INSERT INTO entity_mentions (record_id, entity_norm, entity_raw, entity_type, role) VALUES (?,?,?,?,?)",
                ents,
            )

    def lookup(self, dsl: dict):
        raise NotImplementedError("statscan is class A (bulk)")
