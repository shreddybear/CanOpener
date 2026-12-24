from __future__ import annotations

import hashlib
import html
import json
import pathlib
import re
from datetime import date, datetime

import duckdb

from connectors.base import ConnectorBase, make_record_id, SourceSpec

SOURCE_ID = "crtc"
LIVE_BASE = "https://www.crtc.gc.ca"
BODY_CAP = 60000


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _meta_value(raw: str, name: str) -> str:
    """dcterms meta values — attribute order varies (title=… between name= and content=)."""
    out = []
    for m in re.finditer(r'<meta\s[^>]*name="%s"[^>]*>' % re.escape(name), raw, re.I):
        tag = m.group(0)
        c = re.search(r'content="([^"]*)"', tag, re.I)
        if c:
            out.append(html.unescape(c.group(1)).strip())
    return max(out, key=len) if out else ""


def _dc_value(raw: str, *names: str) -> str:
    """Metadata value across naming eras: pre-~2011 pages use dc.title/dc.type/
    dc.subject/dc.language, newer pages dcterms.* — try each in order."""
    for n in names:
        v = _meta_value(raw, n)
        if v:
            return v
    return ""


def _body(raw: str) -> str:
    m = re.search(r"<main[^>]*>(.*)</main>", raw, re.S)
    block = m.group(1) if m else raw
    block = re.sub(r'<section id="archived-bnr".*?</section>', " ", block, flags=re.S)
    block = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", block, flags=re.S)
    block = re.sub(r"<(nav|header|footer)[^>]*>.*?</\1>", " ", block, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", block)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()[:BODY_CAP]


def _doc_type(dtype: str, is_transcript: bool) -> str:
    if is_transcript:
        return "transcript"
    d = (dtype or "").lower()
    if "decision" in d:
        return "decision"
    if "notice" in d:
        return "notice"
    if "order" in d:
        return "order"
    if "polic" in d:  # policy / policies
        return "policy"
    if "bulletin" in d:
        return "bulletin"
    return "document"


class CrtcConnector(ConnectorBase):
    """CRTC decisions, notices, orders & hearing transcripts, 2003 to present.

    Pages come from the Internet Archive: the live CRTC site (crtc.gc.ca)
    sits behind a Cloudflare managed challenge that blocks automated access,
    so `fetch_crtc` enumerates every archived page under /eng/archive/
    (decisions, notices, orders) and /eng/transcripts/ (hearing transcripts)
    via CDX and pulls each page's latest snapshot. Each page is one record:
    metadata (title, issued date, document type, subject keywords) from the
    page's Dublin Core tags, full text in extra.content for search.
    """

    SPEC = SourceSpec(
        source_id=SOURCE_ID,
        display_name="CRTC decisions, notices & orders + hearing transcripts, 2003 to present",
        source_class="A",
        live_url=f"{LIVE_BASE}/eng/decisions/index.htm",
        mirror_url="https://web.archive.org/web/*/crtc.gc.ca/eng/archive/*",
        license="Government of Canada copyright",
        tos_notes=(
            "Pages served from the Internet Archive: the live CRTC site sits behind a "
            "Cloudflare managed challenge that blocks automated access from this machine. "
            "Corpus = every archived CRTC document page under /eng/archive/ (decisions, "
            "notices, orders, 2003→) plus archived hearing transcripts under /eng/transcripts/ "
            "(1998→). source_url is the live official page; mirror_url is the archive snapshot."
        ),
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_wayback"):
        self.dir = pathlib.Path(dir)
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        pages = self.dir / "pages"
        if not pages.exists():
            raise SystemExit("crtc: no pages dir — run `canopy.py setup crtc` first")
        manifest: dict[str, str] = {}
        mf = self.dir / "manifest.tsv"
        if mf.exists():
            for line in mf.read_text().splitlines():
                if "\t" in line:
                    rel, snap = line.split("\t", 1)
                    manifest[rel] = snap
        files = sorted(f for f in pages.rglob("*") if f.suffix.lower() in (".html", ".htm"))
        if not files:
            raise SystemExit("crtc: no pages in " + str(pages))

        now = datetime.now()
        rows: list[tuple] = []
        ents: list[tuple] = []
        skipped = 0
        for f in files:
            rel = f.relative_to(pages).as_posix()
            m = re.match(r"^(docs|transcripts)/(\d{4})/(.+)$", rel)
            if not m:
                continue
            kind, year, fname = m.group(1), m.group(2), m.group(3)
            is_tr = kind == "transcripts"
            doc_num = fname.rsplit(".", 1)[0]
            ref = f"{'tr' if is_tr else 'doc'}:{year}:{doc_num}"
            rid = make_record_id(SOURCE_ID, ref)
            try:
                raw = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                skipped += 1
                continue
            title = _clean(_dc_value(raw, "dcterms.title", "dc.title") or "")
            if title.upper().startswith("ARCHIVED"):
                title = re.sub(r"^ARCHIVED\s*[-–—]\s*", "", title, flags=re.I)
            title = title[:300] or f"CRTC {doc_num} ({year})"
            issued = _meta_value(raw, "dcterms.issued")[:10]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", issued):
                issued = ""
            else:
                try:
                    date.fromisoformat(issued)
                except ValueError:
                    issued = ""  # e.g. "2009-28-28" — malformed CRTC metadata
            dtype = _dc_value(raw, "dcterms.type", "dc.type")
            subject = _dc_value(raw, "dcterms.subject", "dc.subject")
            keywords = _meta_value(raw, "keywords") or subject
            lang = _dc_value(raw, "dcterms.language", "dc.language")
            body = _body(raw)
            if not body:
                skipped += 1
                continue
            extra = {
                "doc_type": _doc_type(dtype, is_tr),
                "document_number": doc_num,
                "crtc_type": dtype,
                "language": lang,
                "content": body,
            }
            tokens = [t.strip() for t in (subject or keywords).split(",") if t.strip()]
            if tokens:
                extra["subject"] = ", ".join(tokens)
            snap = manifest.get(rel, "")
            source_url = (
                f"{LIVE_BASE}/eng/transcripts/{year}/{fname}" if is_tr
                else f"{LIVE_BASE}/eng/archive/{year}/{doc_num}.htm"
            )
            rows.append(
                (rid, SOURCE_ID, ref, source_url, snap or None, None, issued or None,
                 now, self.fetch_method, hashlib.sha256(ref.encode()).hexdigest(),
                 title, None, None, False, json.dumps(extra))
            )
            ents.append((rid, "CRTC", "CRTC", "org", "issuer"))
            for tok in tokens[:30]:
                tok = tok[:120]
                if re.search(r"[A-Za-z]", tok):
                    ents.append((rid, tok.upper(), tok, "keyword", "subject"))
        if skipped:
            print(f"  crtc: skipped {skipped} unparseable pages", flush=True)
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
        raise NotImplementedError("crtc is class A (bulk)")
