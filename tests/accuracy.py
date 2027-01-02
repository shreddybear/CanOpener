"""Independent accuracy recount (R2-16 double test, part 1).

This script re-derives each source's real-item count and total straight from
the official raw files, using only pandas + duckdb — it does NOT import any
of the ingest code (connectors/). Where the source publishes a version log
(the same real item re-disclosed per amendment / per request), it applies the
same folding rule the app uses (keep the latest version, count it once) and
the result must match the database exactly.

Run:  .venv/bin/python tests/accuracy.py [db_path] [sources_dir]
Exit code 0 when every check matches, 1 otherwise.
"""
from __future__ import annotations

import pathlib
import re
import sys

import duckdb
import pandas as pd

DEFAULT_DB = "data/canopener.duckdb"
DEFAULT_SRC = "data/sources"


def _read_csv(f: pathlib.Path) -> pd.DataFrame:
    raw = pathlib.Path(f).read_bytes()
    import io

    last = None
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            df = pd.read_csv(io.BytesIO(raw), encoding=enc, dtype=str,
                             keep_default_na=False, na_values=["null", ""], low_memory=False)
            df.columns = [str(c).strip() for c in df.columns]
            return df
        except UnicodeDecodeError as e:
            last = e
    raise last


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.fillna("").astype(str).str.replace(",", "", regex=False), errors="coerce")


# --- folded sources: re-derive the fold from the raw files -----------------

def contracts_expected(src: pathlib.Path) -> tuple[int, float]:
    ref = "referenceNumber-numeroReference"
    amend = "amendmentNumber-numeroModification"
    amdate = "amendmentDate-dateModification"
    pubdate = "publicationDate-datePublication"
    total = "totalContractValue-valeurTotaleContrat"
    df = pd.concat([_read_csv(f) for f in sorted(src.glob("*contractHistory*.csv"))], ignore_index=True)
    for c in (ref, amend, amdate, pubdate, total):
        df[c] = df[c].fillna("").astype(str).str.strip()
    df = df[df[ref] != ""]
    df["_am"] = pd.to_numeric(df[amend], errors="coerce")
    # latest version per contract: highest amendment number, then date
    df = df.sort_values([ref, "_am", amdate, pubdate], na_position="first")
    latest = df.groupby(ref, as_index=False).tail(1)
    return int(latest.shape[0]), float(_num(latest[total]).fillna(0).sum())


def grants_expected(src: pathlib.Path) -> tuple[int, float]:
    df = _read_csv(next(iter(sorted(src.glob("grants*.csv")))))
    ph = ("", "None", "N/A", "null")

    def clean(c):
        s = df[c].fillna("").astype(str).str.strip()
        return s.mask(s.isin(ph), "")

    ref = clean("ref_number")
    ag = clean("agreement_number")
    biz = clean("recipient_business_number")
    name = clean("recipient_legal_name")
    rkey = pd.Series("name:" + name, index=df.index)
    rkey[biz != ""] = "bin:" + biz[biz != ""]
    am = pd.to_numeric(clean("amendment_number"), errors="coerce")
    amdate = clean("amendment_date")
    enddate = clean("agreement_end_date")
    val = clean("agreement_value")
    key = ref + "|" + ag + "|" + rkey
    df2 = pd.DataFrame({"key": key, "am": am, "amdate": amdate, "enddate": enddate,
                        "val": val, "ref": ref})
    df2 = df2[df2["ref"] != ""]
    df2 = df2.sort_values(["key", "am", "amdate", "enddate"], na_position="first")
    latest = df2.groupby("key", as_index=False).tail(1)
    return int(latest["key"].nunique()), float(_num(latest["val"]).fillna(0).sum())


def ati_expected(src: pathlib.Path) -> tuple[int, float]:
    f = src / "ati-all.csv"
    if not f.exists():
        f = src / "ati.csv"
    df = _read_csv(f)
    for c in ("request_number", "year", "month", "owner_org"):
        if c in df.columns:
            df[c] = df[c].fillna("").astype(str).str.strip()
    df = df[df["request_number"] != ""]
    df = df.drop_duplicates(subset=["request_number", "year", "month", "owner_org"], keep="first")
    return int(df.shape[0]), 0.0


# --- clean sources: one row per real item, count (+ total where it has one) -

def count_where(df: pd.DataFrame, col: str) -> int:
    return int(df[col].fillna("").astype(str).str.strip().ne("").sum())


_VENDOR_SUFFIXES = ("INCORPORATED", "CORPORATION", "COMPANY", "LIMITED", "LTD", "INC", "CORP", "CO", "GP", "LLC")


def _norm_vendor(v: str) -> str:
    s = re.sub(r"[^A-Z0-9]+", " ", v.upper())
    toks = []
    for t in s.split():
        while True:
            for suf in _VENDOR_SUFFIXES:
                if t.endswith(suf):
                    t = t[: -len(suf)]
                    break
            else:
                break
        if t:
            toks.append(t)
    return " ".join(toks)


