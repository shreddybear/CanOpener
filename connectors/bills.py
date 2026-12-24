from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib

import duckdb

from connectors.base import ConnectorBase, SourceSpec


def _iso_date(v: str | None) -> str | None:
    if not v:
        return None
    try:
        d = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).date()
    except ValueError:
        return None
    # .NET / SQL Server "no date" sentinel
    if d < dt.date(1000, 1, 1):
        return None
    return d.isoformat()


class BillsConnector(ConnectorBase):
    """Federal bills tracker — every bill, 37th Parliament (2001) to present.

    Input: one JSON file per parliament-session (LegisInfo open data feed,
    `?parlsession=NN-S`). One record per bill; re-ingesting refreshes all
    statuses (bills move through first/second/third reading, royal assent).
    """

    SPEC = SourceSpec(
        source_id="bills",
        display_name="Federal bills tracker — 37th Parliament (2001) to present",
        source_class="A",
        live_url="https://www.parl.ca/legisinfo/en/bills/json",
        mirror_url="",
        license="Bills data, Parliament of Canada open data (LegisInfo)",
        tos_notes="Official LegisInfo open data feed, one JSON per parliament-session; live fetch.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        now = dt.datetime.now()
        rows = []
        ents = []
        for f in sorted(self.dir.glob("*.json")):
            ps = f.stem
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            for b in data:
                code = (b.get("NumberCode") or "").strip()
                if not code:
                    continue
                long_title = (b.get("LongTitleEn") or "").strip()
                short_title = (b.get("ShortTitleEn") or "").strip()
                title = f"Bill {code} ({ps}): {short_title or long_title}"
                if short_title and long_title and short_title.lower() not in long_title.lower():
                    title = f"{short_title} ({long_title})"
                title = f"Bill {code} ({ps})"
                if short_title:
                    title += f": {short_title}"
                elif long_title:
                    title += f": {long_title[:140]}"

                readings = [
                    _iso_date(b.get("PassedHouseFirstReadingDateTime")),
                    _iso_date(b.get("PassedSenateFirstReadingDateTime")),
                    _iso_date(b.get("PassedHouseSecondReadingDateTime")),
                    _iso_date(b.get("PassedSenateSecondReadingDateTime")),
                    _iso_date(b.get("PassedHouseThirdReadingDateTime")),
                    _iso_date(b.get("PassedSenateThirdReadingDateTime")),
                    _iso_date(b.get("ReceivedRoyalAssentDateTime")),
                    _iso_date(b.get("LatestCompletedBillStageDateTime")),
                    _iso_date(b.get("LatestBillEventDateTime")),
                ]
                rec_date = next((d for d in readings if d), None)

                ref = f"bills:{ps}:{code}"
                rid = "rec-" + hashlib.sha256(ref.encode()).hexdigest()[:24]
                stage = (b.get("LatestCompletedMajorStageNameEn") or "").strip()
                chamber = (b.get("LatestCompletedMajorStageChamberNameEn") or "").strip()
                extra = {
                    "parliament_session": ps,
                    "status": (b.get("StatusNameEn") or "").strip(),
                    "stage": f"{stage} {chamber}".strip(),
                    "form": (b.get("BillFormNameEn") or "").strip(),
                    "origin": (b.get("OriginatingChamberNameEn") or "").strip(),
                    "is_government_bill": bool(b.get("IsGovernmentBill")),
                    "short_summary": (b.get("ShortLegislativeSummaryEn") or "").strip(),
                    "long_title": long_title,
                    "statute": " ".join(x for x in [b.get("StatuteYear"), b.get("StatuteChapter")] if x),
                    "royal_assent": _iso_date(b.get("ReceivedRoyalAssentDateTime")),
                    "house_first_reading": _iso_date(b.get("PassedHouseFirstReadingDateTime")),
                    "house_second_reading": _iso_date(b.get("PassedHouseSecondReadingDateTime")),
                    "house_third_reading": _iso_date(b.get("PassedHouseThirdReadingDateTime")),
                    "senate_first_reading": _iso_date(b.get("PassedSenateFirstReadingDateTime")),
                    "senate_second_reading": _iso_date(b.get("PassedSenateSecondReadingDateTime")),
                    "senate_third_reading": _iso_date(b.get("PassedSenateThirdReadingDateTime")),
                    "reinstated_from": b.get("ReinstatedFromBillNumberCode"),
                }
                extra = {k: v for k, v in extra.items() if v not in (None, "", False)}
                src_url = f"https://www.parl.ca/legisinfo/en/bills/json?parlsession={ps}"
                rows.append(
                    (rid, "bills", ref, src_url, self.mirror_url or None, None,
                     rec_date, now, self.fetch_method,
                     hashlib.sha256(ref.encode()).hexdigest(),
                     title, None, "CAD", False, json.dumps(extra))
                )
                sponsor = (b.get("SponsorPersonName") or "").strip()
                if not sponsor:
                    sponsor = " ".join(x for x in [b.get("SponsorPersonOfficialFirstName"), b.get("SponsorPersonOfficialLastName")] if x).strip()
                riding = (b.get("SponsorConstituencyNameEn") or b.get("SponsorConstituencyName") or "").strip()
                if sponsor:
                    ents.append((rid, sponsor.upper(), sponsor, "person", "sponsor"))
                if riding:
                    ents.append((rid, riding.upper(), riding, "org", "constituency"))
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
