from __future__ import annotations

import hashlib
import json
import pathlib
import re
import xml.etree.ElementTree as ET
from datetime import datetime

import duckdb

from connectors.base import ConnectorBase, SourceSpec, insert_mentions, insert_records

SOURCE_ID = "committee_evidence"
ORIGIN = "https://www.ourcommons.ca/Content/Committee/"

PARTY_TAIL = re.compile(r"\b(Lib\.?|Cons\.?|Conservative|New Dem\.?|NDP|Bloc|Green|Grn\.?|Ind\.?|C\.?Q|Ref)(\.\??)?$", re.I)


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _speaker_name(aff: str) -> str:
    m = re.match(r"^(.*?)\s*\(", aff)
    name = m.group(1).strip() if m else aff.strip()
    name = re.sub(r"^(The Chair\s*)", "", name)
    name = re.sub(r"^(Hon\.|Honorable|Honourable|Mr\.|Mrs\.|Ms\.|Ms)\s+", "", name)
    return _clean(name)[:140]


PARTY_NAMES = {
    "lib": "Liberal", "cons": "Conservative", "conservative": "Conservative",
    "ndp": "NDP", "new dem": "NDP", "bloc": "Bloc Quebecois",
    "green": "Green", "grn": "Green", "ind": "Independent",
    "c.q": "Quebec solidaire", "ref": "Reform",
}


def _paren_bits(aff: str) -> list[str]:
    return [_clean(m) for m in re.findall(r"\(([^()]+)\)", aff)]


def _classify(aff: str) -> tuple[str, str | None, str | None]:
    """Return (kind, party, organization) for an affiliation string."""
    bits = _paren_bits(aff)
    last = bits[-1] if bits else ""
    pm = PARTY_TAIL.search(last)
    if pm:
        party = PARTY_NAMES.get(pm.group(1).lower().rstrip("."), pm.group(1).rstrip("."))
        riding = last.rsplit(",", 1)[0].strip() if "," in last else ""
        if "chair" in aff.lower() or "speaker" in aff.lower():
            return "chair", party, riding or None
        return "member", party, riding or None
    if bits:
        org = bits[-1]
        if len(org) < 120 and any(ch.isalpha() for ch in org):
            return "witness", None, org
    return "witness", None, None


