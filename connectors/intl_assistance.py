from __future__ import annotations

import hashlib
import json
import pathlib
import re
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec

ODA_HOST = "https://www.international.gc.ca/department-ministere/assets/office_docs"


def _read_csv(f: pathlib.Path) -> pd.DataFrame:
    raw = f.read_bytes()
    import io

    last = None
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            df = pd.read_csv(io.BytesIO(raw), encoding=enc, dtype=str, keep_default_na=False, na_values=["null", ""])
            return df
        except (UnicodeDecodeError, pd.errors.ParserError) as e:
            last = e
    raise last


def _clean(v: str) -> str:
    v = re.sub(r"<[^>]+>", " ", str(v))
    return re.sub(r"\s+", " ", v).strip()


def _oda_pick(df: pd.DataFrame) -> pd.DataFrame | None:
    """Map a stacked ODA frame (whatever historical header era) to the canonical
    year/src/rec/amount columns. Returns None if it can't be identified."""

    def find(*keys: str):
        for c in df.columns:
            cl = str(c).strip().lower()
            if any(k in cl for k in keys):
                return c
        return None

    year = find("year", "anne")
    src = find("source")
    rec = find("recipient", "receveur")
    amt = find("disbursement", "dbours")
    if not (year and src and amt):
        return None
    if not rec:
        remaining = [c for c in df.columns if c not in (year, src, amt)]
        if len(remaining) == 1:
            rec = remaining[0]
        else:
            return None
    out = df[[year, src, rec, amt]].copy()
    out.columns = ["year", "src", "rec", "amount"]
    return out


def _money(v: str) -> str:
    v = str(v).replace(",", "").replace("$", "").replace("CAD", "").strip()
    if v in ("", "null"):
        return ""
    neg = v.startswith("(") and v.endswith(")")
    v = v.strip("()")
    try:
        f = float(v)
        return str(-f if neg else f)
    except ValueError:
        return ""


class IntlAssistanceConnector(ConnectorBase):
    """Canada's international assistance by country, 2000 to 2017.

    Statistical Report on International Assistance (Global Affairs
    Canada) open data: disbursements by fiscal year, channel/source
    program, and recipient country/region. One record per year x
    source x recipient line.
    """

    SPEC = SourceSpec(
        source_id="intl_assistance",
        display_name="International assistance by country (Statistical Report, 2000-2017)",
        source_class="A",
        live_url=f"{ODA_HOST}",
        mirror_url="",
        license="Statistical Report on International Assistance, Global Affairs Canada (open data)",
        tos_notes="Official stacked CSVs (one per fiscal year 2000-01 to 2016-17) plus channel and recipient lookups; live fetch.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        now = datetime.now()
        src_f = self.dir / "sources.csv"
        rec_f = self.dir / "recipient.csv"
        if not (src_f.exists() and rec_f.exists()):
            raise SystemExit("intl_assistance: sources.csv / recipient.csv missing in " + str(self.dir))
        src = _read_csv(src_f)
        rec = _read_csv(rec_f)
        src_name = dict(zip(src["Source_Code"].map(_clean), src["Source_Name_En"].map(_clean)))
        src_level1 = dict(zip(src["Source_Code"].map(_clean), src["Source_Level1_Name_En"].map(_clean)))
        src_channel = dict(zip(src["Source_Code"].map(_clean), src["Channel_Name_En"].map(_clean)))
        rec_name = dict(zip(rec["Recipient_Code"].map(_clean), rec["Recipient_Name_EN"].map(_clean)))
        rec_continent = dict(zip(rec["Recipient_Code"].map(_clean), rec["DAC_Continent_Name_EN"].map(_clean)))
        rec_alloc = dict(zip(rec["Recipient_Code"].map(_clean), rec["Allocation_Type_EN"].map(_clean)))

        stacked = sorted(f for f in self.dir.glob("stacked-*.csv"))
        if not stacked:
            raise SystemExit("intl_assistance: no stacked-*.csv in " + str(self.dir))
        rows = []
        ents = []
        seen: set[str] = set()
        for f in stacked:
            df = _oda_pick(_read_csv(f))
            if df is None:
                continue
            df["amount"] = df["amount"].map(_money)
            for _, r in df.iterrows():
                if not r.amount:
                    continue
                triple = f"{r.year}|{r.src}|{r.rec}"
                if triple in seen:
                    continue
                seen.add(triple)
                country = rec_name.get(r.rec, "")
                if not country:
                    continue
                key = f"intl_assistance|{r.year}|{r.src}|{r.rec}"
                rid = "rec-" + hashlib.sha256(key.encode()).hexdigest()[:24]
                prog = src_name.get(r.src, "")
                title = f"International assistance {r.year}: {country} — {prog}"
                extra = {
                    "fiscal_year": r.year,
                    "country": country,
                    "continent": rec_continent.get(r.rec, ""),
                    "allocation": rec_alloc.get(r.rec, ""),
                    "program": prog,
                    "channel": src_channel.get(r.src, ""),
                    "channel_level1": src_level1.get(r.src, ""),
                    "source_code": r.src,
                    "recipient_code": r.rec,
                }
                extra = {k: v for k, v in extra.items() if v}
                rows.append(
                    (rid, "intl_assistance", key, f"{ODA_HOST}", self.mirror_url or None, None,
                     r.year + "-04-01" if re.match(r"^\d{4}$", r.year) else None,
                     now, self.fetch_method, hashlib.sha256(key.encode()).hexdigest(),
                     title, float(r.amount), "CAD", False, json.dumps(extra))
                )
                ents.append((rid, country.upper(), country, "country", "country"))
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
