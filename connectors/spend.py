from __future__ import annotations

import pathlib
import re
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec


class SpendConnector(ConnectorBase):
    """Spend Canada: advertising by institution (current) + all government spending by
    department & commodity FY2010-2014 (archived)."""

    SPEC = SourceSpec(
        source_id="spend",
        display_name="Spend Canada — government spending (advertising + all expenditures FY2010-2014)",
        source_class="A",
        live_url="https://www.spend.ca/",
        mirror_url="https://donnees-data.tpsgc-pwgsc.gc.ca/",
        license="Spend Canada — Public Service and Procurement Canada (Canada)",
        tos_notes="Official spending data published by PSPC (spend.ca open data on the PSEGC data host).",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    @staticmethod
    def _clean(s: pd.Series) -> pd.Series:
        return s.fillna("").map(lambda v: re.sub(r"\s+", " ", str(v)).strip())

    @staticmethod
    def _col(df: pd.DataFrame, *prefixes) -> str:
        for p in prefixes:
            for c in df.columns:
                if str(c).strip().lower().startswith(p.lower()):
                    return str(c).strip()
        return ""

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        # advertising by institution
        ad = self.dir / "ad.csv"
        if ad.exists():
            df = pd.read_csv(ad, encoding="utf-8-sig", dtype=str, keep_default_na=False)
            df.columns = [str(c).strip() for c in df.columns]
            fy = self._clean(df[self._col(df, "Fiscal-Year")])
            dept = self._clean(df[self._col(df, "Department-Name-Nom-du-ministère-eng")])
            amt_cols = [c for c in df.columns if c.lower().startswith(("Expenditures", "DAMOA"))]
            amt = sum(
                (pd.to_numeric(df[c].str.replace(",", "", regex=False), errors="coerce").fillna(0) for c in amt_cols),
                pd.Series(0.0, index=df.index),
            )
            df["_k"] = "spend|ad|" + fy + "|" + dept
            df["_a"] = "Advertising " + fy + ": " + dept
            df["_f"] = fy
            df["_d"] = dept
            df["_amt"] = amt
            name = "sp_ad"
            # materialize once with the record id precomputed (S6)
            con.register(name + "_df", df)
            try:
                con.execute(
                    f"CREATE TEMP TABLE {name} AS SELECT *, 'rec-' || substr(sha256(_k), 1, 24) AS rid FROM {name}_df"
                )
                con.unregister(name + "_df")
            except Exception:
                con.unregister(name + "_df")
                raise
            del df  # the frame now lives in the temp table; drop the Python copy (S6)
            con.execute(
                f"""
                INSERT INTO records
                SELECT rid, 'spend',
                       'ad-' || substr(sha256(_k), 1, 12),
                       'https://www.spend.ca/', ?, ?,
                       TRY_CAST(_f AS DATE), now(), ?,
                       sha256(_k), _a, _amt, 'CAD', FALSE,
                       to_json({{'fiscal_year': _f, 'department': _d, 'type': 'advertising'}})
                FROM "{name}" WHERE _k <> 'x'
                """,
                [self.mirror_url or None, self.snapshot_at, self.fetch_method],
            )
            con.execute(
                f"""
                INSERT INTO entity_mentions
                SELECT rid,
                       NULLIF(UPPER(_d), ''), _d, 'org', 'department'
                FROM "{name}" WHERE NULLIF(_d, '') IS NOT NULL
                """,
            )
            con.execute(f"DROP TABLE IF EXISTS {name}")

        # all spending FY2010-2014 (aggregated to department x commodity x fiscal year)
        sa = None
        for cand in (self.dir / "extracted" / "depenses-tous-spend-all.csv", self.dir / "depenses-tous-spend-all.csv"):
            if cand.exists():
                sa = cand
                break
        if sa is None:
            zips = list(self.dir.glob("*spend-all*.zip"))
            if zips:
                import zipfile

                with zipfile.ZipFile(zips[0]) as z:
                    target = z.namelist()[0]
                    with z.open(target) as src, open(self.dir / "depenses-tous-spend-all.csv", "wb") as out:
                        out.write(src.read())
                sa = self.dir / "depenses-tous-spend-all.csv"
        if sa is not None:
            df = pd.read_csv(sa, encoding="utf-8-sig", dtype=str, keep_default_na=False)
            df.columns = [str(c).strip() for c in df.columns]
            dept = self._clean(df[self._col(df, "department-name_en", "department")])
            cat = self._clean(df[self._col(df, "commodity-category_en", "commodity")])
            fam = self._clean(df[self._col(df, "commodity-family_en")])
            fy_raw = self._clean(df[self._col(df, "fiscal-year_en", "fiscal")])
            fy = fy_raw.str.extract(r"FY(\d{2})-\d{2}")[0].fillna("")
            fy = fy.map(lambda y: ("20" + y + "-" + str(int(y) + 1)) if y else "")
            amt = pd.to_numeric(df["amount_montant"].str.replace(",", "", regex=False), errors="coerce")

            agg = (
                df.assign(_amt=amt, _fy=fy, _dept=dept, _cat=cat, _fam=fam)
                .groupby(["_fy", "_dept", "_cat"], as_index=False)
                .agg(_total=("_amt", "sum"))
            )
            agg["_k"] = "spend|all|" + agg["_fy"] + "|" + agg["_dept"] + "|" + agg["_cat"]
            agg["_a"] = "Spending " + agg["_fy"] + ": " + agg["_dept"] + " — " + agg["_cat"]
            agg["_amt"] = agg["_total"]
            name = "sp_all"
            # materialize once with the record id precomputed (S6)
            con.register(name + "_df", agg)
            try:
                con.execute(
                    f"CREATE TEMP TABLE {name} AS SELECT *, 'rec-' || substr(sha256(_k), 1, 24) AS rid FROM {name}_df"
                )
                con.unregister(name + "_df")
            except Exception:
                con.unregister(name + "_df")
                raise
            del agg  # the frame now lives in the temp table; drop the Python copy (S6)
            con.execute(
                f"""
                INSERT INTO records
                SELECT rid, 'spend',
                       'all-' || substr(sha256(_k), 1, 12),
                       'https://www.spend.ca/', ?, ?,
                       TRY_CAST(LEFT(_fy, 4) || '-04-01' AS DATE), now(), ?,
                       sha256(_k), _a, _amt, 'CAD', FALSE,
                       to_json({{'fiscal_year': _fy, 'department': _dept, 'commodity': _cat, 'type': 'all_spend'}})
                FROM "{name}"
                WHERE _k <> 'x' AND _dept <> ''
                """,
                [self.mirror_url or None, self.snapshot_at, self.fetch_method],
            )
            con.execute(
                f"""
                INSERT INTO entity_mentions
                SELECT rid,
                       NULLIF(UPPER(_dept), ''), _dept, 'org', 'department'
                FROM "{name}" WHERE NULLIF(_dept, '') IS NOT NULL
                """,
            )
            con.execute(f"DROP TABLE IF EXISTS {name}")
