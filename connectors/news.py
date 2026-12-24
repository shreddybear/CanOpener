from __future__ import annotations

import hashlib
import json
import pathlib
import re
import xml.etree.ElementTree as ET
from datetime import datetime

import duckdb

from connectors.base import ConnectorBase, SourceSpec

# Current-affairs feeds: Canadian, US, and international wire/news services.
FEEDS: list[tuple[str, str]] = [
    ("Global News", "https://www.globalnews.ca/rss"),
    ("Maclean's", "https://www.macleans.ca/feed/"),
    ("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
    ("France 24", "https://www.france24.com/en/rss"),
    ("DW News", "https://rss.dw.com/rdf/rss-en-all"),
    ("The Guardian", "https://www.theguardian.com/world/rss"),
    ("NPR", "https://feeds.npr.org/1001/rss.xml"),
]


def _clean(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def _feed_items(data: bytes, limit: int = 40) -> list[dict]:
    """Parse RSS 2.0 / Atom into a list of {title, link, summary, date}."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    items = []
    # RSS 2.0
    for it in root.iter("item"):
        title = _clean(it.findtext("title"))
        link = _clean(it.findtext("link"))
        summary = _clean(it.findtext("description"))
        date = _clean(it.findtext("pubDate"))
        guid = _clean(it.findtext("guid"))
        if title and (link or guid):
            items.append({"title": title, "link": link or guid, "summary": summary, "date": date})
    # Atom
    if not items:
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for it in root.findall("a:entry", ns):
            title = _clean(it.findtext("a:title", namespaces=ns))
            link = ""
            le = it.find("a:link", ns)
            if le is not None:
                link = le.get("href", "")
            summary = _clean(it.findtext("a:summary", namespaces=ns) or it.findtext("a:content", namespaces=ns))
            date = _clean(it.findtext("a:updated", namespaces=ns) or it.findtext("a:published", namespaces=ns))
            if title and link:
                items.append({"title": title, "link": link, "summary": summary, "date": date})
    return items[:limit]


def _iso_date(v: str) -> str | None:
    if not v:
        return None
    from email.utils import parsedate_to_datetime

    try:
        return parsedate_to_datetime(v).date().isoformat()
    except Exception:
        pass
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", v)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


class NewsConnector(ConnectorBase):
    """Current affairs — a monitor of national, US and international news wires.

    One record per article: headline, source outlet, published date, and the
    link to the original. Refreshed on demand (class B: the feed is the source
    of truth, and each pull replaces the previous).
    """

    SPEC = SourceSpec(
        source_id="news",
        display_name="Current affairs — Canadian, US and international news",
        source_class="B",
        live_url="https://www.cbc.ca/news",
        mirror_url="",
        license="News headlines; each record links to the original article",
        tos_notes="RSS feeds of national and international news services; refreshed on demand.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "on_demand"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        f = self.dir / "news.json"
        if not f.exists():
            raise SystemExit("news: news.json missing in " + str(self.dir))
        arts = json.loads(f.read_bytes().decode("utf-8", "ignore"))
        now = datetime.now()
        rows = []
        seen: set[str] = set()
        for a in arts:
            link = _clean(a.get("link"))
            title = _clean(a.get("title"))
            if not link or not title:
                continue
            if link in seen:
                continue
            seen.add(link)
            outlet = _clean(a.get("outlet"))
            rec_date = _iso_date(a.get("date") or "")
            key = "news|" + link
            rid = "rec-" + hashlib.sha256(key.encode()).hexdigest()[:24]
            extra = {
                "outlet": outlet,
                "summary": _clean(a.get("summary"))[:400],
            }
            extra = {k: v for k, v in extra.items() if v}
            rows.append(
                (rid, "news", link, link, self.mirror_url or None, None, rec_date, now,
                 self.fetch_method, hashlib.sha256(key.encode()).hexdigest(),
                 f"{outlet}: {title}" if outlet else title, None, None, False,
                 json.dumps(extra))
            )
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

    def lookup(self, dsl: dict):
        raise NotImplementedError("news is class B (feed)")
