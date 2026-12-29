from __future__ import annotations

from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec


class AtiConnector(ConnectorBase):
    """Access to Information — completed request summaries (bulk).

    Official bulk export of completed ATIP request summaries. This is the bulk
    counterpart of the live `ati` portal section; it replaces the small
    on-demand cache with the full official dataset.
    """

    SPEC = SourceSpec(
        source_id="ati",
        display_name="Access to Information — completed request summaries",
        source_class="A",
        live_url="https://open.canada.ca/data/dataset/0797e893-751e-4695-8229-a5066e4fe43c/resource/19383ca2-b01a-487d-88f7-e1ffbc7d39c2/download/ati-all.csv",
        mirror_url="",
        license="Open Government Licence - Canada",
        tos_notes="Official bulk CSV of completed ATIP request summaries on the Open Government Portal.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = dir
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        import pathlib

        p = pathlib.Path(self.dir)
        csv_path = p / "ati-all.csv"
        if not csv_path.exists():
            csv_path = p / "ati.csv"
        df = pd.read_csv(csv_path, encoding="utf-8-sig", dtype=str, keep_default_na=False, na_values=["null", ""])
        # A request is one (number, year, month, department) — the source
        # occasionally re-discloses the same request with whitespace variants
        # in the department code, so trim the identity fields and keep one row
        # per real request (R2-16).
        for c in ("request_number", "year", "month", "owner_org"):
            if c in df.columns:
                df[c] = df[c].fillna("").astype(str).str.strip()
        df = df.drop_duplicates(subset=["request_number", "year", "month", "owner_org"], keep="first")
        # materialize the frame once (with the record id precomputed) and
        # point every insert at the temp table (S6)
        con.register("ati_df", df)
        try:
            con.execute(
                """
                CREATE TEMP TABLE ati AS
                SELECT *, 'rec-' || substr(sha256('ati|' || "request_number" || '|' || TRIM("year") || '|' || TRIM("month") || '|' || COALESCE("owner_org", '')), 1, 24) AS rid
                FROM ati_df
                """
            )
            con.unregister("ati_df")
        except Exception:
            con.unregister("ati_df")
            raise
        del df  # the frame now lives in the temp table; drop the Python copy (S6)

        con.execute(
            """
            INSERT INTO records
            SELECT
                rid,
                'ati',
                "request_number",
                'https://open.canada.ca/data/en/dataset/0797e893-751e-4695-8229-a5066e4fe43c',
                ?,
                ?,
                CASE WHEN TRIM("year") ~ '^(19[5-9][0-9]|20[0-2][0-9])$' AND TRIM("month") ~ '^[0-9][0-9]?$'
                     THEN (TRIM("year") || '-' || LPAD(TRIM("month"), 2, '0') || '-01')::DATE ELSE NULL END,
                now(),
                ?,
                sha256("request_number" || '|' || TRIM("year") || '|' || TRIM("month")),
                LEFT(COALESCE(NULLIF(TRIM("summary_en"), ''), 'ATIP request'), 120),
                NULL,
                NULL,
                FALSE,
                to_json({
                    'request_number': NULLIF(TRIM("request_number"), ''),
                    'year': NULLIF(TRIM("year"), ''),
                    'month': NULLIF(TRIM("month"), ''),
                    'disposition': NULLIF(TRIM("disposition"), ''),
                    'pages': NULLIF(TRIM("pages"), ''),
                    'owner_org': NULLIF(TRIM("owner_org"), ''),
                    'owner_org_title': NULLIF(TRIM("owner_org_title"), ''),
                    'umd_number': NULLIF(TRIM("umd_number"), '')
                })
            FROM ati
            WHERE NULLIF(TRIM("request_number"), '') IS NOT NULL
            """,
            [self.mirror_url or None, self.snapshot_at, self.fetch_method],
        )

        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER("owner_org_title"), ''), "owner_org_title", 'org', 'institution'
            FROM ati
            WHERE NULLIF(TRIM("owner_org_title"), '') IS NOT NULL
            """
        )
        con.execute("DROP TABLE IF EXISTS ati")

    def lookup(self, dsl: dict):
        raise NotImplementedError("ati is class A (bulk); on-demand lookup not needed")
