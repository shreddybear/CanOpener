from __future__ import annotations

import pathlib
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec


class TravelConnector(ConnectorBase):
    SPEC = SourceSpec(
        source_id="travel",
        display_name="Proactive Disclosure — Travel Expenses (2018-)",
        source_class="A",
        live_url="https://open.canada.ca/data/dataset/009f9a49-c2d9-4d29-a6d4-1a228da335ce/resource/8282db2a-878f-475c-af10-ad56aa8fa72c/download/travelq.csv",
        mirror_url="",
        license="Proactive disclosure, Directive on Travel (Canada)",
        tos_notes="Official bulk CSV on the Open Government Portal; live fetch from open.canada.ca.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        df = pd.read_csv(
            self.dir / "travelq.csv",
            encoding="utf-8-sig",
            dtype=str,
            keep_default_na=False,
            na_values=["null", ""],
        )
        # materialize the frame once (with the record id precomputed) and
        # point every insert at the temp table (S6)
        con.register("travel_df", df)
        try:
            con.execute(
                """
                CREATE TEMP TABLE travel AS
                SELECT *, 'rec-' || substr(sha256('travel|' || "ref_number" || '|' || COALESCE("start_date", '') || '|' || COALESCE("name", '') || '|' || COALESCE("total", '') || '|' || COALESCE("owner_org_title", '')), 1, 24) AS rid
                FROM travel_df
                """
            )
            con.unregister("travel_df")
        except Exception:
            con.unregister("travel_df")
            raise
        del df  # the frame now lives in the temp table; drop the Python copy (S6)


        con.execute(
            """
            INSERT INTO records
            SELECT
                rid,
                'travel',
                "ref_number",
                'https://open.canada.ca/data/en/dataset/009f9a49-c2d9-4d29-a6d4-1a228da335ce',
                ?,
                ?,
                CASE WHEN TRIM("start_date") ~ '^(19[5-9][0-9]|20[0-2][0-9])-[01][0-9]-[0-3][0-9]$' THEN TRIM("start_date")::DATE ELSE NULL END,
                now(),
                ?,
                sha256("ref_number" || '|' || COALESCE("name", '') || '|' || COALESCE("owner_org_title", '') || '|' || COALESCE("start_date", '')),
                'Travel ' || "ref_number" || ': ' || COALESCE(NULLIF(TRIM("name"), ''), '(unknown traveller)') || ' — ' || COALESCE(NULLIF(TRIM("owner_org_title"), ''), 'unknown department') || ' to ' || COALESCE(NULLIF(TRIM("destination_en"), ''), '(destination n/a)'),
                NULLIF(TRIM("total"), '')::NUMERIC,
                'CAD',
                FALSE,
                to_json({
                    'disclosure_group': NULLIF(TRIM("disclosure_group"), ''),
                    'traveller_title': NULLIF(TRIM("title_en"), ''),
                    'purpose': NULLIF(TRIM("purpose_en"), ''),
                    'end_date': NULLIF(TRIM("end_date"), ''),
                    'destination': NULLIF(TRIM("destination_en"), ''),
                    'airfare': NULLIF(TRIM("airfare"), ''),
                    'lodging': NULLIF(TRIM("lodging"), ''),
                    'meals': NULLIF(TRIM("meals"), ''),
                    'other_transport': NULLIF(TRIM("other_transport"), ''),
                    'other_expenses': NULLIF(TRIM("other_expenses"), '')
                })
            FROM travel
            WHERE NULLIF(TRIM("ref_number"), '') IS NOT NULL
            """,
            [self.mirror_url or None, self.snapshot_at, self.fetch_method],
        )

        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER("name"), ''), "name", 'person', 'traveller'
            FROM travel
            WHERE NULLIF(TRIM("name"), '') IS NOT NULL
            """
        )
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER("owner_org_title"), ''), "owner_org_title", 'org', 'institution'
            FROM travel
            WHERE NULLIF(TRIM("owner_org_title"), '') IS NOT NULL
            """
        )
        con.execute("DROP TABLE IF EXISTS travel")

    def lookup(self, dsl: dict):
        raise NotImplementedError("travel is class A (bulk); on-demand lookup not needed")
