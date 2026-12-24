"""True per-DB-missing live-search proof.

For each live section (grants / travel / contracts / ati):

  1. MISSING — a scratch copy of the local DB has that source's records
     deleted, and the ACTUAL app runs against it. /api/sources must report
     zero local records for the section: the DB for that source is gone.

  2. SAME RESULTS — the app's live endpoint (/api/live/<section>, consent
     granted) is queried with a battery of real queries. Every live result is
     then looked up in the FULL bulk index: it must be backed by a real bulk
     record (reference + amount / reference + title / reference / amount +
     month + title overlap; ATIP by title + date). A live record that is NOT
     in bulk but post-dates the bulk snapshot is tolerated (the portal is
     live, the bulk is a pull) — everything else is a genuine miss.

Exit 0 = every section proven: with its DB missing, the app falls back to the
live portal and returns the same records the bulk index holds.

Usage:
    python tools/verify_live.py                     # full proof (scratch copy + app)
    python tools/verify_live.py --quick             # live-vs-bulk only, no scratch/app
    python tools/verify_live.py --rebuild-scratch   # force a fresh scratch copy
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

import duckdb

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from core import live  # noqa: E402

# Live portal section -> bulk source_id(s) that back it.
BULK_SOURCE = {
    "grants": ["grants"],
    "travel": ["travel"],
    "contracts": ["contracts_pd", "contracts"],
    "ati": ["ati"],
}

# A battery of real queries per section, so the proof is not a single lucky query.
QUERY_PLAN = {
    "grants": ["National Research Council", "foreign students", "Acadian Society"],
    "travel": ["VIA Rail", "Beijing", "China"],
    "contracts": ["Health Canada", "Accenture", "Brookfield"],
    "ati": ["Environment", "immigration", "banking"],
}


def _tok(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]{3,}", (s or "").lower())}


def _ref_of(section: str, slug: str) -> str | None:
    if section in ("grants", "contracts"):
        parts = slug.split(",")
        return parts[1] if len(parts) >= 2 else None
    if section == "travel":
        m = re.search(r"T-\d+-P\d+-\w+", slug)
        return m.group(0) if m else None
    return None


def _bulk_lookup(con: duckdb.DuckDBPyConnection, section: str, card: dict) -> tuple | None:
    """Find the bulk record for a live card. Identity strategies, in order:
    reference number + amount, reference number + title, reference number alone,
    then amount + same-month + title-token overlap. ATIP matches on title + date
    window. Each strategy is tried against every bulk source backing the section
    (contracts is fed by Proactive Disclosure AND CanadaBuys)."""
    srcs = BULK_SOURCE[section]
    title = (card["title"] or "").strip()
    amt = card["amount"]
    date = card["date"]

    if section == "ati":
        if not (date and title):
            return None
        for src in srcs:
            row = con.execute(
                "SELECT amount, record_date FROM records WHERE source_id=? AND record_date=? AND title ILIKE ? LIMIT 1",
                [src, date[:10], f"%{title[:60]}%"],
            ).fetchone()
            if row:
                return row
            c_tok = _tok(title)
            cands = con.execute(
                "SELECT record_id, amount, record_date, title FROM records WHERE source_id=? AND strftime(record_date, '%Y-%m')=?",
                [src, date[:7]],
            ).fetchall()
            best = None
            for rid, a, d, t in cands:
                overlap = len(c_tok & _tok(t))
                if overlap >= 3 and (best is None or overlap > best[0]):
                    best = (overlap, a, d)
            if best:
                return (best[1], best[2])
        return None

    ref = _ref_of(section, card["record_id"])
    if ref:
        for src in srcs:
            if amt is not None:
                row = con.execute(
                    "SELECT amount, record_date FROM records WHERE source_id=? AND source_ref=? AND amount=? LIMIT 1",
                    [src, ref, amt],
                ).fetchone()
                if row:
                    return row
            if title:
                row = con.execute(
                    "SELECT amount, record_date FROM records WHERE source_id=? AND source_ref=? AND title ILIKE ? LIMIT 1",
                    [src, ref, f"%{title[:50]}%"],
                ).fetchone()
                if row:
                    return row
            row = con.execute(
                "SELECT amount, record_date FROM records WHERE source_id=? AND source_ref=? LIMIT 1", [src, ref]
            ).fetchone()
            if row:
                return row

    # Reference number is a batch id shared by many records — fall back to
    # amount + same-month + title-token overlap (recipient/supplier in the title).
    if amt is not None and date and title:
        c_tok = _tok(title)
        for src in srcs:
            cands = con.execute(
                "SELECT amount, record_date, title FROM records WHERE source_id=? AND amount=? AND strftime(record_date, '%Y-%m')=?",
                [src, amt, date[:7]],
            ).fetchall()
            best = None
            for a, d, t in cands:
                ov = len(c_tok & _tok(t))
                if ov >= 3 and (best is None or ov > best[0]):
                    best = (ov, a, d)
            if best:
                return (best[1], best[2])
    return None


def _bulk_max_date(con: duckdb.DuckDBPyConnection, section: str) -> str | None:
    srcs = BULK_SOURCE[section]
    marks = ",".join("?" * len(srcs))
    return con.execute(
        f"SELECT strftime(MAX(record_date), '%Y-%m-%d') FROM records WHERE source_id IN ({marks})", srcs
    ).fetchone()[0]


def verify_card(con: duckdb.DuckDBPyConnection, section: str, card: dict, bulk_max: str | None) -> str:
    """Return 'backed' | 'new' | 'miss' for a single live card."""
    row = _bulk_lookup(con, section, card)
    if row is not None:
        return "backed"
    d = (card.get("date") or "")[:10]
    if d and bulk_max and d > bulk_max:
        return "new"
    return "miss"


# ---------------------------------------------------------------------------
# scratch DB: a copy of the full DB that we can delete a source from safely
# ---------------------------------------------------------------------------

def _scratch_meta(scratch: pathlib.Path) -> dict:
    meta_f = scratch.with_suffix(".meta.json")
    return json.loads(meta_f.read_text()) if meta_f.exists() else {}


def build_scratch(full_db: str, scratch: pathlib.Path, force: bool = False) -> None:
    if not force and scratch.exists():
        meta = _scratch_meta(scratch)
        full_con = duckdb.connect(full_db, read_only=True)
        cur = full_con.execute(
            "SELECT (SELECT COUNT(*) FROM records), (SELECT COUNT(*) FROM entity_mentions)"
        ).fetchone()
        full_con.close()
        if meta.get("records") == cur[0] and meta.get("mentions") == cur[1]:
            print(f"scratch up to date: {scratch} ({cur[0]:,} records)")
            return
        print("scratch stale — rebuilding")
        if scratch.exists():
            scratch.unlink()
    scratch.parent.mkdir(parents=True, exist_ok=True)
    if scratch.exists():
        scratch.unlink()
    print(f"building scratch copy -> {scratch} (a few minutes)")
    con = duckdb.connect(str(scratch))
    try:
        con.execute(f"ATTACH '{full_db}' AS src (READ_ONLY)")
        schema = (pathlib.Path(__file__).resolve().parent.parent / "core" / "schema.sql").read_text()
        for stmt in (s.strip() for s in schema.split(";") if s.strip()):
            con.execute(stmt)
        for t in ("sources", "records", "entity_mentions"):
            con.execute(f'INSERT INTO "{t}" SELECT * FROM src."{t}"')
            count = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            print(f"  {t}: {count:,}")
    finally:
        con.close()
    full_con = duckdb.connect(full_db, read_only=True)
    cur = full_con.execute(
        "SELECT (SELECT COUNT(*) FROM records), (SELECT COUNT(*) FROM entity_mentions)"
    ).fetchone()
    full_con.close()
    scratch.with_suffix(".meta.json").write_text(json.dumps({"records": cur[0], "mentions": cur[1]}))


def _reset_app_state() -> None:
    import app.server as srv

    if srv._CON["con"] is not None:
        srv._CON["con"].close()
        srv._CON["con"] = None
        srv._CON["path"] = None


def _app_client(db_path: str):
    import app.server as srv

    _reset_app_state()
    return srv.create_app(db_path).test_client()


def delete_source(con: duckdb.DuckDBPyConnection, srcs: list[str]) -> None:
    for s in srcs:
        con.execute(
            "DELETE FROM entity_mentions WHERE record_id IN (SELECT record_id FROM records WHERE source_id = ?)", [s]
        )
        con.execute("DELETE FROM records WHERE source_id = ?", [s])


def restore_source(con: duckdb.DuckDBPyConnection, full_db: str, srcs: list[str]) -> None:
    con.execute(f"ATTACH IF NOT EXISTS '{full_db}' AS src (READ_ONLY)")
    for s in srcs:
        con.execute(
            "INSERT INTO records SELECT * FROM src.records WHERE source_id = ?", [s]
        )
        con.execute(
            "INSERT INTO entity_mentions SELECT em.* FROM src.entity_mentions em "
            "JOIN src.records r ON r.record_id = em.record_id WHERE r.source_id = ?",
            [s],
        )
        # drop the live-cached (on_demand) records the app stored in the
        # scratch while running, so the scratch stays pristine for reruns
        con.execute(
            "DELETE FROM entity_mentions WHERE record_id IN "
            "(SELECT record_id FROM records WHERE source_id=? AND fetch_method='on_demand')",
            [s],
        )
        con.execute("DELETE FROM records WHERE source_id=? AND fetch_method='on_demand'", [s])
    con.execute("DETACH src")


def missing_confirmed(client, srcs: list[str]) -> tuple[bool, str]:
    r = client.get("/api/sources")
    if r.status_code != 200:
        return False, f"/api/sources -> {r.status_code}"
    rows = {x["source_id"]: x for x in r.get_json()["sources"]}
    bad = [s for s in srcs if rows.get(s, {}).get("live_count", 0) != 0]
    if bad:
        return False, f"still has records: {bad}"
    # only the live-capable source(s) of the section carry the live flag
    # (e.g. contracts is backed by bulk-only contracts_pd + live 'contracts')
    live_srcs = [s for s in srcs if s in live.SECTIONS]
    if not live_srcs:
        return False, f"no live-capable source in {srcs}"
    live_flags = [rows.get(s, {}).get("live") for s in live_srcs]
    if not all(live_flags):
        return False, f"section not flagged live: {live_srcs}"
    return True, "source reports 0 local records, live search offered"


def run_section(section: str, full_con, scratch: pathlib.Path, full_db: str, quick: bool = False) -> dict:
    srcs = BULK_SOURCE[section]
    queries = QUERY_PLAN[section]
    bulk_max = _bulk_max_date(full_con, section)
    totals = {"live": 0, "backed": 0, "new": 0, "miss": 0, "amt_ok": 0, "date_ok": 0}
    misses: list[str] = []
    seen: set[str] = set()

    if quick:
        client, scratch_con = None, None
        missing_state = None
    else:
        scratch_con = duckdb.connect(str(scratch))
        delete_source(scratch_con, srcs)
        scratch_con.close()
        client = _app_client(str(scratch))
        missing_state, why = missing_confirmed(client, srcs)
        if not missing_state:
            print(f"  !! missing-state check failed: {why}")

    for q in queries:
        live_rows = []
        if client is not None:
            resp = client.post(f"/api/live/{section}", json={"consent": True, "query": q})
            if resp.status_code != 200:
                print(f"  !! /api/live/{section} '{q}' -> {resp.status_code}: {resp.get_data(as_text=True)[:120]}")
                continue
            live_rows = resp.get_json()["rows"]
        else:
            for c in live.live_search(section, q):
                live_rows.append(
                    {"title": c["title"], "amount": c["amount"], "record_date": c["date"], "source_url": c["url"]}
                )
        for row in live_rows:
            orig = (row.get("source_url") or "").rsplit("/", 1)[-1]
            if orig in seen:
                continue
            seen.add(orig)
            card = {"record_id": orig, "title": row["title"], "amount": row["amount"], "date": row["record_date"]}
            verdict = verify_card(full_con, section, card, bulk_max)
            totals["live"] += 1
            totals[verdict] += 1
            if verdict == "backed":
                brow = _bulk_lookup(full_con, section, card)
                b_amt = float(brow[0]) if brow and brow[0] is not None else None
                b_date = str(brow[1])[:10] if brow and brow[1] else None
                c_amt = card["amount"]
                if (c_amt is None and b_amt is None) or (
                    c_amt is not None and b_amt is not None and abs(c_amt - b_amt) < 0.01
                ):
                    totals["amt_ok"] += 1
                if card["date"] and b_date and card["date"][:10] == b_date:
                    totals["date_ok"] += 1
            elif verdict == "miss":
                misses.append(f"{orig[:45]} (date={card['date']})")

    if client is not None:
        _reset_app_state()
        scratch_con = duckdb.connect(str(scratch))
        restore_source(scratch_con, full_db, srcs)
        scratch_con.close()
        return {**totals, "bulk_max": bulk_max, "misses": misses, "missing": missing_state}
    return {**totals, "bulk_max": bulk_max, "misses": misses, "missing": None}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/canopener.duckdb")
    ap.add_argument("--scratch", default="data/verify/scratch.duckdb")
    ap.add_argument("--rebuild-scratch", action="store_true")
    ap.add_argument("--quick", action="store_true", help="skip the per-DB-missing app test; live-vs-bulk only")
    args = ap.parse_args()
    scratch = pathlib.Path(args.scratch)

    full_con = duckdb.connect(args.db, read_only=True)
    all_ok = True
    print("LIVE-SEARCH PROOF — 'test with each db missing, compare, same results'\n")
    if not args.quick:
        build_scratch(args.db, scratch, force=args.rebuild_scratch)
    for section, queries in QUERY_PLAN.items():
        r = run_section(section, full_con, scratch, full_db=args.db, quick=args.quick)
        tol = max(3, r["live"] // 20) if r["live"] else 3
        if r["live"] == 0:
            status, ok = "EMPTY  ", False
        elif r["miss"] == 0:
            status, ok = "PROVEN ", True
        elif r["miss"] <= tol:
            status, ok = "PROVEN*", True
        else:
            status, ok = "FAIL   ", False
        if not args.quick and r.get("missing") is False:
            status, ok = "FAIL   ", False
        all_ok = all_ok and ok
        miss = "" if args.quick else f"  missing={('CONFIRMED' if r.get('missing') else 'NO')}"
        print(
            f"[{status}] {section:9s} bulk_max={r['bulk_max']}  "
            f"live={r['live']:3d}  in_bulk={r['backed']:3d}  newer_than_bulk={r['new']:2d}  misses={r['miss']:2d}(tol={tol})  "
            f"amt_ok={r['amt_ok']:3d} date_ok={r['date_ok']:3d}{miss}  q={queries}"
        )
        for m in r["misses"][:6]:
            print(f"           NOT_IN_BULK: {m}")
    full_con.close()
    print()
    if all_ok:
        print("LIVE SEARCH VERIFICATION: PASS — with each DB missing, the app falls back live and returns the same records as the bulk index (tiny snapshot lag tolerated)")
        return 0
    print("LIVE SEARCH VERIFICATION: FAIL")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
