from __future__ import annotations

from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec


class ContractsPDConnector(ConnectorBase):
    """Proactive Disclosure — Government Contracts over $10,000.

    This is the bulk counterpart of the live `contracts` portal section
    (search.open.canada.ca/contracts). The CanadaBuys `contracts` source is a
    separate procurement dataset; this one is the per-department disclosure.
    """

    SPEC = SourceSpec(
        source_id="contracts_pd",
        display_name="Proactive Disclosure — Government Contracts over $10,000",
        source_class="A",
        live_url="https://open.canada.ca/data/dataset/d8f85d91-7dec-4fd1-8055-483b77225d8b/resource/fac950c0-00d5-4ec1-a4d3-9cbebf98a305/download/contracts.csv",
        mirror_url="",
        license="Proactive disclosure, Directive on Contracts (Canada)",
        tos_notes="Official bulk CSV on the Open Government Portal; live fetch from open.canada.ca.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = dir
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        df = pd.read_csv(
            self._csv(),
            encoding="utf-8-sig",
            dtype=str,
            keep_default_na=False,
            na_values=["null", ""],
        )
        # materialize the frame once (with the record id precomputed) and
        # point every insert at the temp table (S6)
        con.register("cprd_df", df)
        try:
            con.execute(
                """
                CREATE TEMP TABLE cprd AS
                SELECT *, 'rec-' || substr(sha256('contracts_pd|' || "reference_number" || '|' || COALESCE("vendor_name", '') || '|' || COALESCE("contract_date", '') || '|' || COALESCE("contract_value", '') || '|' || COALESCE("owner_org", '')), 1, 24) AS rid
                FROM cprd_df
                """
            )
            con.unregister("cprd_df")
        except Exception:
            con.unregister("cprd_df")
            raise
        del df  # the frame now lives in the temp table; drop the Python copy (S6)

        con.execute(
            """
            INSERT INTO records
            SELECT
                rid,
                'contracts_pd',
                "reference_number",
                'https://open.canada.ca/data/en/dataset/d8f85d91-7dec-4fd1-8055-483b77225d8b',
                ?,
                ?,
                CASE WHEN TRIM("contract_date") ~ '^(19[5-9][0-9]|20[0-2][0-9])-[01][0-9]-[0-3][0-9]$' THEN TRIM("contract_date")::DATE ELSE NULL END,
                now(),
                ?,
                sha256("reference_number" || '|' || COALESCE("vendor_name", '') || '|' || COALESCE("contract_value", '')),
                'Contract ' || "reference_number" || ': ' || COALESCE(NULLIF(TRIM("vendor_name"), ''), '(vendor n/a)')
                    || ' — ' || COALESCE(NULLIF(TRIM("buyer_name"), ''), 'unknown department')
                    || ': ' || LEFT(COALESCE(NULLIF(TRIM("description_en"), ''), 'no description'), 90),
                NULLIF(TRIM("contract_value"), '')::NUMERIC,
                'CAD',
                FALSE,
                to_json({
                    'procurement_id': NULLIF(TRIM("procurement_id"), ''),
                    'description': NULLIF(TRIM("description_en"), ''),
                    'buyer': NULLIF(TRIM("buyer_name"), ''),
                    'contract_period_start': NULLIF(TRIM("contract_period_start"), ''),
                    'delivery_date': NULLIF(TRIM("delivery_date"), ''),
                    'original_value': NULLIF(TRIM("original_value"), ''),
                    'amendment_value': NULLIF(TRIM("amendment_value"), ''),
                    'instrument_type': NULLIF(TRIM("instrument_type"), ''),
                    'commodity_type': NULLIF(TRIM("commodity_type"), ''),
                    'country_of_vendor': NULLIF(TRIM("country_of_vendor"), ''),
                    'economic_object_code': NULLIF(TRIM("economic_object_code"), ''),
                    'reporting_period': NULLIF(TRIM("reporting_period"), ''),
                    'indigenous_business': NULLIF(TRIM("indigenous_business"), ''),
                    'trade_agreement': NULLIF(TRIM("trade_agreement"), '')
                })
            FROM cprd
            WHERE NULLIF(TRIM("reference_number"), '') IS NOT NULL
            """,
            [self.mirror_url or None, self.snapshot_at, self.fetch_method],
        )

        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER("vendor_name"), ''), "vendor_name", 'org', 'supplier'
            FROM cprd
            WHERE NULLIF(TRIM("vendor_name"), '') IS NOT NULL
            """
        )
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER("owner_org_title"), ''), "owner_org_title", 'org', 'institution'
            FROM cprd
            WHERE NULLIF(TRIM("owner_org_title"), '') IS NOT NULL
            """
        )
        con.execute("DROP TABLE IF EXISTS cprd")

    def _csv(self):
        import pathlib

        p = pathlib.Path(self.dir)
        for name in ("contracts.csv", "contracts-over-10k.csv"):
            if (p / name).exists():
                return p / name
        return p / "contracts.csv"

    def lookup(self, dsl: dict):
        raise NotImplementedError("contracts_pd is class A (bulk); on-demand lookup not needed")
