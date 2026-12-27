from __future__ import annotations

import hashlib
import json
import pathlib
import re
import xml.etree.ElementTree as ET
from datetime import datetime

import duckdb

from connectors.base import ConnectorBase, SourceSpec

SOURCE_ID = "hansard"


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _speaker_name(aff: str) -> str:
    # "Hon. Don Davies (Vancouver Kingsway, NDP)" -> "Don Davies"
    m = re.match(r"^(.*?)\s*\(", aff)
    name = m.group(1).strip() if m else aff.strip()
    name = re.sub(r"^(Hon\.|Honorable|Honourable)\s+", "", name, flags=re.I)
    return name[:120]


PARTY_MAP = {
    "lib": "Liberal", "liberal": "Liberal",
    "cons": "Conservative", "conservative": "Conservative", "cpc": "Conservative",
    "ndp": "NDP", "new dem": "NDP", "new democrat": "NDP",
    "bloc": "Bloc Quebecois", "bqc": "Bloc Quebecois",
    "green": "Green", "grn": "Green",
    "ind": "Independent", "independent": "Independent",
    "ref": "Reform", "c.q": "Quebec solidaire",
}


def _speaker_party(aff: str) -> str:
    # "Hon. Don Davies (Vancouver Kingsway, NDP)" -> "NDP"
    m = re.search(r"\(([^()]*)\)\s*$", aff)
    if not m:
        return ""
    bits = [b.strip() for b in m.group(1).split(",")]
    tail = bits[-1].lower().rstrip(".")
    if tail in PARTY_MAP:
        return PARTY_MAP[tail]
    for b in bits:
        t = b.strip().lower().rstrip(".")
        if t in PARTY_MAP:
            return PARTY_MAP[t]
    return ""


class HansardConnector(ConnectorBase):
    """Official House of Commons Hansard (debates) — one record per speaking turn.

    Input: a directory of official XML files (HAN{n}-E.XML) from
    ourcommons.ca (Library of Parliament open data).
    """

    SPEC = SourceSpec(
        source_id=SOURCE_ID,
        display_name="Hansard — House of Commons debates (official record)",
        source_class="A",
        live_url="https://www.ourcommons.ca/en/parliamentary-business",
        mirror_url="https://www.ourcommons.ca/Content/House/",
        license="Hansard — official record of the Parliament of Canada (LoP)",
        tos_notes="Official Hansard XML per sitting, published by the Library of Parliament as open data on ourcommons.ca. Newest sittings first; extend coverage with `canopy.py setup hansard`.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    @staticmethod
    def _parse_date(s: str) -> str:
        for fmt in ("%A, %B %d, %Y", "%B %d, %Y", "%A %B %d, %Y"):
            try:
                return datetime.strptime((s or "").strip(), fmt).strftime("%Y-%m-%d")
            except ValueError:
                pass
        return ""

    @staticmethod
    def _session_code(parliament: str, session: str) -> str:
        p = re.search(r"(\d+)", parliament or "")
        s = re.search(r"(\d+)", session or "")
        return (p.group(1) if p else "") + (s.group(1) if s else "")

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        now = datetime.now()
        for f in sorted(self.dir.glob("*.XML")):
            try:
                root = ET.fromstring(f.read_bytes())
            except ET.ParseError:
                continue

            meta = {}
            for item in root.iter("ExtractedItem"):
                meta[item.get("Name", "")] = (item.text or "").strip()
            rec_date = self._parse_date(meta.get("Date", ""))
            sm = re.search(r"HAN(\d+)-E\.XML$", f.name)
            sitting = sm.group(1) if sm else f.name.lstrip("HAN").split("-E")[0]
            parliament = _clean(meta.get("Parliament", ""))
            session = _clean(meta.get("Session", ""))
            volume = meta.get("Volume", "")
            sm2 = re.match(r"^(\d{3})_", f.name)
            sess = self._session_code(parliament, session) or (sm2.group(1) if sm2 else "")
            source_url = f"https://www.ourcommons.ca/Content/House/{sess}/Debates/{sitting}/HAN{sitting}-E.XML"

            subjects = {}
            for sob in root.iter("SubjectOfBusiness"):
                t = sob.find("SubjectOfBusinessTitle")
                title = _clean(t.text) if t is not None and t.text else ""
                for iv in sob.iter("Intervention"):
                    subjects[iv.get("id", "")] = title

            recs = []
            ents = []
            for iv in root.iter("Intervention"):
                ps = iv.find("PersonSpeaking")
                aff_el = ps.find("Affiliation") if ps is not None else None
                speaker_raw = _clean(aff_el.text) if aff_el is not None and aff_el.text else ""
                speaker = _speaker_name(speaker_raw) if speaker_raw else "The Speaker"
                parts = []
                for p in iv.iter("ParaText"):
                    txt = _clean("".join(p.itertext())) if p is not None else ""
                    if txt:
                        parts.append(txt)
                content = _clean(" ".join(parts))
                subject = subjects.get(iv.get("id", ""), "") or "House of Commons"
                ivtype = iv.get("Type", "")
                iv_id = iv.get("id") or f"{f.name}:{len(recs)}"
                ref = f"hansard:{sess}:{sitting}:{iv_id}"
                rid = "rec-" + hashlib.sha256(f"{SOURCE_ID}|{ref}".encode()).hexdigest()[:24]
                title = f"Hansard {rec_date}: {speaker} — {subject}"
                party = _speaker_party(speaker_raw)
                extra = {
                    "parliament": parliament,
                    "session": session,
                    "sitting": sitting,
                    "volume": volume,
                    "subject": subject,
                    "type": ivtype,
                    "content": content[:20000],
                }
                if party:
                    extra["party"] = party
                recs.append((rid, ref, rec_date or None, title, json.dumps(extra)))
                if speaker.upper() != "THE SPEAKER":
                    ents.append((rid, speaker.upper(), speaker, "person", "speaker"))
                if party:
                    ents.append((rid, party.upper(), party, "party", "party"))

            if recs:
                con.executemany(
                    """
                    INSERT INTO records
                    (record_id, source_id, source_ref, source_url, mirror_url, snapshot_at,
                     record_date, capture_date, fetch_method, content_hash, title, amount, currency, keep_flag, extra)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    [
                        (rid, SOURCE_ID, ref, source_url, self.mirror_url or None, self.snapshot_at,
                         rec_date, now, self.fetch_method,
                         hashlib.sha256(ref.encode()).hexdigest(), title, None, "CAD", False, extra)
                        for rid, ref, rec_date, title, extra in recs
                    ],
                )
                if ents:
                    con.executemany(
                        "INSERT INTO entity_mentions (record_id, entity_norm, entity_raw, entity_type, role) VALUES (?,?,?,?,?)",
                        ents,
                    )
