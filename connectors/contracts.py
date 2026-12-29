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
        # One contract (referenceNumber) can span several CSV rows — the
        # original plus one row per amendment — and its history is split
        # across the fiscal-year files, so every file is loaded together and
        # grouped once. contractAmount is the per-amendment delta (it can be
        # negative); totalContractValue is the contract's total, repeated on
        # every row. The kept (latest) row counts that total once; earlier
        # amendments are carried in extra.amendment_history (R2-16).
        frames = []
        for f in self._find_csvs():
            frames.append(
                pd.read_csv(
                    f,
                    encoding="utf-8-sig",
                    dtype=str,
                    keep_default_na=False,
                    na_values=["null", ""],
                    low_memory=False,
                )
            )
        df = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]
        con.register("cb_df", df)
        try:
            con.execute(
                """
                CREATE TEMP TABLE cb AS
                SELECT *,
                       TRIM("referenceNumber-numeroReference") AS _ref,
                       TRY_CAST(NULLIF(TRIM("amendmentNumber-numeroModification"), '') AS INTEGER) AS _am,
                       'rec-' || substr(sha256('contracts|' || TRIM("referenceNumber-numeroReference")), 1, 24) AS rid
                FROM cb_df
                """
            )
            con.unregister("cb_df")
        except Exception:
            con.unregister("cb_df")
            raise
        del df  # the frame now lives in the temp table; drop the Python copy (S6)

        con.execute(
            """
            CREATE TEMP TABLE cbk AS
            SELECT cb.*,
                   ROW_NUMBER() OVER (
                       PARTITION BY _ref
                       ORDER BY _am DESC NULLS LAST,
                                TRIM(COALESCE("amendmentDate-dateModification", '')) DESC,
                                TRIM(COALESCE("publicationDate-datePublication", '')) DESC,
                                rid
                   ) AS rn
            FROM cb
            WHERE _ref <> ''
            """
        )
        # every version of each contract (oldest first), so the kept row
        # carries its own amendment history
        con.execute(
            """
            CREATE TEMP TABLE cbh AS
            SELECT k.rid,
                   list({
                       'amendment_number': NULLIF(TRIM(g."amendmentNumber-numeroModification"), ''),
                       'amendment_date': NULLIF(TRIM(COALESCE(g."amendmentDate-dateModification", '')), ''),
                       'contract_amount': NULLIF(TRIM(COALESCE(g."contractAmount-montantContrat", '')), '')::NUMERIC,
                       'publication_date': NULLIF(TRIM(COALESCE(g."publicationDate-datePublication", '')), '')
                   } ORDER BY g._am ASC NULLS LAST,
                               TRIM(COALESCE(g."amendmentDate-dateModification", '')) ASC,
                               g.rid) AS hist
            FROM cbk k
            JOIN cbk g ON g._ref = k._ref
            WHERE k.rn = 1
            GROUP BY k.rid
            """
        )

        con.execute(
            """
            INSERT INTO records
            SELECT
                k.rid,
                'contracts',
                k._ref,
                'https://canadabuys.canada.ca/en/procurement',
                ?,
                ?,
                NULLIF(TRIM("contractAwardDate-dateAttributionContrat"), '')::DATE,
                now(),
                ?,
                sha256(k._ref || '|' || COALESCE(NULLIF(TRIM("supplierLegalName-nomLegalFournisseur-eng"), ''), '') || '|' || COALESCE(NULLIF(TRIM("totalContractValue-valeurTotaleContrat"), ''), '')),
                'Contract ' || k._ref || ': ' || COALESCE(NULLIF(TRIM("title-titre-eng"), ''), '(untitled)') || ' — ' || COALESCE(NULLIF(TRIM("supplierStandardizedName-nomNormaliseFournisseur-eng"), ''), NULLIF(TRIM("supplierLegalName-nomLegalFournisseur-eng"), ''), 'unknown supplier'),
                COALESCE(NULLIF(TRIM("totalContractValue-valeurTotaleContrat"), ''), NULLIF(TRIM("contractAmount-montantContrat"), ''))::NUMERIC,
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
                    'supplier_province': NULLIF(TRIM("supplierAddressProvince-fournisseurAdresseProvince-eng"), ''),
                    'amendment_history': h.hist
                })
            FROM cbk k
            LEFT JOIN cbh h ON h.rid = k.rid
            WHERE k.rn = 1
            """,
            [self.mirror_url or None, self.snapshot_at, self.fetch_method],
        )

        # Both supplier names go in — they are genuinely different strings
        # on most rows — but at most one mention per (record, norm): when the
        # standardized and legal names normalize to the same entity the
        # standardized one wins. Only the kept (latest) row of each contract
        # is referenced, so a contract can never leave a mention behind more
        # than once.
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rec_id, norm, raw, 'org', 'supplier'
            FROM (
                SELECT rec_id, norm, raw,
                       ROW_NUMBER() OVER (PARTITION BY rec_id, norm ORDER BY pr) AS rn
                FROM (
                    SELECT rid AS rec_id,
                           UPPER("supplierStandardizedName-nomNormaliseFournisseur-eng") AS norm,
                           "supplierStandardizedName-nomNormaliseFournisseur-eng" AS raw,
                           0 AS pr
                    FROM cbk
                    WHERE rn = 1
                      AND NULLIF(TRIM("supplierStandardizedName-nomNormaliseFournisseur-eng"), '') IS NOT NULL
                    UNION ALL
                    SELECT rid AS rec_id,
                           UPPER("supplierLegalName-nomLegalFournisseur-eng") AS norm,
                           "supplierLegalName-nomLegalFournisseur-eng" AS raw,
                           1 AS pr
                    FROM cbk
                    WHERE rn = 1
                      AND NULLIF(TRIM("supplierLegalName-nomLegalFournisseur-eng"), '') IS NOT NULL
                ) c
            ) d
            WHERE rn = 1
            """
        )
        con.execute(
            """
            INSERT INTO entity_mentions
            SELECT rid,
                   NULLIF(UPPER("contractingEntityName-nomEntitContractante-eng"), ''), "contractingEntityName-nomEntitContractante-eng", 'org', 'contracting_department'
            FROM cbk
            WHERE rn = 1
              AND NULLIF(TRIM("contractingEntityName-nomEntitContractante-eng"), '') IS NOT NULL
            """
        )
        con.execute("DROP TABLE IF EXISTS cb")
        con.execute("DROP TABLE IF EXISTS cbk")
        con.execute("DROP TABLE IF EXISTS cbh")

    def lookup(self, dsl: dict):
        raise NotImplementedError("contracts is class A (bulk); on-demand lookup not needed")