def _parse_date(meta: dict) -> str | None:
    for fmt in ("%A, %B %d, %Y", "%B %d, %Y", "%A %B %d, %Y"):
        try:
            return datetime.strptime(_clean(meta.get("Date", "")), fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    try:
        y = int(meta.get("MetaDateNumYear", ""))
        mo = int(meta.get("MetaDateNumMonth", ""))
        d = int(meta.get("MetaDateNumDay", ""))
        return datetime(y, mo, d).strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return None


class CommitteeEvidenceConnector(ConnectorBase):
    """Committee evidence & testimonies, 1993 to 2019 (official record).

    Input: official evidence documents archived by the Library of
    Parliament — XML (full transcript: witnesses and members, one record
    per speaking turn), plus older PDF/HTML editions (one metadata
    record each). Session codes: 361 (1993) through 421 (2019).
    """

    SPEC = SourceSpec(
        source_id=SOURCE_ID,
        display_name="Committee evidence & testimonies, 1993 to 2019",
        source_class="A",
        live_url="https://www.ourcommons.ca/Search/en/publications/evidence",
        mirror_url="https://www.ourcommons.ca/Content/Committee/",
        license="Committee evidence — official record (Library of Parliament open data)",
        tos_notes="Official evidence documents archived by the Library of Parliament (Wayback Machine); newest XML transcripts fully text-searchable, older PDF editions as records with links.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_wayback"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = None
        self.fetch_method = fetch_method

    @staticmethod
    def _meta(root) -> dict:
        meta = {}
        for item in root.iter("ExtractedItem"):
            meta[item.get("Name", "")] = _clean(item.text or "")
        return meta

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        now = datetime.now()
        files = sorted(
            f for f in self.dir.iterdir()
            if f.is_file() and re.match(r"^\d{3}_[A-Z0-9]+_EV\d+", f.name)
        )
        if not files:
            raise SystemExit("no committee evidence files in " + str(self.dir))

        abbr_name: dict[str, str] = {}
        parsed: list[tuple[pathlib.Path, str]] = []
        for f in files:
            if f.suffix.lower() not in (".xml",):
                parsed.append((f, "skip"))
                continue
            try:
                root = ET.fromstring(f.read_bytes())
            except ET.ParseError:
                parsed.append((f, "bad"))
                continue
            meta = self._meta(root)
            inst = meta.get("InstitutionDebateEn") or meta.get("InstitutionDebate") or meta.get("Institution")
            m = re.match(r"^(\d{3})_([A-Z0-9]+)_", f.name)
            if m and inst:
                abbr_name.setdefault(m.group(2), _clean(inst))
            parsed.append((f, "ok"))

        # meetings that have a parseable XML transcript: the older PDF/HTML
        # editions of the same meeting are redundant (the XML holds the full
        # record), so they are not ingested as separate records
        xml_docs: set[tuple[str, str, str]] = set()
        for f, status in parsed:
            if status == "ok":
                m = re.match(r"^(\d{3})_([A-Z0-9]+)_(EV\d+)_", f.name)
                if m:
                    xml_docs.add((m.group(1), m.group(2), m.group(3)))

        rows: list[tuple] = []
        ents: list[tuple] = []

        for f, status in parsed:
            m = re.match(r"^(\d{3})_([A-Z0-9]+)_(EV\d+)_(.+)$", f.name)
            if not m:
                continue
            sess, abbr, ev, base = m.groups()
            origin_url = ORIGIN + f"{sess}/{abbr}/Evidence/{ev}/{base}"

            if status != "ok":
                if (sess, abbr, ev) in xml_docs:
                    continue
                cname = abbr_name.get(abbr, abbr)
                key = f"{SOURCE_ID}|{sess}|{abbr}|{ev}|{base}"
                rid = "rec-" + hashlib.sha256(key.encode()).hexdigest()[:24]
                ext = f.suffix.lower().lstrip(".")
                title = f"Committee evidence {cname} {ev} ({sess})"
                rows.append(
                    (rid, SOURCE_ID, key, origin_url, self.mirror_url or None, None,
                     None, now, self.fetch_method, hashlib.sha256(key.encode()).hexdigest(),
                     title, None, "CAD", False, json.dumps({"committee": cname, "committee_abbr": abbr,
                                                            "evidence_number": ev, "session": sess, "format": ext}))
                )
                ents.append((rid, cname.upper(), cname, "org", "committee"))
                continue

            root = ET.fromstring(f.read_bytes())
            meta = self._meta(root)
            committee = meta.get("InstitutionDebateEn") or meta.get("InstitutionDebate") or abbr_name.get(abbr, abbr)
            number = meta.get("MetaNumberNumber") or ev.replace("EV", "")
            rec_date = _parse_date(meta)
            parliament = meta.get("Parliament", "")
            session = meta.get("Session", "")

            for iv in root.iter("Intervention"):
                ps = iv.find("PersonSpeaking")
                aff_el = ps.find("Affiliation") if ps is not None else None
                aff_raw = _clean(aff_el.text) if aff_el is not None and aff_el.text else ""
                if not aff_raw:
                    continue
                kind, party, org = _classify(aff_raw)
                speaker = _speaker_name(aff_raw) or "Speaker"
                parts = []
                for p in iv.iter("ParaText"):
                    t = _clean("".join(p.itertext())) if p is not None else ""
                    if t:
                        parts.append(t)
                content = _clean(" ".join(parts))
                if not content:
                    continue
                iv_id = iv.get("id") or str(len(rows))
                ref = f"{SOURCE_ID}:{sess}:{ev}:{base}:{iv_id}"
                rid = "rec-" + hashlib.sha256(ref.encode()).hexdigest()[:24]
                title = f"Committee evidence {committee} #{number} ({rec_date or sess}): {speaker}"
                if kind == "witness" and org:
                    title += f" — {org}"
                role = {"member": "member", "chair": "chair", "witness": "witness"}.get(kind, "witness")
                extra = {
                    "committee": committee,
                    "committee_abbr": abbr,
                    "evidence_number": number,
                    "parliament": parliament,
                    "session": session,
                    "role": role,
                    "content": content[:20000],
                }
                if party:
                    extra["party"] = party
                if org and kind == "witness":
                    extra["organization"] = org
                rows.append(
                    (rid, SOURCE_ID, ref, origin_url, self.mirror_url or None, None,
                     rec_date, now, self.fetch_method, hashlib.sha256(ref.encode()).hexdigest(),
                     title, None, "CAD", False, json.dumps(extra))
                )
                ents.append((rid, speaker.upper(), speaker, "person", role))
                if kind == "witness" and org:
                    ents.append((rid, org.upper(), org, "org", "organization"))
                if party:
                    ents.append((rid, party.upper(), party, "party", "party"))
                ents.append((rid, committee.upper(), committee, "org", "committee"))

        if rows:
            insert_records(con, rows)
        if ents:
            insert_mentions(con, ents)
