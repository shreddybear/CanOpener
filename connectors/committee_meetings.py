from __future__ import annotations

import hashlib
import json
import pathlib
import re
from datetime import datetime

import duckdb

from connectors.base import ConnectorBase, SourceSpec

SOURCE_ID = "committee_meetings"


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


class CommitteeMeetingsConnector(ConnectorBase):
    """Committee meetings, current parliament session (2025 to present).

    Input: the Library of Parliament's public daily meeting feed
    (FilteredMeetings HTML, one file per calendar day). One record per
    committee meeting: committee, date, time, subject matter, video link.
    """

    SPEC = SourceSpec(
        source_id=SOURCE_ID,
        display_name="Committee meetings (current session, 2025 to present)",
        source_class="A",
        live_url="https://www.ourcommons.ca/Committees/en/Meetings",
        mirror_url="",
        license="Committee meetings — Library of Parliament (Canada)",
        tos_notes="Public daily meeting feed of the House of Commons committee site; live fetch, one request per calendar day.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        now = datetime.now()
        rows = []
        ents = []
        for f in sorted(self.dir.glob("*.html")):
            m = re.match(r"^(\d{4}-\d{2}-\d{2})\.html$", f.name)
            if not m:
                continue
            day = m.group(1)
            try:
                html = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for block in re.split(r'<div class="accordion-item meeting-item', html)[1:]:
                mid = re.search(r'id="meeting-item-(\d+)"', block)
                meeting_id = mid.group(1) if mid else ""
                acronym = re.search(r'meeting-acronym">([^<]+)<', block)
                acronym = _clean(acronym.group(1)) if acronym else ""
                full = re.search(r'data-title="([^"]+\([^)]+\))"', block)
                full = _clean(full.group(1)) if full else ""
                committee = full or acronym
                times = re.findall(r'<time datetime="([^"]+)"', block)
                start = times[0] if times else day
                end = times[1] if len(times) > 1 else ""
                subjects = [ _clean(s) for s in re.findall(r'studies-activities-item">([^<]+)<', block) ]
                subjects = [s for s in subjects if s]
                video = re.search(r'data-player-url="([^"]+)"', block)
                video = video.group(1) if video else ""
                status = re.search(r'meeting-card-meeting-status"><span class="[^"]*">([^<]+)<', block)
                status = _clean(status.group(1)) if status else ""
                if not committee:
                    continue
                ref = f"{SOURCE_ID}:{day}:{meeting_id or acronym}"
                rid = "rec-" + hashlib.sha256(ref.encode()).hexdigest()[:24]
                subj = subjects[0] if subjects else "meeting"
                title = f"Committee {committee} meeting {day} — {subj}"
                src_url = f"https://www.ourcommons.ca/Committees/en/Meetings?meetingDate={day}"
                extra = {
                    "committee": committee,
                    "committee_acronym": acronym,
                    "meeting_id": meeting_id,
                    "start": start,
                    "end": end,
                    "subjects": subjects,
                    "status": status,
                    "video_url": video.replace("&amp;", "&") if video else None,
                    "committee_url": f"https://www.ourcommons.ca/Committees/en/{acronym}" if acronym else None,
                }
                extra = {k: v for k, v in extra.items() if v not in (None, "", [])}
                rows.append(
                    (rid, SOURCE_ID, ref, src_url, self.mirror_url or None, None,
                     day, now, self.fetch_method, hashlib.sha256(ref.encode()).hexdigest(),
                     title, None, "CAD", False, json.dumps(extra))
                )
                ents.append((rid, committee.upper(), committee, "org", "committee"))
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
