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


class OgcCatalogConnector(ConnectorBase):
    """Open Government of Canada — the catalogue of all federal open datasets.

    A metadata index of every dataset published on open.canada.ca (tens of
    thousands). One record per dataset: title, description, publishing
    organization, tags, and resource count. This is the "find which federal
    data exists about X" search.
    """

    SPEC = SourceSpec(
        source_id="ogc_catalog",
        display_name="Open Government of Canada — dataset catalogue",
        source_class="A",
        live_url=f"{OGC_HOST}/data/en/",
        mirror_url="",
        license="Open Government Licence - Canada (metadata)",
        tos_notes="CKAN package enumeration of the Open Government Catalogue; live fetch.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        f = self.dir / "ogc-packages.json"
        if not f.exists():
            raise SystemExit("ogc_catalog: ogc-packages.json missing in " + str(self.dir))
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
            key = f"ogc_catalog|{pid}"
            rid = "rec-" + hashlib.sha256(key.encode()).hexdigest()[:24]
            extra = {
                "organization": org,
                "description": desc[:600],
                "tags": ", ".join(tags[:12]),
                "resources": p.get("n_resources") or 0,
                "modified": modified[:10] if modified else "",
                "created": created[:10] if created else "",
            }
            extra = {k: v for k, v in extra.items() if v not in ("", None, 0)}
            rows.append(
                (rid, "ogc_catalog", pid, f"{OGC_HOST}/data/en/dataset/{pid}",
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
        raise NotImplementedError("ogc_catalog is class A (bulk)")
