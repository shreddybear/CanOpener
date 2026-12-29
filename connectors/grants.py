from __future__ import annotations

import pathlib
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec

# nothing-values the source publishes in optional fields
_PLACEHOLDERS = ("", "None", "N/A", "null")


class GrantsConnector(ConnectorBase):
    SPEC = SourceSpec(
        source_id="grants",
        display_name="Proactive Disclosure — Grants and Contributions",
        source_class="A",
        live_url="https://open.canada.ca/data/dataset/432527ab-7aac-45b5-81d6-7597107a7013/resource/1d15a62f-5656-49ad-8c88-f40ce689d831/download/grants.csv",
        mirror_url="",
        license="Proactive disclosure, Government Financial Reporting Act (Canada)",
        tos_notes="Official bulk CSV on the Open Government Portal (~2.5 GB); live fetch from open.canada.ca.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def _find_csv(self) -> pathlib.Path:
        for f in self.dir.glob("grants*.csv"):
            return f
        raise SystemExit("no grants CSV in " + str(self.dir))

    @staticmethod
    def _clean(series: pd.Series) -> pd.Series:
        """Trim and null the placeholder values the source publishes."""
        s = series.fillna("").astype(str).str.strip()
        return s.mask(s.isin(_PLACEHOLDERS), "")

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        df = pd.read_csv(
            self._find_csv(),
            encoding="utf-8-sig",
            dtype=str,
            keep_default_na=False,
            na_values=["null", ""],
            low_memory=False,
        )
        parts = [df[c].fillna("").astype(str) for c in
                 ["ref_number", "amendment_number", "recipient_legal_name", "agreement_value",
                  "agreement_start_date", "owner_org_title", "agreement_number"]]
        s = parts[0]
        for p_ in parts[1:]:
            s = s + "|" + p_
        df["_key"] = s
        # One agreement can span several CSV rows: the original plus one row
        # per amendment, each repeating the full agreement value. A
        # ref_number + agreement_number + recipient is one agreement, so
        # group on that and keep only its latest version. The business
        # number names the recipient even when its legal name changed
        # between versions; without one, the legal name does.
        df["_ref"] = self._clean(df["ref_number"])
        df["_ag"] = self._clean(df["agreement_number"])
        biz = self._clean(df["recipient_business_number"])
        name = self._clean(df["recipient_legal_name"])
        df["_rkey"] = "name:" + name
        m = biz != ""
        df.loc[m, "_rkey"] = "bin:" + biz[m]
        df["_am"] = pd.to_numeric(
            df["amendment_number"].fillna("").astype(str).str.strip(), errors="coerce"
        ).fillna(-1).astype("int64")
        df["_amdate"] = self._clean(df["amendment_date"])
        # materialize the frame once (with the record id precomputed) and
        # point every insert at the temp table (S6)
        con.register("gr_df", df)
        try:
            con.execute(
                """
                CREATE TEMP TABLE gr AS
                SELECT *, 'rec-' || substr(sha256('grants|' || "_key"), 1, 24) AS rid
                FROM gr_df
                """
            )
            con.unregister("gr_df")
        except Exception:
            con.unregister("gr_df")
            raise
        del df  # the frame now lives in the temp table; drop the Python copy (S6)

        con.execute(
            """
            CREATE TEMP TABLE grk AS
            SELECT gr.*,
                   ROW_NUMBER() OVER (
                       PARTITION BY _ref, _ag, _rkey
                       ORDER BY _am DESC, _amdate DESC,
                                TRIM(COALESCE("agreement_end_date", '')) DESC, rid
                   ) AS rn
            FROM gr
            WHERE _ref <> ''
            """
        )
        # every version of each agreement (oldest first), so the kept row
        # carries its own history
        con.execute(
            """
            CREATE TEMP TABLE grh AS
            SELECT k.rid,
                   list({
                       'amendment_number': NULLIF(TRIM(g.amendment_number), ''),
                       'amendment_date': NULLIF(TRIM(COALESCE(g.amendment_date, '')), ''),
                       'recipient_legal_name': NULLIF(TRIM(COALESCE(g.recipient_legal_name, '')), ''),
                       'agreement_value': NULLIF(TRIM(COALESCE(g.agreement_value, '')), '')::NUMERIC,
                       'agreement_start_date': NULLIF(TRIM(COALESCE(g.agreement_start_date, '')), ''),
                       'agreement_end_date': NULLIF(TRIM(COALESCE(g.agreement_end_date, '')), '')
                   } ORDER BY g._am ASC, g._amdate ASC, g.rid) AS hist
            FROM grk k
            JOIN grk g ON g._ref = k._ref AND g._ag = k._ag AND g._rkey = k._rkey
            WHERE k.rn = 1
            GROUP BY k.rid
            """
        )

        con.execute(
            """
            INSERT INTO records
            SELECT
                k.rid,
                'grants',
                COALESCE(NULLIF(TRIM("ref_number"), ''), ''),
                'https://open.canada.ca/data/en/dataset/432527ab-7aac-45b5-81d6-7597107a7013',
                ?,
                ?,
                CASE WHEN TRIM("agreement_start_date") ~ '^(19[5-9][0-9]|20[0-2][0-9])-[01][0-9]-[0-3][0-9]$' THEN TRIM("agreement_start_date")::DATE ELSE NULL END,
                now(),
                ?,
                sha256(COALESCE(NULLIF(TRIM("ref_number"), ''), '') || '|' || COALESCE(NULLIF(TRIM("recipient_legal_name"), ''), '') || '|' || COALESCE(NULLIF(TRIM("agreement_value"), ''), '')),
                COALESCE(NULLIF(TRIM("agreement_title_en"), ''), '(untitled grant)') || ' — ' || COALESCE(NULLIF(TRIM(split_part("recipient_operating_name", '|', 1)), ''), NULLIF(TRIM(split_part("recipient_legal_name", '|', 1)), ''), 'unknown recipient'),
                NULLIF(TRIM("agreement_value"), '')::NUMERIC,
                CASE WHEN NULLIF(TRIM("foreign_currency_type"), '') IS NULL THEN 'CAD' ELSE 'FX' END,
                FALSE,
                to_json({
                    'agreement_type': NULLIF(TRIM("agreement_type"), ''),
                    'recipient_type': NULLIF(TRIM("recipient_type"), ''),
                    'program': NULLIF(TRIM("prog_name_en"), ''),
                    'program_purpose': NULLIF(TRIM("prog_purpose_en"), ''),
                    'description': NULLIF(TRIM("description_en"), ''),
                    'expected_results': NULLIF(TRIM("expected_results_en"), ''),
                    'additional_information': NULLIF(TRIM("additional_information_en"), ''),
                    'agreement_number': NULLIF(TRIM("agreement_number"), ''),
                    'amendment_number': NULLIF(TRIM("amendment_number"), ''),
                    'amendment_date': NULLIF(TRIM(COALESCE("amendment_date", '')), ''),
                    'agreement_end_date': NULLIF(TRIM("agreement_end_date"), ''),
                    'owner_org_title': NULLIF(TRIM("owner_org_title"), ''),
                    'recipient_country': NULLIF(TRIM("recipient_country"), ''),
                    'recipient_province': NULLIF(TRIM("recipient_province"), ''),
                    'recipient_city': NULLIF(TRIM("recipient_city"), ''),
                    'recipient_postal': NULLIF(TRIM("recipient_postal_code"), ''),
                    'federal_riding': NULLIF(TRIM("federal_riding_name_en"), ''),
                    'naics': NULLIF(TRIM("naics_identifier"), ''),
                    'amendment_history': h.hist
                })
            FROM grk k
            LEFT JOIN grh h ON h.rid = k.rid
            WHERE k.rn = 1
            """,
            [self.mirror_url or None, self.snapshot_at, self.fetch_method],
        )

        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER(split_part("recipient_legal_name", '|', 1)), ''), split_part("recipient_legal_name", '|', 1), 'org', 'recipient'
            FROM grk
            WHERE rn = 1 AND NULLIF(TRIM("recipient_legal_name"), '') IS NOT NULL
            """
        )
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER("owner_org_title"), ''), "owner_org_title", 'org', 'granting_department'
            FROM grk
            WHERE rn = 1 AND NULLIF(TRIM("owner_org_title"), '') IS NOT NULL
            """
        )
        con.execute("DROP TABLE IF EXISTS gr")
        con.execute("DROP TABLE IF EXISTS grk")
        con.execute("DROP TABLE IF EXISTS grh")

    def lookup(self, dsl: dict):
        raise NotImplementedError("grants is class A (bulk); on-demand lookup not needed")
