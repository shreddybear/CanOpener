from __future__ import annotations

import pathlib
import re
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec

ELECTION_DATES = {"42": "2015-10-02", "43": "2019-10-21", "44": "2021-09-20"}


class ElectionsResultsConnector(ConnectorBase):
    SPEC = SourceSpec(
        source_id="elections_results",
        display_name="Elections Canada — general election returns (candidates, districts)",
        source_class="A",
        live_url="https://www.elections.ca/",
        mirror_url="",
        license="Elections Canada official voting results (Canada)",
        tos_notes="Official General Election results published by Elections Canada / CKAN: Table 11 (district summaries) and Table 12 (candidate lists) for the 42nd, 43rd and 44th General Elections.",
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
    def _col(df: pd.DataFrame, prefix: str) -> str:
        for c in df.columns:
            if str(c).strip().lower().startswith(prefix.lower()):
                return str(c).strip()
        return ""

    @staticmethod
    def _split(cand: str) -> tuple[str, str]:
        known = [
            ("liberal/libéral", "Liberal"), ("conservative/conservateur", "Conservative"),
            ("bloc québécois", "Bloc Quebecois"), ("ndp/npd", "NDP"),
            ("green/verte", "Green"), ("people's party/parti populaire", "People's Party"),
            ("independent/indépendant", "Independent"),
        ]
        cl = cand.lower()
        for frac, party in known:
            i = cl.find(frac)
            if i >= 0:
                return re.sub(r"\s+", " ", cand[:i]).strip(" -/"), party
        return cand.strip(), ""

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        for f in sorted(self.dir.glob("*.csv")):
            m = re.search(r"(\d{2})", f.name)
            parliament = m.group(1) if m else ""
            date = ELECTION_DATES.get(parliament, "1970-01-01")
            df = pd.read_csv(f, encoding="utf-8-sig", dtype=str, keep_default_na=False, na_values=["null", ""])
            df.columns = [str(c).strip() for c in df.columns]
            is_cand = f.name.startswith("candidates")

            dist = self._clean(df[self._col(df, "Electoral District Name")])
            prov = self._clean(df[self._col(df, "Province")])

            if is_cand:
                cand_raw = self._clean(df[self._col(df, "Candidate")]).str.replace(" **", " ", regex=False)
                split = [self._split(v) for v in cand_raw.tolist()]
                cand = pd.Series([s[0] for s in split], index=df.index)
                party = pd.Series([s[1] for s in split], index=df.index)
                res = self._clean(df[self._col(df, "Candidate Residence")])
                occ = self._clean(df[self._col(df, "Candidate Occupation")])
                vcol = [c for c in df.columns if "Votes" in c and "Percentage" not in c]
                votes = df[vcol[0]].fillna("").astype(str) if vcol else pd.Series("", index=df.index)
                df["_a"] = "Candidate: " + cand + " — " + dist + ", " + prov + f" ({parliament}th election)"
                df["_b"] = cand
                df["_c"] = party
                df["_d"] = dist
                df["_e"] = prov
                df["_f"] = votes
                df["_g"] = res
                df["_h"] = occ
                df["_i"] = "person"
                df["_j"] = "candidate"
                df["_k"] = "elections_results|cand|" + parliament + "|" + prov + "|" + dist + "|" + cand
            else:
                elec = self._clean(df[self._col(df, "Elected Candidate")])
                base = "Election results: " + dist + ", " + prov + f" ({parliament}th)"
                df["_a"] = base + elec.map(lambda e: " — elected: " + e if e else "")
                df["_b"] = elec
                df["_c"] = ""
                df["_d"] = dist
                df["_e"] = prov
                df["_f"] = ""
                df["_g"] = ""
                df["_h"] = ""
                df["_i"] = "person"
                df["_j"] = "elected"
                df["_k"] = "elections_results|dist|" + parliament + "|" + prov + "|" + dist

            df["_k"] = df["_k"].replace("", "x")
            name = f"ev_{parliament}_{1 if is_cand else 2}"
            con.register(name, df)
            con.execute(
                f"""
                INSERT INTO records
                SELECT 'rec-' || substr(sha256(_k), 1, 24), 'elections_results',
                       '{'cand' if is_cand else 'dist'}-{parliament}' || substr(sha256(_k), 1, 10),
                       'https://www.elections.ca/', ?, ?, DATE '{date}', now(), ?,
                       sha256(_k), _a, NULL, 'CAD', FALSE,
                       to_json({{'district': _d, 'province': _e, 'votes': NULLIF(_f, ''),
                                'residence': _g, 'occupation': _h}})
                FROM "{name}"
                WHERE _k <> 'x'
                """,
                [self.mirror_url or None, self.snapshot_at, self.fetch_method],
            )
            con.execute(
                f"""
                INSERT INTO entity_mentions
                SELECT 'rec-' || substr(sha256(_k), 1, 24),
                       NULLIF(UPPER(_b), ''), _b, _i, _j
                FROM "{name}" WHERE NULLIF(_b, '') IS NOT NULL
                """,
            )
            con.execute(
                f"""
                INSERT INTO entity_mentions
                SELECT 'rec-' || substr(sha256(_k), 1, 24),
                       NULLIF(UPPER(_c), ''), _c, 'org', 'party'
                FROM "{name}" WHERE NULLIF(_c, '') IS NOT NULL
                """,
            )
            con.unregister(name)
