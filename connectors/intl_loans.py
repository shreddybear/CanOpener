from __future__ import annotations

import hashlib
import json
import pathlib
import re
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec

LOANS_URL = "https://donnees-data.tpsgc-pwgsc.gc.ca/ba1/pretplaceavance-loaninvestadvance/pretplaceavance-loaninvestadvance.csv"
OVERSEAS_SECTIONS = ("National governments including developing countries", "International organizations")

COLMAP = {
    "Fscl-yr_Ex-fin": "fy",
    "Segment_Secteur_eng": "segment",
    "Section-lvl1_niv1_eng": "section",
    "Section-lvl2_niv2_eng": "section2",
    "Section-lvl3_niv3_eng": "section3",
    "Dept-name_Nom-min_eng": "dept",
    "Type-detail_eng": "type_detail",
    "Type-detail2_eng": "type_detail2",
    "Terms_Termes_eng": "terms",
    "Country_Pays_eng": "country",
    "Prov-Terr_eng": "province",
    "Amount_Montant": "amount",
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


class IntlLoansConnector(ConnectorBase):
    """Overseas loans, investments and advances, by country — 2011 to present.

    Public Accounts dataset 'Loans, Investments and Advances as per the
    Public Accounts of Canada' (Treasury Board of Canada). One record per
    fiscal-year line paid to a foreign country or international organization.
    """

    SPEC = SourceSpec(
        source_id="intl_loans",
        display_name="Overseas loans & investments by country (Public Accounts)",
        source_class="A",
        live_url=LOANS_URL,
        mirror_url="",
        license="Public Accounts of Canada, Treasury Board of Canada (open data)",
        tos_notes="Official bulk CSV from the Treasury Board open data host; live fetch. Rows 2011/12 to the latest closed fiscal year.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        now = datetime.now()
        files = sorted(self.dir.glob("*loan*.csv")) or sorted(self.dir.glob("*.csv"))
        if not files:
            raise SystemExit("no loans CSV in " + str(self.dir))
        df = pd.read_csv(files[0], dtype=str, keep_default_na=False, na_values=["null", ""])
        df = df.rename(columns=COLMAP)
        for c in df.columns:
            df[c] = df[c].map(_clean)
        df = df.fillna("")

        keep = (df["country"] != "") | df["section"].isin(OVERSEAS_SECTIONS)
        df = df[keep].copy().drop_duplicates()
        df["amount"] = df["amount"].map(_num)
        m = df["fy"].str.extract(r"^(\d{4})")
        df["fy_start"] = m[0] + "-04-01"
        target = df["country"].where(df["country"] != "", df["section"])
        typ = df["type_detail"].where(df["type_detail"] != "", df["section2"])

        rows = []
        ents = []
        for _, r in df.iterrows():
            tgt = target.loc[_]
            row_id = f"intl_loans|{r.fy}|{tgt}|{r.segment}|{r.section}|{r.section2}|{r.section3}|{r.dept}|{typ.loc[_]}|{r.type_detail2}|{r.terms}|{r.province}|{r.amount}"
            rid = "rec-" + hashlib.sha256(row_id.encode()).hexdigest()[:24]
            ref = f"intl_loans|{r.fy}|{tgt}|{r.dept}|{typ.loc[_]}"
            dept = r.dept
            detail = r.section3 or r.section2
            title = f"Overseas {r.fy}: {tgt} — {typ.loc[_]}"
            if detail and detail not in tgt:
                title += f" ({detail})"
            if dept:
                title += f" [{dept}]"
            extra = {k: (r[k] or None) for k in ("fy", "segment", "section", "section2", "section3", "dept", "type_detail", "type_detail2", "terms", "country", "province")}
            extra = {k: v for k, v in extra.items() if v}
            amt = _num(r.amount)
            rows.append(
                (rid, "intl_loans", ref, LOANS_URL, self.mirror_url or None, None,
                 r.fy_start, now, self.fetch_method, hashlib.sha256(row_id.encode()).hexdigest(),
                 title, float(amt) if amt else None, "CAD", False, json.dumps(extra))
            )
            if r.country:
                ents.append((rid, r.country.upper(), r.country, "country", "country"))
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
