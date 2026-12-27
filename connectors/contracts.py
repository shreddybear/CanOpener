from __future__ import annotations

import pathlib
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec


class ContractsConnector(ConnectorBase):
    SPEC = SourceSpec(
        source_id="contracts",
        display_name="CanadaBuys — Contract history",
        source_class="A",
        live_url="https://canadabuys.canada.ca/opendata/pub/2026-2027-contractHistory-contratsOctroyes.csv",
        mirror_url="",
        license="Open data, PWGSC CanadaBuys (Canada)",
        tos_notes="Official bulk CSV on the CanadaBuys open data site; live fetch. Fiscal-year files are incremental (one per year).",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live", file: str = ""):
        self.dir = pathlib.Path(dir)
        self.file = file
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    def _find_csvs(self) -> list[pathlib.Path]:
        if self.file:
            return [self.dir / self.file]
        files = sorted(self.dir.glob("*contractHistory*.csv"))
        if not files:
            raise SystemExit("no contractHistory CSV in " + str(self.dir))
        return files

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        for f in self._find_csvs():
            self._load_file(con, f)

    def _load_file(self, con: duckdb.DuckDBPyConnection, f: pathlib.Path) -> None:
        df = pd.read_csv(
            f,
            encoding="utf-8-sig",
            dtype=str,
            keep_default_na=False,
            na_values=["null", ""],
            low_memory=False,
        )
        con.register("cb", df)

        con.execute(
            """
            INSERT INTO records
            SELECT
                'rec-' || substr(sha256('contracts|' || COALESCE(NULLIF(TRIM("referenceNumber-numeroReference"), ''), 'row') || '|' || COALESCE(NULLIF(TRIM("amendmentNumber-numeroModification"), ''), '0')), 1, 24),
                'contracts',
                COALESCE(NULLIF(TRIM("referenceNumber-numeroReference"), ''), ''),
                'https://canadabuys.canada.ca/en/procurement',
                ?,
                ?,
                NULLIF(TRIM("contractAwardDate-dateAttributionContrat"), '')::DATE,
                now(),
                ?,
                sha256(COALESCE(NULLIF(TRIM("referenceNumber-numeroReference"), ''), '') || '|' || COALESCE(NULLIF(TRIM("supplierLegalName-nomLegalFournisseur-eng"), ''), '') || '|' || COALESCE(NULLIF(TRIM("contractAmount-montantContrat"), ''), '')),
                'Contract ' || COALESCE(NULLIF(TRIM("referenceNumber-numeroReference"), ''), '(n/a)') || ': ' || COALESCE(NULLIF(TRIM("title-titre-eng"), ''), '(untitled)') || ' — ' || COALESCE(NULLIF(TRIM("supplierStandardizedName-nomNormaliseFournisseur-eng"), ''), NULLIF(TRIM("supplierLegalName-nomLegalFournisseur-eng"), ''), 'unknown supplier'),
                NULLIF(TRIM("contractAmount-montantContrat"), '')::NUMERIC,
                NULLIF(TRIM("contractCurrency-contratMonnaie"), ''),
                FALSE,
                to_json({
                    'total_contract_value': NULLIF(TRIM("totalContractValue-valeurTotaleContrat"), ''),
                    'status': NULLIF(TRIM("contractStatus-statutContrat-eng"), ''),
                    'instrument_type': NULLIF(TRIM("instrumentType-typeInstrument-eng"), ''),
                    'contract_start': NULLIF(TRIM("contractStartDate-contratDateDebut"), ''),
                    'contract_end': NULLIF(TRIM("contractEndDate-dateFinContrat"), ''),
                    'procurement_category': NULLIF(TRIM("procurementCategory-categorieApprovisionnement"), ''),
                    'unspsc_description': NULLIF(TRIM("unspscDescription-eng"), ''),
                    'supplier_city': NULLIF(TRIM("supplierAddressCity-fournisseurAdresseVille-eng"), ''),
                    'supplier_province': NULLIF(TRIM("supplierAddressProvince-fournisseurAdresseProvince-eng"), '')
                })
            FROM cb
            WHERE NULLIF(TRIM("referenceNumber-numeroReference"), '') IS NOT NULL
            """,
            [self.mirror_url or None, self.snapshot_at, self.fetch_method],
        )

        # Both supplier names go in — they are genuinely different strings
        # on most rows — but at most one mention per (record, norm): when the
        # standardized and legal names normalize to the same entity (96,243
        # rows in the 2026-12 dataset) the standardized one wins. The
        # referenceNumber guard matches the records insert, so a row the
        # records table skipped can never leave a mention behind.
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rec_id, norm, raw, 'org', 'supplier'
            FROM (
                SELECT rec_id, norm, raw,
                       ROW_NUMBER() OVER (PARTITION BY rec_id, norm ORDER BY pr) AS rn
                FROM (
                    SELECT 'rec-' || substr(sha256('contracts|' || COALESCE(NULLIF(TRIM("referenceNumber-numeroReference"), ''), 'row') || '|' || COALESCE(NULLIF(TRIM("amendmentNumber-numeroModification"), ''), '0')), 1, 24) AS rec_id,
                           UPPER("supplierStandardizedName-nomNormaliseFournisseur-eng") AS norm,
                           "supplierStandardizedName-nomNormaliseFournisseur-eng" AS raw,
                           0 AS pr
                    FROM cb
                    WHERE NULLIF(TRIM("referenceNumber-numeroReference"), '') IS NOT NULL
                      AND NULLIF(TRIM("supplierStandardizedName-nomNormaliseFournisseur-eng"), '') IS NOT NULL
                    UNION ALL
                    SELECT 'rec-' || substr(sha256('contracts|' || COALESCE(NULLIF(TRIM("referenceNumber-numeroReference"), ''), 'row') || '|' || COALESCE(NULLIF(TRIM("amendmentNumber-numeroModification"), ''), '0')), 1, 24) AS rec_id,
                           UPPER("supplierLegalName-nomLegalFournisseur-eng") AS norm,
                           "supplierLegalName-nomLegalFournisseur-eng" AS raw,
                           1 AS pr
                    FROM cb
                    WHERE NULLIF(TRIM("referenceNumber-numeroReference"), '') IS NOT NULL
                      AND NULLIF(TRIM("supplierLegalName-nomLegalFournisseur-eng"), '') IS NOT NULL
                ) c
            ) d
            WHERE rn = 1
            """
        )
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT 'rec-' || substr(sha256('contracts|' || COALESCE(NULLIF(TRIM("referenceNumber-numeroReference"), ''), 'row') || '|' || COALESCE(NULLIF(TRIM("amendmentNumber-numeroModification"), ''), '0')), 1, 24),
                   NULLIF(UPPER("contractingEntityName-nomEntitContractante-eng"), ''), "contractingEntityName-nomEntitContractante-eng", 'org', 'contracting_department'
            FROM cb
            WHERE NULLIF(TRIM("referenceNumber-numeroReference"), '') IS NOT NULL
              AND NULLIF(TRIM("contractingEntityName-nomEntitContractante-eng"), '') IS NOT NULL
            """
        )
        con.unregister("cb")

    def lookup(self, dsl: dict):
        raise NotImplementedError("contracts is class A (bulk); on-demand lookup not needed")
