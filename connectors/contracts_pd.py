from __future__ import annotations

import re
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

    # legal-suffix tokens stripped when comparing vendor names
    _VENDOR_SUFFIXES = ("INCORPORATED", "CORPORATION", "COMPANY", "LIMITED", "LTD", "INC", "CORP", "CO", "GP", "LLC")

    @staticmethod
    def _norm_vendor(v: str) -> str:
        # vendor names compared case-insensitively and ignoring punctuation and
        # legal suffixes, so "Deloitte Inc." == "DELOITTE INC" and
        # "ASSOCIATES LTD." == "ASSOCIATESLTD"
        s = re.sub(r"[^A-Z0-9]+", " ", v.upper())
        toks = []
        for t in s.split():
            while True:
                for suf in ContractsPDConnector._VENDOR_SUFFIXES:
                    if t.endswith(suf):
                        t = t[: -len(suf)]
                        break
                else:
                    break
            if t:
                toks.append(t)
        return " ".join(toks)

    @staticmethod
    def _fold_amendments(df: pd.DataFrame) -> pd.DataFrame:
        """Collapse per-reporting-period rows of one contract into a single record.

        One contract is reported once per quarter; each row carries the cumulative
        contract_value for that period, so the raw rows over-count. A contract is
        identified by department (owner_org_title) + procurement_id. A group folds to
        its latest row only when it is one contract: it carries a constant
        original_value (within $1) across its rows, or it has no
        original_value but exactly one contract_date on every row. Otherwise the
        shared id hides unrelated contracts and it is left unfolded. A group
        is also left unfolded when it may hold more than one contract: it has
        no original_value and one of its rows has no usable reporting period,
        or the same reporting period carries different reference numbers. Rows
        that carry more than one distinct vendor name (compared normalized for
        case, punctuation and legal suffixes) still fold when they are
        chain-linked: a later row's original_value equals an earlier row's
        contract_value or original_value (within $1) and the contract_date is
        the same — vendors get renamed or assigned, so a name change on its
        own is not proof of a second contract; without such a link, and when
        in doubt, the rows stay separate records. The latest
        row is the one with the highest (fiscal start year, quarter), taken from
        the reporting_period column first, then the reference number, then the
        contract date (ties: reference sequence, reference text, file order).

        Amount rule: the amount is always (a) — the surviving row's
        contract_value. (b) = original_value + the sum of amendment_value is
        stored alongside for comparison, never used as the amount; the sum
        counts each distinct (contract_value, original_value, amendment_value)
        row once, so an identically repeated row does not inflate (b). A
        'department_figures_disagree' flag marks records where (a) and (b) differ
        by more than $1; a 'possible_keying_error' flag marks groups where one
        row's contract_value is more than 100x the median of the group's other
        rows (a keying error leaves one row wildly off the rest). Placeholder
        procurement ids (empty, NULL, N/A, NA, 0, 1, all-#, Acquisition Card) are
        never folded.
        """
        d = df.copy()
        d["cv"] = pd.to_numeric(d["contract_value"], errors="coerce")
        d["ov"] = pd.to_numeric(d["original_value"], errors="coerce")
        d["av"] = pd.to_numeric(d["amendment_value"], errors="coerce")
        d["_pid"] = d["procurement_id"].fillna("").astype(str).str.strip()
        d["_dept"] = d["owner_org_title"].fillna("").astype(str).str.strip()
        d["_ref"] = d["reference_number"].fillna("").astype(str).str.strip()
        d["_cd"] = d["contract_date"].fillna("").astype(str).str.strip()
        d["_it"] = d["instrument_type"].fillna("").astype(str).str.strip().str.upper()
        d["_vn"] = d["vendor_name"].fillna("").astype(str).str.strip().map(ContractsPDConnector._norm_vendor)

        def is_ph(p: str) -> bool:
            if p == "":
                return True
            su = p.upper()
            return su in {"NULL", "N/A", "NA", "0", "1", "ACQUISITION CARD"} or re.fullmatch(r"#+", p) is not None

        def rp_period(rp: str):
            # reporting_period, e.g. "2021-2022-Q1" = the fiscal year that
            # started in 2021, Q1. Tolerates the variants present in the data:
            # an optional leading C, - / or space between the two years, a
            # two-digit second year ("2018-19-Q2"), a space before the quarter
            # ("2017-2018 Q4"). The quarter is required; anything else is
            # unusable and the row falls back to its reference number.
            m = re.match(r"^(?:C-?\s*)?(\d{4})[-/ ]+(\d{2,4})\D*Q([1-4])\b", rp)
            if m:
                return (int(m.group(1)), int(m.group(3)))
            return None

        def ref_period(ref: str):
            # reference number C-YYYY-YYYY-Qn-seq (leading 'C' optional; the
            # CYYYY form occurs too). Returns fiscal start year, quarter, and
            # sequence number — the same (start year, quarter) space as
            # reporting_period, so the two signals order rows consistently.
            m = re.match(r"^(?:C-?)?(\d{4})[-](\d{4})[-]Q([1-4])(?:-(\d+))?$", ref, re.IGNORECASE)
            if m:
                return (int(m.group(1)), int(m.group(3)), int(m.group(4)) if m.group(4) else 0)
            return (0, 0, 0)

        def date_period(cd: str):
            # contract_date is the last resort: its year, before any quarter
            # of that year, so a dated row never beats a period-bearing one.
            m = re.match(r"^(\d{4})-\d{2}-\d{2}$", cd)
            if m:
                return (int(m.group(1)), 0, 0)
            return (0, 0, 0)

        d["_ph"] = d["_pid"].map(is_ph)
        d["_gkey"] = list(zip(d["_dept"], d["_pid"]))
        # latest-row order: fiscal start year, then quarter, parsed from the
        # reporting_period column; a row with no usable reporting_period falls
        # back to its reference number, then to its contract_date; a row with
        # none of the three sorts last. Ties keep a fixed, documented order:
        # the reference sequence number, then the reference text, then the
        # row's original position in the file (stable sort).
        keys = []
        rpkeys = []
        for rp, ref, cd in zip(d["reporting_period"].fillna(""), d["_ref"], d["_cd"]):
            k = rp_period(rp)
            if k:
                keys.append((k[0], k[1], 0))
                rpkeys.append(f"{k[0]}-{k[1]}")
            else:
                rpkeys.append("")
                r = ref_period(ref)
                if r != (0, 0, 0):
                    keys.append(r)
                else:
                    keys.append(date_period(cd))
        d["_py"] = [k[0] for k in keys]
        d["_pq"] = [k[1] for k in keys]
        d["_ps"] = [k[2] for k in keys]
        d["_rpkey"] = rpkeys

        d["fold_amount"] = d["cv"]
        d["fold_rows"] = 1
        d["fold_a"] = float("nan")
        d["fold_b"] = float("nan")
        d["fold_ov"] = float("nan")
        d["fold_amend_sum"] = float("nan")
        d["fold_rule"] = ""
        d["fold_disagree"] = False
        d["fold_keying"] = False

        _helper = ["cv", "ov", "av", "_pid", "_dept", "_ref", "_cd", "_it", "_ph", "_py", "_pq", "_ps", "_gkey", "_vn", "_rpkey"]

        def _clean(frame):
            return frame.drop(columns=[c for c in _helper if c in frame.columns])

        np_ = d[~d["_ph"]].copy()
        np_["_gs"] = np_.groupby("_gkey")["_pid"].transform("size")
        multi = np_[np_["_gs"] >= 2]
        if multi.empty:
            return _clean(d)

        m2 = multi.assign(_cdne=(multi["_cd"] != ""))
        agg = m2.groupby("_gkey").agg(size=("_ref", "size"), ov_min=("ov", "min"), ov_max=("ov", "max"), ov_cnt=("ov", "count")).reset_index()
        # the amendment sum counts each distinct (contract_value, original_value,
        # amendment_value) triple in a group once, so a row that is published
        # more than once (an identical repeat) does not inflate (b). Two rows
        # are a repeat only when all three values are equal.
        trip = m2[["_gkey", "cv", "ov", "av"]].drop_duplicates()
        agg["av_sum"] = agg["_gkey"].map(trip.assign(_av0=trip["av"].fillna(0)).groupby("_gkey")["_av0"].sum())
        agg["ndates_ne"] = agg["_gkey"].map(m2[m2["_cdne"]].groupby("_gkey")["_cd"].nunique())
        agg["has_original"] = agg["ov_cnt"] >= 1
        # no original_value on any row and either a row without a usable
        # reporting period or the same reporting period carrying different
        # reference numbers keeps the group unfolded.
        vn = m2[m2["_vn"] != ""]
        agg["n_vendors"] = agg["_gkey"].map(vn.groupby("_gkey")["_vn"].nunique()).fillna(0)
        spdr = m2[m2["_rpkey"] != ""].groupby(["_gkey", "_rpkey"])["_ref"].nunique()
        same_period_diff_ref = set(spdr[spdr > 1].index.get_level_values(0))
        any_no_period = set(m2[m2["_rpkey"] == ""].groupby("_gkey").size().index)
        noorig_blocked = ~agg["has_original"] & (
            agg["_gkey"].isin(same_period_diff_ref) | agg["_gkey"].isin(any_no_period)
        )
        # more than one distinct vendor name is not proof of two contracts on
        # its own: vendors get renamed or assigned. The rows are chain-linked
        # when a later row's original_value equals an earlier row's
        # contract_value or original_value (within $1) and the contract_date
        # is the same (both rows dated); a multi-vendor group folds when such
        # a link exists and stays split when none does.
        ms = multi.sort_values(["_py", "_pq", "_ps", "_ref"], ascending=True, kind="mergesort")
        links = set()
        for gk, grp in ms.groupby("_gkey", sort=False):
            if grp["_vn"].nunique() <= 1:
                continue
            cd = grp["_cd"].tolist()
            cv = grp["cv"].tolist()
            ov = grp["ov"].tolist()
            for j in range(1, len(grp)):
                if cd[j] == "":
                    continue
                for i in range(j):
                    if cd[i] != cd[j]:
                        continue
                    if pd.notna(ov[j]) and pd.notna(cv[i]) and abs(ov[j] - cv[i]) <= 1.0:
                        links.add(gk)
                        break
                    if pd.notna(ov[j]) and pd.notna(ov[i]) and abs(ov[j] - ov[i]) <= 1.0:
                        links.add(gk)
                        break
                if gk in links:
                    break
        agg["chain_linked"] = agg["_gkey"].isin(links)
        agg["foldable"] = (
            (agg["has_original"] & ((agg["ov_max"] - agg["ov_min"]) <= 1.0))
            | (~agg["has_original"] & (agg["ndates_ne"] == 1) & ~noorig_blocked)
        ) & ((agg["n_vendors"] <= 1) | agg["chain_linked"])

        mc = multi.dropna(subset=["ov"]).groupby(["_gkey", "ov"]).size().reset_index(name="cnt")
        mc = mc.sort_values(["_gkey", "cnt", "ov"], ascending=[True, False, True]).drop_duplicates("_gkey", keep="first")
        mode_ov = dict(zip(mc["_gkey"], mc["ov"]))
        foldable = agg[agg["foldable"]]
        foldable = foldable.assign(ov_mode=foldable["_gkey"].map(mode_ov))
        foldable_gkeys = set(foldable["_gkey"])

        # latest row per foldable group, ordered by reporting_period (then
        # reference, then contract date) — parsed period, not string order
        surv = (
            multi.sort_values(["_py", "_pq", "_ps", "_ref"], ascending=True, kind="mergesort")
            .groupby("_gkey")
            .tail(1)
        )
        surv = surv[surv["_gkey"].isin(foldable_gkeys)]
        fi_map = {
            row["_gkey"]: (row["ov_mode"], row["av_sum"], int(row["size"]), bool(row["has_original"]))
            for _, row in foldable.iterrows()
        }

        # keying-error probe per group: one row's contract_value more than 100x
        # the median of the group's other rows. Compared against the median of
        # the *other* rows so a single wildly-off row is caught even in a 2-row
        # group (the whole-group median would be pulled toward it).
        import numpy as _np

        keying = {}
        for gk, grp in multi[multi["_gkey"].isin(foldable_gkeys)].groupby("_gkey"):
            cv = grp["cv"].dropna().tolist()
            flag = False
            for i, x in enumerate(cv):
                if len(cv) < 2:
                    break
                rest = cv[:i] + cv[i + 1:]
                m = float(_np.median(rest))
                if m > 0 and x > 100 * m:
                    flag = True
                    break
            keying[gk] = flag

        fold_amt, fold_a, fold_b, fold_ov, fold_as, fold_rows, fold_rule, fold_disagree, fold_keying = {}, {}, {}, {}, {}, {}, {}, {}, {}
        for idx, srow in surv.iterrows():
            ov_mode, av_sum, size, has_original = fi_map[srow["_gkey"]]
            a = srow["cv"]
            b = round(float(ov_mode) + float(av_sum), 2) if has_original else float("nan")
            # the amount is always (a) — the latest reported contract_value;
            # (b) is stored alongside for comparison, never used
            amount = a if pd.notna(a) else 0.0
            if not pd.notna(amount):
                amount = 0.0
            fold_amt[idx] = round(float(amount), 2)
            fold_a[idx] = float(a) if pd.notna(a) else float("nan")
            fold_b[idx] = b
            fold_ov[idx] = float(ov_mode) if has_original else float("nan")
            fold_as[idx] = round(float(av_sum), 2)
            fold_rows[idx] = size
            fold_rule[idx] = "latest_contract_value"
            fold_disagree[idx] = bool(pd.notna(a) and pd.notna(b) and abs(a - b) > 1.0)
            fold_keying[idx] = bool(keying.get(srow["_gkey"], False))

        d.loc[list(fold_amt), "fold_amount"] = pd.Series(fold_amt, dtype=float)
        d.loc[list(fold_a), "fold_a"] = pd.Series(fold_a, dtype=float)
        d.loc[list(fold_b), "fold_b"] = pd.Series(fold_b, dtype=float)
        d.loc[list(fold_ov), "fold_ov"] = pd.Series(fold_ov, dtype=float)
        d.loc[list(fold_as), "fold_amend_sum"] = pd.Series(fold_as, dtype=float)
        d.loc[list(fold_rows), "fold_rows"] = pd.Series(fold_rows, dtype=int)
        d.loc[list(fold_rule), "fold_rule"] = pd.Series(fold_rule)
        d.loc[list(fold_disagree), "fold_disagree"] = pd.Series(fold_disagree, dtype=bool)
        d.loc[list(fold_keying), "fold_keying"] = pd.Series(fold_keying, dtype=bool)

        drop = multi[multi["_gkey"].isin(foldable_gkeys)].index.difference(surv.index)
        return _clean(d.drop(index=list(drop)))

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        df = pd.read_csv(
            self._csv(),
            encoding="utf-8-sig",
            dtype=str,
            keep_default_na=False,
            na_values=["null", ""],
        )
        df = self._fold_amendments(df)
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
                COALESCE(NULLIF(TRIM("comments_en"), ''), NULLIF(TRIM("description_en"), ''), NULLIF(TRIM("economic_object_code"), ''), 'no description')
                    || ' — ' || COALESCE(NULLIF(TRIM("vendor_name"), ''), '(vendor n/a)'),
                "fold_amount"::NUMERIC,
                'CAD',
                FALSE,
                to_json({
                    'procurement_id': NULLIF(TRIM("procurement_id"), ''),
                    'description': NULLIF(TRIM("description_en"), ''),
                    'comments': NULLIF(TRIM("comments_en"), ''),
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
                    'trade_agreement': NULLIF(TRIM("trade_agreement"), ''),
                    'amendment_chain_rows': "fold_rows",
                    'folded_original_value': CASE WHEN "fold_rows" > 1 THEN "fold_ov" END,
                    'amendments_sum': CASE WHEN "fold_rows" > 1 THEN "fold_amend_sum" END,
                    'latest_contract_value': CASE WHEN "fold_rows" > 1 THEN "fold_a" END,
                    'orig_plus_amendments': CASE WHEN "fold_rows" > 1 THEN "fold_b" END,
                    'amount_rule': CASE WHEN "fold_rows" > 1 THEN "fold_rule" END,
                    'department_figures_disagree': CASE WHEN "fold_rows" > 1 THEN "fold_disagree" ELSE FALSE END,
                    'possible_keying_error': "fold_keying"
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
