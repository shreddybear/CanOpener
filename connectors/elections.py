from __future__ import annotations

import pathlib
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec


class ElectionsConnector(ConnectorBase):
    SPEC = SourceSpec(
        source_id="elections",
        display_name="Elections Canada — Contributions to political entities (as reviewed)",
        source_class="A",
        live_url="https://www.elections.ca/fin/oda/od_cntrbtn_audt_e.zip",
        mirror_url="",
        license="Elections Act open data (Canada)",
        tos_notes="Official bulk zip from Elections Canada open data; live fetch from elections.ca.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def _find_csv(self) -> pathlib.Path:
        p = self.dir / "PoliticalFinance" / "od_cntrbtn_audt_e.csv"
        if p.exists():
            return p
        for f in self.dir.glob("**/od_cntrbtn_audt_e.csv"):
            return f
        raise SystemExit("od_cntrbtn_audt_e.csv not found in " + str(self.dir))

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        df = pd.read_csv(
            self._find_csv(),
            encoding="utf-8-sig",
            dtype=str,
            keep_default_na=False,
            na_values=["null", ""],
            low_memory=False,
        )
        df = df.drop_duplicates()
        keycols = [
            "Form ID",
            "Part Number of Return",
            "Recipient",
            "Contributor name",
            "Contribution Received date",
            "Monetary amount",
            "Contributor type",
            "Financial Report part",
        ]
        parts = [df[c].fillna("").astype(str) for c in keycols]
        s = parts[0]
        for p_ in parts[1:]:
            s = s + "|" + p_
        g = df.groupby(s, sort=False).cumcount()
        df["_key"] = s + "|" + g.astype(str)
        # materialize the frame once (with the record id precomputed) and
        # point every insert at the temp table — re-reading the registered
        # DataFrame six times is what made the load slow (S6)
        con.register("elec_df", df)
        try:
            con.execute(
                """
                CREATE TEMP TABLE elec AS
                SELECT *, 'rec-' || substr(sha256('elections|' || "_key"), 1, 24) AS rid
                FROM elec_df
                """
            )
            con.unregister("elec_df")
        except Exception:
            con.unregister("elec_df")
            raise
        del df  # the frame now lives in the temp table; drop the Python copy (S6)

        con.execute(
            """
            INSERT INTO records
            SELECT
                rid,
                'elections',
                COALESCE("Form ID", '') || '/' || COALESCE("Part Number of Return", ''),
                'https://www.elections.ca/fin/oda/',
                ?,
                ?,
                CASE WHEN TRIM("Contribution Received date") ~ '^(19[5-9][0-9]|20[0-2][0-9])-[01][0-9]-[0-3][0-9]$' THEN TRIM("Contribution Received date")::DATE ELSE NULL END,
                now(),
                ?,
                sha256(COALESCE("Form ID", '') || '|' || COALESCE("Contributor name", '') || '|' || COALESCE("Contribution Received date", '') || '|' || COALESCE("Monetary amount", '')),
                'Contribution ' || COALESCE(NULLIF(TRIM("Monetary amount"), ''), '0') || ' to ' || COALESCE(NULLIF(TRIM("Recipient"), ''), '(unknown recipient)') || ' from ' || COALESCE(NULLIF(TRIM("Contributor name"), ''), '(anonymous)'),
                NULLIF(TRIM("Monetary amount"), '')::NUMERIC,
                'CAD',
                FALSE,
                to_json({
                    'contributor_type': NULLIF(TRIM("Contributor type"), ''),
                    'party': NULLIF(TRIM("Political Party of Recipient"), ''),
                    'electoral_district': NULLIF(TRIM("Electoral District"), ''),
                    'electoral_event': NULLIF(TRIM("Electoral event"), ''),
                    'contributor_city': NULLIF(TRIM("Contributor City"), ''),
                    'contributor_province': NULLIF(TRIM("Contributor Province"), ''),
                    'contributor_postal': NULLIF(TRIM("Contributor Postal code"), ''),
                    'non_monetary_amount': NULLIF(TRIM("Non-Monetary amount"), ''),
                    'leadership_contestant': NULLIF(TRIM("Leadership contestant"), ''),
                    'financial_report': NULLIF(TRIM("Financial Report"), '')
                })
            FROM elec
            WHERE NULLIF(TRIM("Recipient"), '') IS NOT NULL
            """,
            [self.mirror_url or None, self.snapshot_at, self.fetch_method],
        )

        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER(TRIM(COALESCE("Recipient last name", '') || ' ' || COALESCE("Recipient first name", ''))), ''),
                   NULLIF(TRIM(COALESCE("Recipient last name", '') || ' ' || COALESCE("Recipient first name", '')), ''),
                   'person', 'recipient'
            FROM elec
            WHERE NULLIF(TRIM(COALESCE("Recipient last name", '') || ' ' || COALESCE("Recipient first name", '')), '') IS NOT NULL
            """
        )
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER("Political Party of Recipient"), ''), "Political Party of Recipient", 'org', 'party'
            FROM elec
            WHERE NULLIF(TRIM("Political Party of Recipient"), '') IS NOT NULL
            """
        )
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER(TRIM(COALESCE("Contributor last name", '') || ' ' || COALESCE("Contributor first name", ''))), ''),
                   NULLIF(TRIM(COALESCE("Contributor last name", '') || ' ' || COALESCE("Contributor first name", '')), ''),
                   'person', 'contributor'
            FROM elec
            WHERE NULLIF(TRIM(COALESCE("Contributor last name", '') || ' ' || COALESCE("Contributor first name", '')), '') IS NOT NULL
            """
        )
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER("Contributor name"), ''), "Contributor name", 'org', 'contributor_organization'
            FROM elec
            WHERE NULLIF(TRIM("Contributor name"), '') IS NOT NULL
              AND NULLIF(TRIM("Contributor last name"), '') IS NULL
            """
        )
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER(TRIM("Leadership contestant")), ''), TRIM("Leadership contestant"), 'person', 'leadership_contestant'
            FROM elec
            WHERE NULLIF(TRIM("Leadership contestant"), '') IS NOT NULL
            """
        )
        con.execute("DROP TABLE IF EXISTS elec")

    def lookup(self, dsl: dict):
        raise NotImplementedError("elections is class A (bulk); on-demand lookup not needed")
