from __future__ import annotations

import hashlib
import json
import pathlib
import re
from datetime import datetime

import duckdb

from connectors.base import ConnectorBase, SourceSpec


def _clean(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def _iso(v) -> str | None:
    s = _clean(v)
    if len(s) >= 10 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s[:10]):
        return s[:10]
    return None


class YoutubeConnector(ConnectorBase):
    """YouTube channel catalogue + full transcripts, indexed for keyword search.

    One record per video: title, publish date, view count, duration, channel,
    and the FULL transcript in extra (so any keyword in the spoken words is
    searchable). Built from a local cache produced by core.youtube_fetch
    (which needs a YouTube Data API v3 key for the catalog and fetches
    transcripts per video).
    """

    SPEC = SourceSpec(
        source_id="youtube",
        display_name="YouTube — channel catalogue + full transcripts (indexed for keyword search)",
        source_class="B",
        live_url="https://www.youtube.com/",
        mirror_url="",
        license="Metadata/transcripts are the channel's; personal-research index",
        tos_notes="Needs a YouTube Data API v3 key for the catalog; transcripts via youtube-transcript-api.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "on_demand"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        f = self.dir / "youtube.json"
        if not f.exists():
            raise SystemExit("youtube: youtube.json missing in " + str(self.dir))
        data = json.loads(f.read_bytes().decode("utf-8", "ignore"))
        videos = data.get("videos", [])
        channel = _clean(data.get("channel"))
        now = datetime.now()
        rows = []
        ents = []
        for v in videos:
            vid = _clean(v.get("id"))
            if not vid:
                continue
            title = _clean(v.get("title")) or "(untitled video)"
            rdate = _iso(v.get("published"))
            transcript = _clean(v.get("transcript"))
            key = f"youtube|{vid}"
            rid = "rec-" + hashlib.sha256(key.encode()).hexdigest()[:24]
            extra = {
                "channel": channel or _clean(v.get("channel")),
                "views": v.get("views") or 0,
                "duration_seconds": v.get("duration") or 0,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "transcript_lang": _clean(v.get("transcript_lang")),
                "transcript": transcript[:40000],
            }
            extra = {k: v for k, v in extra.items() if v not in ("", None, 0)}
            rows.append(
                (rid, "youtube", vid, f"https://www.youtube.com/watch?v={vid}",
                 self.mirror_url or None, None, rdate, now, self.fetch_method,
                 hashlib.sha256(key.encode()).hexdigest(), title, None, None, False,
                 json.dumps(extra))
            )
            ch = channel or _clean(v.get("channel"))
            if ch:
                ents.append((rid, ch.upper(), ch, "org", "channel"))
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
        raise NotImplementedError("youtube is class B (on-demand via core.youtube_fetch)")
