from __future__ import annotations

import pathlib
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec

FILES = {
    "primary": "Communication_PrimaryExport.csv",
    "dpoh": "Communication_DpohExport.csv",
    "subjects": "Communication_SubjectMattersExport.csv",
    "details": "Communication_SubjectMatterDetailsExport.csv",
}


class LobbyingMcrConnector(ConnectorBase):
    SPEC = SourceSpec(
        source_id="lobbying_mcr",
        display_name="Lobbying Canada — Monthly Communication Reports (2008-)",
        source_class="A",
        live_url="https://lobbycanada.gc.ca/media/mqbbmaqk/communications_ocl_cal.zip",
        mirror_url="http://web.archive.org/web/20261218171746id_/https://lobbycanada.gc.ca/media/mqbbmaqk/communications_ocl_cal.zip",
        license="Public records, Lobbying Act (Canada)",
        tos_notes=(
            "Official bulk download from the Office of the Commissioner of Lobbying, "
            "published on the Open Government Portal. The live host is bot-protected "
            "(Cloudflare challenge) from datacenter machines; an archived copy of the "
            "same public file is a valid retrieval path. fetch_method records which path was used."
        ),
    )

    def __init__(
        self,
        dir: str,
        mirror_url: str = "",
        snapshot_at: str | None = None,
        fetch_method: str = "bulk_archived",
        only_new: bool = False,
    ):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method
        self.only_new = only_new

    def _read(self, name: str) -> pd.DataFrame:
        df = pd.read_csv(
            self.dir / FILES[name],
            encoding="cp1252",
            dtype=str,
            keep_default_na=False,
            na_values=["null"],
        )
        return df

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        frames = {name: self._read(name) for name in FILES}
        for name, df in frames.items():
            con.register(name, df)

        recid = "'rec-' || substr(sha256('lobbying_mcr|' || {cid} || '|'), 1, 24)"
        nf = ""
        ent_nf = ""
        if self.only_new:
            con.execute(
                f'''CREATE TEMP TABLE _mcr_new AS
                    SELECT "COMLOG_ID" FROM "primary"
                    WHERE ('rec-' || substr(sha256('lobbying_mcr|' || "COMLOG_ID" || '|'), 1, 24))
                          NOT IN (SELECT record_id FROM records WHERE source_id='lobbying_mcr')'''
            )
            nf = '\n            WHERE "COMLOG_ID" IN (SELECT "COMLOG_ID" FROM _mcr_new)'
            ent_nf = '\n            AND x."COMLOG_ID" IN (SELECT "COMLOG_ID" FROM _mcr_new)'

        con.execute(
            f"""
            INSERT INTO records
            WITH subj AS (
                SELECT "COMLOG_ID",
                       list(COALESCE(NULLIF(TRIM("SUBJECT_CODE_OBJET"), ''), NULLIF(TRIM("CUSTOM_SUBJ_OBJET_PERSO"), ''))) AS codes
                FROM subjects
                WHERE COALESCE(NULLIF(TRIM("SUBJECT_CODE_OBJET"), ''), NULLIF(TRIM("CUSTOM_SUBJ_OBJET_PERSO"), '')) <> ''
                GROUP BY "COMLOG_ID"
            ),
            dets AS (
                SELECT "COMLOG_ID", list(TRIM(DESCRIPTION)) AS dlist
                FROM details
                WHERE TRIM(DESCRIPTION) <> ''
                GROUP BY "COMLOG_ID"
            )
            SELECT
                {recid.format(cid='"COMLOG_ID"')} AS record_id,
                'lobbying_mcr' AS source_id,
                "COMLOG_ID" AS source_ref,
                'https://open.canada.ca/data/en/dataset/a34eb330-7136-4f5e-9f5f-3ba41df58b06' AS source_url,
                ? AS mirror_url,
                ? AS snapshot_at,
                NULLIF(TRIM("COMM_DATE"), '')::DATE AS record_date,
                now() AS capture_date,
                ? AS fetch_method,
                sha256("COMLOG_ID" || '|' || COALESCE(client_raw,'') || '|' || COALESCE(reg_raw,'') || '|' || COALESCE("COMM_DATE",'')) AS content_hash,
                'Lobbying communication ' || "COMLOG_ID" || ': ' || COALESCE(client_raw, '(unknown client)') AS title,
                NULL::NUMERIC AS amount,
                NULL::VARCHAR AS currency,
                FALSE AS keep_flag,
                to_json({{
                    'registrant_number': NULLIF(TRIM("REGISTRANT_NUM_DECLARANT"), ''),
                    'submission_date': NULLIF(TRIM("SUBMISSION_DATE_SOUMISSION"), ''),
                    'posted_date': NULLIF(TRIM("POSTED_DATE_PUBLICATION"), ''),
                    'subject_codes': COALESCE(s.codes, []),
                    'subject_details': COALESCE(d.dlist, [])[1:5]
                }}) AS extra
            FROM (
                SELECT p.*,
                       COALESCE(NULLIF(TRIM("EN_CLIENT_ORG_CORP_NM_AN"), ''), NULLIF(TRIM("FR_CLIENT_ORG_CORP_NM"), '')) AS client_raw,
                       TRIM(COALESCE("RGSTRNT_LAST_NM_DCLRNT", '') || ' ' || COALESCE("RGSTRNT_1ST_NM_PRENOM_DCLRNT", '')) AS reg_raw
                FROM "primary" p
            ) p
            LEFT JOIN subj s USING ("COMLOG_ID")
            LEFT JOIN dets d USING ("COMLOG_ID"){nf}
            """,
            [self.mirror_url or None, self.snapshot_at, self.fetch_method],
        )

        con.execute(
            f"""
            INSERT INTO entity_mentions
            SELECT {recid.format(cid='x."COMLOG_ID"')},
                   NULLIF(UPPER(x.client_raw), ''), x.client_raw, 'org', 'client_organization'
            FROM (SELECT "COMLOG_ID",
                         COALESCE(NULLIF(TRIM("EN_CLIENT_ORG_CORP_NM_AN"), ''), NULLIF(TRIM("FR_CLIENT_ORG_CORP_NM"), '')) AS client_raw
                  FROM "primary") x
            WHERE x.client_raw IS NOT NULL{ent_nf}
            """
        )

        con.execute(
            f"""
            INSERT INTO entity_mentions
            SELECT {recid.format(cid='x."COMLOG_ID"')},
                   NULLIF(UPPER(x.reg_raw), ''), x.reg_raw, 'person', 'registrant'
            FROM (SELECT "COMLOG_ID",
                         TRIM(COALESCE("RGSTRNT_LAST_NM_DCLRNT", '') || ' ' || COALESCE("RGSTRNT_1ST_NM_PRENOM_DCLRNT", '')) AS reg_raw
                  FROM "primary") x
            WHERE x.reg_raw <> ''{ent_nf}
            """
        )

        con.execute(
            f"""
            INSERT INTO entity_mentions
            SELECT {recid.format(cid='x."COMLOG_ID"')},
                   NULLIF(UPPER(x.dpoH_raw), ''), x.dpoH_raw, 'person', 'public_office_holder'
            FROM (SELECT "COMLOG_ID",
                         TRIM(COALESCE("DPOH_LAST_NM_TCPD", '') || ' ' || COALESCE("DPOH_FIRST_NM_PRENOM_TCPD", '')) AS dpoH_raw
                  FROM dpoh) x
            WHERE x.dpoH_raw <> ''{ent_nf}
            """
        )

        con.execute(
            f"""
            INSERT INTO entity_mentions
            SELECT {recid.format(cid='x."COMLOG_ID"')},
                   NULLIF(UPPER(x.inst), ''), x.inst, 'org', 'institution'
            FROM (SELECT "COMLOG_ID", NULLIF(TRIM(INSTITUTION), '') AS inst
                  FROM dpoh) x
            WHERE x.inst IS NOT NULL{ent_nf}
            """
        )

        for name in FILES:
            con.unregister(name)
        if self.only_new:
            con.execute("DROP TABLE IF EXISTS _mcr_new")

    def lookup(self, dsl: dict):
        raise NotImplementedError("lobbying_mcr is class A (bulk); on-demand lookup not needed")
