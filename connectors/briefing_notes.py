from __future__ import annotations

import hashlib
import json
import pathlib
import re
from datetime import datetime

import duckdb

from connectors.base import ConnectorBase, SourceSpec, insert_mentions, insert_records

OGC_HOST = "https://open.canada.ca"


def _clean(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def _iso(v) -> str | None:
    s = _clean(v)[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    return None


class BriefingNotesConnector(ConnectorBase):
    """Briefing notes — the proactive-disclosure list of every briefing note
    prepared for ministers / the PM (title, date, addressee, originating
    department, action required). 170k+ notes. The "what was the government
    briefed on" search.
    """

    SPEC = SourceSpec(
        source_id="briefing_notes",
        display_name="Briefing notes — prepared for ministers & the PM (proactive disclosure)",
        source_class="A",
        live_url=f"{OGC_HOST}/data/en/dataset/ee9bd7e8-90a5-45db-9287-85c8cf3589b6",
        mirror_url="",
        license="Open Government Licence - Canada",
        tos_notes="Proactive Disclosure — Briefing Note Titles and Numbers (central list).",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        import pandas as pd

        f = self.dir / "briefing_notes.csv"
        if not f.exists():
            raise SystemExit("briefing_notes: briefing_notes.csv missing in " + str(self.dir))
        df = pd.read_csv(f, dtype=str, keep_default_na=False, encoding="utf-8-sig")
        if df.empty:
            return

        now = datetime.now()
        url = f"{OGC_HOST}/data/en/dataset/ee9bd7e8-90a5-45db-9287-85c8cf3589b6"
        rows = []
        ents = []
        key_count: dict = {}
        for row in df.itertuples(index=False):
            g = row._asdict() if hasattr(row, "_asdict") else {}
            def pick(*names):
                for n in names:
                    if n in g:
                        return _clean(g[n])
                return ""

            ref = pick("tracking_number", "Tracking Number")
            title = pick("title_en", "Title EN", "Title")
            if not ref and not title:
                continue
            rdate = _iso(pick("date_received", "Date Received"))
            stored_title = title or "(untitled note)"
            sector = pick("originating_sector_en", "Originating Sector EN")
            addressee = pick("addressee", "Addressee")
            action = pick("action_required", "Action Required")
            org = pick("owner_org_title", "Owner Org Title")
            org_id = pick("owner_org", "Owner Org")
            # B19: the id is built from the note's own content, not its row
            # position — the row index used to be in the key, so any
            # re-ingest that reordered the file re-keyed every note and
            # orphaned the groups / watch hits / keep flags pointing at the
            # old ids. Two identical notes share one content key, so a
            # per-key counter gives the later rows |2, |3 in file order
            # (first occurrence keeps today's key; existing ids unchanged)
            base_key = "briefing_notes|" + "|".join([ref, stored_title, rdate or "", addressee, sector, org])
            n = key_count.get(base_key, 0) + 1
            key_count[base_key] = n
            key = base_key if n == 1 else f"{base_key}|{n}"
            rid = "rec-" + hashlib.sha256(key.encode()).hexdigest()[:24]
            extra = {
                "title_fr": pick("title_fr", "Title FR"),
                "originating_sector": sector,
                "addressee": addressee,
                "action_required": action,
                "owner_org": org,
                "owner_org_id": org_id,
            }
            extra = {k: v for k, v in extra.items() if v}
            rows.append(
                (rid, "briefing_notes", ref or None, url, self.mirror_url or None, None, rdate,
                 now, self.fetch_method, hashlib.sha256(key.encode()).hexdigest(),
                 stored_title, None, None, False, json.dumps(extra))
            )
            if addressee:
                ents.append((rid, addressee.upper(), addressee, "person", "addressee"))
            if sector:
                ents.append((rid, sector.upper(), sector, "org", "originating_sector"))
            if org:
                ents.append((rid, org.upper(), org, "org", "owner_org"))
        if rows:
            insert_records(con, rows)
        if ents:
            insert_mentions(con, ents)

    def lookup(self, dsl: dict):
        raise NotImplementedError("briefing_notes is class A (bulk)")
