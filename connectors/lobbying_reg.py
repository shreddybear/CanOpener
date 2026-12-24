from __future__ import annotations

import pathlib
import re
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec


class LobbyingRegConnector(ConnectorBase):
    """Historical lobbying registrations (registry of lobbyists/clients/subjects)."""

    SPEC = SourceSpec(
        source_id="lobbying_reg",
        display_name="Lobbying Registrations — historical registry (lobbyists, clients, subjects)",
        source_class="A",
        live_url="https://lobbycanada.gc.ca/",
        mirror_url="",
        license="Lobbying Register of Canada (Canada)",
        tos_notes="Full registration exports published by the Office of the Commissioner of Lobbyist (CSV). Live host is bot-walled from many machines; fetched via archived copy where needed.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_archived", only_new: bool = False):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method
        self.only_new = only_new

    @staticmethod
    def _read(f: pathlib.Path) -> pd.DataFrame:
        last = None
        import io

        raw = f.read_bytes()
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                df = pd.read_csv(io.BytesIO(raw), encoding=enc, dtype=str, keep_default_na=False, na_values=["null", ""])
                df.columns = [str(c).strip() for c in df.columns]
                return df
            except UnicodeDecodeError as e:
                last = e
        raise last

    @staticmethod
    def _clean(s: pd.Series) -> pd.Series:
        return s.fillna("").map(lambda v: re.sub(r"\s+", " ", str(v)).strip())

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        d = self.dir
        p = self._read(d / "Registration_PrimaryExport.csv")
        bnf = self._read(d / "Registration_BeneficiariesExport.csv")
        inh = self._read(d / "Registration_InHouseLobbyistsExport.csv")
        cons = self._read(d / "Registration_ConsultantLobbyistsExport.csv")

        def c(df: pd.DataFrame, prefix: str) -> str:
            for col in df.columns:
                if str(col).startswith(prefix):
                    return str(col)
            return ""

        reg = c(p, "REG_ID")
        typ = c(p, "REG_TYPE")
        firm = self._clean(p[c(p, "EN_FIRM_NM")]) if c(p, "EN_FIRM_NM") else ""
        r_last = self._clean(p[c(p, "RGSTRNT_LAST")]) if c(p, "RGSTRNT_LAST") else ""
        r_first = self._clean(p[c(p, "RGSTRNT_1ST")]) if c(p, "RGSTRNT_1ST") else ""
        client = self._clean(p[c(p, "EN_CLIENT_ORG")]) if c(p, "EN_CLIENT_ORG") else ""
        prof = p[c(p, "CLIENT_ORG_CORP_PROFIL")] if c(p, "CLIENT_ORG_CORP_PROFIL") else ""
        rep_l = self._clean(p[c(p, "REP_LAST")]) if c(p, "REP_LAST") else ""
        rep_f = self._clean(p[c(p, "REP_1ST")]) if c(p, "REP_1ST") else ""
        posted = self._clean(p[c(p, "POSTED_DATE")]) if c(p, "POSTED_DATE") else ""
        eff = self._clean(p[c(p, "EFFECTIVE_DATE")]) if c(p, "EFFECTIVE_DATE") else ""
        end = self._clean(p[c(p, "END_DATE")]) if c(p, "END_DATE") else ""
        gfund = p[c(p, "GOVT_FUND")] if c(p, "GOVT_FUND") else ""

        df = pd.DataFrame(index=p.index)
        df["_reg"] = p[reg]
        df["_title"] = "Lobbying registration: " + (firm.replace("", "x") if isinstance(firm, pd.Series) else "")
        # firm may be empty Series when column missing
        df["_title"] = "Lobbying registration: " + firm.fillna("").where(firm != "", client.fillna("")).fillna("")
        df["_client"] = client
        df["_rname"] = (r_first + " " + r_last).str.strip()
        df["_rep"] = (rep_f + " " + rep_l).str.strip()
        df["_date"] = posted.where(posted != "", eff)
        df["_typ"] = p[typ] if isinstance(typ, str) and typ else ""
        df["_end"] = end
        df["_gf"] = gfund if isinstance(gfund, str) and gfund else ""
        df["_key"] = "lobbying_reg|" + df["_reg"].fillna("") + "|" + df["_date"].fillna("") + "|" + df["_client"].fillna("")
        df["_key"] = df["_key"].replace("", "x")

        name = "lb_reg"
        con.register(name, df)
        newf = "_key <> 'x'"
        ent_nf = ""
        ent_nf_t = ""
        ent_nf_r = ""
        if self.only_new:
            con.execute(
                f'''CREATE TEMP TABLE _lbreg_new AS
                    SELECT _key FROM "{name}"
                    WHERE 'rec-' || substr(sha256(_key), 1, 24)
                          NOT IN (SELECT record_id FROM records WHERE source_id='lobbying_reg')'''
            )
            newf = "_key <> 'x' AND _key IN (SELECT _key FROM _lbreg_new)"
            ent_nf = " AND _key IN (SELECT _key FROM _lbreg_new)"
            ent_nf_t = " AND t._key IN (SELECT _key FROM _lbreg_new)"
            ent_nf_r = " AND r._key IN (SELECT _key FROM _lbreg_new)"
        con.execute(
            f"""
            INSERT INTO records
            SELECT 'rec-' || substr(sha256(_key), 1, 24), 'lobbying_reg',
                   'reg-' || substr(sha256(_key), 1, 12),
                   'https://lobbycanada.gc.ca/en/lobbying-registry/', ?, ?,
                   TRY_CAST(_date AS DATE), now(), ?,
                   sha256(_key), _title, NULL, 'CAD', FALSE,
                   to_json({{'type': _typ, 'client': NULLIF(_client, ''), 'end_date': _end,
                            'gov_funded': NULLIF(_gf, '')}})
            FROM "{name}" WHERE {newf}
            """,
            [self.mirror_url or None, self.snapshot_at, self.fetch_method],
        )

        def ent(col: str, etype: str, role: str):
            con.execute(
                f"""
                INSERT INTO entity_mentions
                SELECT 'rec-' || substr(sha256(_key), 1, 24),
                       NULLIF(UPPER({col}), ''), {col}, '{etype}', '{role}'
                FROM "{name}" WHERE NULLIF({col}, '') IS NOT NULL{ent_nf}
                """,
            )

        ent("_rname", "person", "registrant")
        ent("_client", "org", "client")
        ent("_rep", "person", "representative")

        # beneficiaries via REG_ID
        b = pd.DataFrame()
        b["_reg"] = bnf[reg if reg in bnf.columns else c(bnf, "REG_ID")]
        b["_bnf"] = self._clean(bnf[c(bnf, "EN_BNF")])
        b = b[b["_bnf"] != ""].drop_duplicates(subset=["_reg", "_bnf"])
        if not b.empty:
            bname = "lb_bnf"
            con.register(bname, b)
            con.execute(
                f"""
                INSERT INTO entity_mentions
                SELECT 'rec-' || substr(sha256(t._key), 1, 24),
                       NULLIF(UPPER(b._bnf), ''), b._bnf, 'org', 'beneficiary'
                FROM "{name}" t
                JOIN "{bname}" b ON b._reg = t._reg
                WHERE NULLIF(b._bnf, '') IS NOT NULL{ent_nf_t}
                """,
            )
            con.unregister(bname)

        # in-house + consultant lobbyists via client profile id
        for lname, table, role in (("inhouse", inh, "in_house_lobbyist"), ("consultant", cons, "consultant_lobbyist")):
            pcol = c(table, "CLIENT_ORG_CORP_PROFIL")
            lcol = c(table, "LBBYST_LAST")
            fcol = c(table, "LBBYST_1ST") if c(table, "LBBYST_1ST") else c(table, "LBBYST_FIRST")
            if not (pcol and lcol):
                continue
            t = pd.DataFrame()
            t["_prof"] = table[pcol]
            t["_lob"] = (self._clean(table[fcol]) + " " + self._clean(table[lcol])).str.strip()
            t = t[t["_lob"] != ""].drop_duplicates()
            if t.empty:
                continue
            tname = f"lb_{lname}"
            con.register(tname, t)
            con.execute(
                f"""
                INSERT INTO entity_mentions
                SELECT 'rec-' || substr(sha256(r._key), 1, 24),
                       NULLIF(UPPER(t._lob), ''), t._lob, 'person', '{role}'
                FROM "{name}" r
                JOIN "{tname}" t ON t._prof = r._client
                WHERE NULLIF(t._lob, '') IS NOT NULL{ent_nf_r}
                """,
            )
            con.unregister(tname)
        con.unregister(name)
        if self.only_new:
            con.execute("DROP TABLE IF EXISTS _lbreg_new")