def contracts_pd_expected(src: pathlib.Path) -> tuple[int, float]:
    # B1 fold: one contract (department + procurement_id) is reported once per
    # quarter. Re-derive the same fold the connector applies, independently.
    # The latest row is ordered by fiscal start year then quarter parsed from
    # the reporting_period column; no usable period falls back to the
    # reference number, then the contract date. A group folds to that row only
    # when it is one contract: constant original_value (within $1), or no
    # original_value but exactly one contract_date across all rows and no
    # period-based doubt (a row without a usable reporting period, or the same
    # period carrying different reference numbers). Rows that carry more than
    # one distinct vendor name (normalized for case, punctuation and legal
    # suffixes) still fold when chain-linked: a later row's original_value
    # equals an earlier row's contract_value or original_value (within $1) and
    # the contract_date is the same (both rows dated); without such a link the
    # rows stay separate. Amount: always (a) = the surviving row's
    # contract_value. Placeholder procurement ids are never folded; rows
    # without a reference number are never recorded.
    df = _read_csv(src / "contracts.csv")
    w = pd.DataFrame(
        {
            "cv": _num(df["contract_value"]),
            "ov": _num(df["original_value"]),
            "av": _num(df["amendment_value"]),
            "pid": df["procurement_id"].fillna("").str.strip(),
            "dept": df["owner_org_title"].fillna("").str.strip(),
            "ref": df["reference_number"].fillna("").str.strip(),
            "it": df["instrument_type"].fillna("").str.strip().str.upper(),
            "cd": df["contract_date"].fillna("").str.strip(),
            "rp": df["reporting_period"].fillna("").str.strip(),
            "vn": df["vendor_name"].fillna("").str.strip().map(_norm_vendor),
        }
    )

    def is_ph(p: str) -> bool:
        if p == "":
            return True
        su = p.upper()
        return su in {"NULL", "N/A", "NA", "0", "1", "ACQUISITION CARD"} or re.fullmatch(r"#+", p) is not None

    def rp_period(rp: str):
        m = re.match(r"^(?:C-?\s*)?(\d{4})[-/ ]+(\d{2,4})\D*Q([1-4])\b", rp)
        return (int(m.group(1)), int(m.group(3))) if m else None

    def ref_period(r: str):
        m = re.match(r"^(?:C-?)?(\d{4})[-](\d{4})[-]Q([1-4])(?:-(\d+))?$", r, re.IGNORECASE)
        return (int(m.group(1)), int(m.group(3)), int(m.group(4)) if m.group(4) else 0) if m else (0, 0, 0)

    def date_period(c: str):
        m = re.match(r"^(\d{4})-\d{2}-\d{2}$", c)
        return (int(m.group(1)), 0, 0) if m else (0, 0, 0)

    w["ph"] = w["pid"].map(is_ph)
    w["gk"] = list(zip(w["dept"], w["pid"]))
    keys = []
    rpkeys = []
    for rp, ref, cd in zip(w["rp"], w["ref"], w["cd"]):
        k = rp_period(rp)
        if k:
            keys.append((k[0], k[1], 0))
            rpkeys.append(f"{k[0]}-{k[1]}")
        else:
            rpkeys.append("")
            r = ref_period(ref)
            keys.append(r if r != (0, 0, 0) else date_period(cd))
    w["py"] = [t[0] for t in keys]
    w["pq"] = [t[1] for t in keys]
    w["ps"] = [t[2] for t in keys]
    w["rpkey"] = rpkeys
    w["amt"] = w["cv"].fillna(0.0)

    np_ = w[~w["ph"]].copy()
    np_["gs"] = np_.groupby("gk")["pid"].transform("size")
    multi = np_[np_["gs"] >= 2]
    if not multi.empty:
        m2 = multi.assign(_cdne=(multi["cd"] != ""))
        agg = m2.groupby("gk").agg(omin=("ov", "min"), omax=("ov", "max"), ocnt=("ov", "count")).reset_index()
        agg["ndates_ne"] = agg["gk"].map(m2[m2["_cdne"]].groupby("gk")["cd"].nunique())
        agg["has_original"] = agg["ocnt"] >= 1
        vn = m2[m2["vn"] != ""]
        agg["nvendors"] = agg["gk"].map(vn.groupby("gk")["vn"].nunique()).fillna(0)
        spdr = m2[m2["rpkey"] != ""].groupby(["gk", "rpkey"])["ref"].nunique()
        same_period_diff_ref = set(spdr[spdr > 1].index.get_level_values(0))
        any_no_period = set(m2[m2["rpkey"] == ""].groupby("gk").size().index)
        noorig_blocked = ~agg["has_original"] & (
            agg["gk"].isin(same_period_diff_ref) | agg["gk"].isin(any_no_period)
        )
        links = set()
        ms = multi.sort_values(["py", "pq", "ps", "ref"], kind="mergesort")
        for gk, grp in ms.groupby("gk", sort=False):
            if grp["vn"].nunique() <= 1:
                continue
            cd = grp["cd"].tolist()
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
        agg["fold"] = (
            (agg["has_original"] & ((agg["omax"] - agg["omin"]) <= 1.0))
            | (~agg["has_original"] & (agg["ndates_ne"] == 1) & ~noorig_blocked)
        ) & ((agg["nvendors"] <= 1) | agg["gk"].isin(links))
        fold = agg[agg["fold"]]
        surv = (
            multi.sort_values(["py", "pq", "ps", "ref"], kind="mergesort")
            .groupby("gk")
            .tail(1)
        )
        surv = surv[surv["gk"].isin(set(fold["gk"]))]
        surv_amt = {}
        for idx, s in surv.iterrows():
            a = s["cv"]
            # the amount is always (a) — the surviving row's contract_value
            amount = a if pd.notna(a) else 0.0
            if not pd.notna(amount):
                amount = 0.0
            surv_amt[idx] = round(float(amount), 2)
        w.loc[list(surv_amt), "amt"] = pd.Series(surv_amt)
        drop = set(multi[multi["gk"].isin(set(fold["gk"]))].index) - set(surv.index)
        w = w.drop(index=list(drop))
    # rows without a reference number are never recorded
    w = w[w["ref"] != ""]
    return len(w), float(w["amt"].fillna(0.0).sum())


