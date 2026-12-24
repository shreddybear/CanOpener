from __future__ import annotations

import hashlib
import json
import pathlib
import re
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec

OBL_URL = "https://donnees-data.tpsgc-pwgsc.gc.ca/ba1/obligationscontractint-Intcontractobligations/obligationscontractint-Intcontractobligations.csv"

COLMAP = {
    "Fscl-yr_Ex-fin": "fy",
    "Min-portfolio_Portefeuille-min_eng": "portfolio",
    "Dept-name_Nom-min_eng": "dept",
    "Cntrl-oblig_Oblig-contl_eng": "obligation",
    "Contr-name_Nom-entrp_eng": "contract",
    "Contr-desc_Desc-entrp_eng": "description",
    "Category_Categorie_eng": "category",
    "Amt-remaining_Mnt-non-execute": "amount",
    "Amt-units_Mnt-unite": "units",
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


class IntlObligationsConnector(ConnectorBase):
    """International contractual obligations, 2013 to present.

    Public Accounts dataset 'International contractual obligations as per
    the Public Accounts of Canada' (Treasury Board of Canada): Canada's
    standing financial commitments to international organizations and
    other countries (loans, capital subscriptions, guarantees, ...).
    One record per fiscal-year obligation line.
    """

    SPEC = SourceSpec(
        source_id="intl_obligations",
        display_name="International contractual obligations (Public Accounts)",
        source_class="A",
        live_url=OBL_URL,
        mirror_url="",
        license="Public Accounts of Canada, Treasury Board of Canada (open data)",
        tos_notes="Official bulk CSV from the Treasury Board open data host; live fetch. Rows 2013/14 to the latest fiscal year.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        now = datetime.now()
        files = sorted(self.dir.glob("*obligation*.csv")) or sorted(self.dir.glob("*.csv"))
        if not files:
            raise SystemExit("no obligations CSV in " + str(self.dir))
        df = pd.read_csv(files[0], dtype=str, keep_default_na=False, na_values=["null", ""])
        df = df.rename(columns=COLMAP)
        for c in df.columns:
            df[c] = df[c].map(_clean)
        df = df.fillna("")
        df["amount"] = df["amount"].map(_num)
        m = df["fy"].str.extract(r"^(\d{4})")
        df["fy_start"] = m[0] + "-04-01"
        df = df.drop_duplicates()

        rows = []
        ents = []
        for _, r in df.iterrows():
            if not r.contract:
                continue
            row_id = f"intl_obligations|{r.fy}|{r.portfolio}|{r.dept}|{r.obligation}|{r.contract}|{r.category}|{r.description}|{r.amount}|{r.units}"
            rid = "rec-" + hashlib.sha256(row_id.encode()).hexdigest()[:24]
            ref = f"intl_obligations|{r.fy}|{r.obligation}|{r.contract}"
            title = f"International obligation {r.fy}: {r.contract} — {r.obligation}"
            extra = {k: (r[k] or None) for k in ("fy", "portfolio", "dept", "obligation", "category", "description", "units")}
            extra = {k: v for k, v in extra.items() if v}
            amt = r.amount
            rows.append(
                (rid, "intl_obligations", ref, OBL_URL, self.mirror_url or None, None,
                 r.fy_start, now, self.fetch_method, hashlib.sha256(row_id.encode()).hexdigest(),
                 title, float(amt) if amt else None, "CAD", False, json.dumps(extra))
            )
            ents.append((rid, r.contract.upper(), r.contract, "org", "organization"))
            if r.dept:
                ents.append((rid, r.dept.upper(), r.dept, "org", "department"))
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
