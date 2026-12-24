from __future__ import annotations

import hashlib
import json
import pathlib
import re
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec

DEBT_URL = "https://donnees-data.tpsgc-pwgsc.gc.ca/ba1/fraisdettepublique-publicdebtcharges/fraisdettepublique-publicdebtcharges.csv"

COLMAP = {
    "Fscl-yr_Ex-fin": "fy",
    "Debt-type1_Type1-dette_eng": "debt_type1",
    "Debt-type2_Type2-dette_eng": "debt_type2",
    "Debt-type3_Type3-dette_eng": "debt_type3",
    "Debt-type4_Type4-dette_eng": "debt_type4",
    "Debt_Dette_eng": "instrument",
    "Adjustments_Redressments_eng": "adjustments",
    "Currency_Devise": "currency",
    "Interest-rate_Taux-interet": "rate",
    "Principal-amt_Mnt-capital": "principal",
    "Interest-amt_Mnt-interet": "interest",
}


def _clean(v: str) -> str:
    v = re.sub(r"<[^>]+>", " ", str(v))
    return re.sub(r"\s+", " ", v).strip()


def _num(v: str) -> str:
    v = str(v).replace(",", "").replace("$", "").replace("CAD", "").strip()
    if v in ("", "null"):
        return ""
    try:
        return str(float(v))
    except ValueError:
        return ""


class DebtChargesConnector(ConnectorBase):
    """Finance Canada public debt charges, 2015 to present.

    Public Accounts dataset 'Public Debt Charges as per the Public
    Accounts of Canada': per-instrument interest charges and principal
    on the federal public debt. One record per instrument line per
    fiscal year (amount = interest charged that year).
    """

    SPEC = SourceSpec(
        source_id="debt_charges",
        display_name="Public debt charges — Finance Canada (Public Accounts)",
        source_class="A",
        live_url=DEBT_URL,
        mirror_url="",
        license="Public Accounts of Canada, Treasury Board of Canada (open data)",
        tos_notes="Official bulk CSV from the Treasury Board open data host; live fetch. Rows 2015-16 to the latest fiscal year.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        now = datetime.now()
        files = sorted(self.dir.glob("*debt*.csv")) or sorted(self.dir.glob("*.csv"))
        if not files:
            raise SystemExit("no debt charges CSV in " + str(self.dir))
        df = pd.read_csv(files[0], dtype=str, keep_default_na=False, na_values=["null", ""])
        df = df.rename(columns=COLMAP)
        for c in df.columns:
            df[c] = df[c].map(_clean)
        df = df.fillna("")
        for c in ("principal", "interest"):
            df[c] = df[c].map(_num)
        m = df["fy"].str.extract(r"^(\d{4})")
        df["fy_start"] = m[0] + "-04-01"
        df = df.drop_duplicates()

        rows = []
        for _, r in df.iterrows():
            label = r.instrument or r.debt_type2 or r.debt_type1
            if not label:
                continue
            parts = [p for p in (r.debt_type2, r.debt_type3, r.debt_type4) if p]
            row_id = f"debt_charges|{r.fy}|{r.debt_type1}|{r.debt_type2}|{r.debt_type3}|{r.debt_type4}|{r.instrument}|{r.currency}|{r.rate}|{r.principal}|{r.interest}"
            rid = "rec-" + hashlib.sha256(row_id.encode()).hexdigest()[:24]
            ref = f"debt_charges|{r.fy}|{r.debt_type2}|{r.instrument}"
            rate = f" at {r.rate}%" if r.rate else ""
            title = f"Public debt charge {r.fy}: {label}{rate} ({r.currency})"
            extra = {k: (r[k] or None) for k in ("fy", "debt_type1", "debt_type2", "debt_type3", "debt_type4", "instrument", "currency", "rate", "adjustments")}
            extra = {k: v for k, v in extra.items() if v}
            extra["principal_amount"] = float(r.principal) if r.principal else None
            extra["interest_amount"] = float(r.interest) if r.interest else None
            extra = {k: v for k, v in extra.items() if v is not None}
            amt = r.interest or r.principal
            rows.append(
                (rid, "debt_charges", ref, DEBT_URL, self.mirror_url or None, None,
                 r.fy_start, now, self.fetch_method, hashlib.sha256(row_id.encode()).hexdigest(),
                 title, float(amt) if amt else None, r.currency or "CAD", False, json.dumps(extra))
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