def travel_expected(src: pathlib.Path) -> tuple[int, float]:
    df = _read_csv(src / "travelq.csv")
    return count_where(df, "ref_number"), float(_num(df["total"]).fillna(0).sum())


def elections_expected(src: pathlib.Path) -> tuple[int, float]:
    f = src / "PoliticalFinance" / "od_cntrbtn_audt_e.csv"
    # B0.3: byte-identical rows are KEPT, not dropped — Elections Canada's
    # per-candidate official totals match the file WITH the repeats in
    # (9 of the 12 affected candidates match exactly only when kept, 0 only
    # when dropped), so they are real separate gifts. No drop_duplicates().
    df = _read_csv(f)
    # R2-16 fold: a contribution directed to a leadership contest is
    # reported once per contestant (and on more than one return); count
    # each physical contribution once — the first leadership row per
    # (contributor name, postal, recipient, date, amount) in file order
    # (this also absorbs byte-identical leadership repeats)
    contest = df["Leadership contestant"].fillna("").str.strip()
    recipient = df["Recipient"].fillna("").str.strip()
    lc = (contest != "") & (recipient != "")
    if lc.any():
        fk = (
            df["Contributor name"].fillna("").str.strip()
            + "|" + df["Contributor Postal code"].fillna("").str.strip().str.upper()
            + "|" + recipient
            + "|" + df["Contribution Received date"].fillna("").str.strip()
            + "|" + df["Monetary amount"].fillna("").str.strip()
        )
        dup = pd.Series(False, index=df.index)
        dup[lc] = fk[lc].duplicated()
        df = df[~dup]
    return count_where(df, "Recipient"), float(_num(df["Monetary amount"]).fillna(0).sum())


def lobbying_reg_expected(src: pathlib.Path) -> tuple[int, float]:
    df = _read_csv(src / "Registration_PrimaryExport.csv")
    reg = [c for c in df.columns if c.startswith("REG_ID")][0]
    return count_where(df, reg), 0.0


def main() -> int:
    db = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DB
    src = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else DEFAULT_SRC)
    con = duckdb.connect(db, read_only=True)

    folded = {
        "contracts": contracts_expected(src / "contracts"),
        "grants": grants_expected(src / "grants"),
        "ati": ati_expected(src / "ati"),
        "elections": elections_expected(src / "elections"),
        "contracts_pd": contracts_pd_expected(src / "contracts_pd"),
    }
    clean = {
        "travel": travel_expected(src / "travel"),
        "lobbying_reg": lobbying_reg_expected(src / "lobbying_reg"),
    }

    print(f"{'source':16} {'kind':8} {'expected':>12} {'db':>12} {'exp_total':>20} {'db_total':>20}  match")
    ok = True
    for name, (exp_n, exp_t) in {**folded, **clean}.items():
        row = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM records WHERE source_id = ?", [name]
        ).fetchone()
        db_n, db_t = int(row[0]), float(row[1] or 0)
        n_match = exp_n == db_n
        t_match = abs(exp_t - db_t) < 0.01 if exp_t != 0 or db_t != 0 else True
        good = n_match and t_match
        ok = ok and good
        kind = "folded" if name in folded else "clean"
        print(f"{name:16} {kind:8} {exp_n:>12,} {db_n:>12,} {exp_t:>20,.2f} {db_t:>20,.2f}  {'PASS' if good else 'FAIL'}")
    con.close()
    print("\n" + ("ALL CHECKS PASS" if ok else "MISMATCH FOUND"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
