from __future__ import annotations

import csv
import io
import uuid

import duckdb

DEFAULT_LIMIT = 50


def _norm(term: str) -> str:
    return " ".join(term.strip().upper().split())


def _entity_norms_wait(con: duckdb.DuckDBPyConnection, timeout: float = 90.0, poll: float = 2.0) -> int:
    """Row count of entity_norms, waiting briefly for the server's background
    build to land. Without this, an entity search in the first moments after
    start would fall back to a full levenshtein scan of every mention row —
    the single slowest query in the app. If the build does not land within
    `timeout` the caller falls back (correct, just slower)."""
    import time

    deadline = time.monotonic() + timeout
    while True:
        try:
            n = con.execute("SELECT COUNT(*) FROM entity_norms").fetchone()[0]
        except duckdb.Error:
            n = 0  # table does not exist yet (warm-up not run on this DB)
        if n:
            return n
        if time.monotonic() >= deadline:
            return 0
        time.sleep(poll)


def entity_candidates(
    con: duckdb.DuckDBPyConnection, names: list[str]
) -> list[str]:
    """Every distinct entity norm matching any of `names` — exact, substring,
    or edit distance <= 2. A record counts as a hit when one of its mentions
    carries one of these norms.

    The distance math runs over the small entity_norms table (distinct norms —
    ~1% of the mention rows) instead of the full mention table, and a record
    whose candidate set is empty can be ruled out without touching records at
    all.
    """
    conds: list[str] = []
    params: list = []
    for n in names:
        conds.append(
            "(entity_norm = ? OR entity_norm ILIKE ? OR levenshtein(entity_norm, ?) <= 2)"
        )
        params += [n, f"%{n}%", n]
    if not conds:
        return []
    table = "entity_norms"
    if not _entity_norms_wait(con):
        table = "entity_mentions"  # build did not land in time: slower, but exact
    rows = con.execute(
        "SELECT DISTINCT entity_norm FROM " + table + " WHERE " + " OR ".join(conds),
        params,
    ).fetchall()
    return [r[0] for r in rows]


def build_search(
    dsl: dict,
    limit: int | None = None,
    alias: str = "records",
) -> tuple[str, list, int]:
    where: list[str] = []
    params: list = []
    q = dsl.get("q")
    if q:
        where.append("(title ILIKE ? OR extra ILIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    src = dsl.get("source")
    if src:
        srcs = [s.strip() for s in src.split(",") if s.strip()]
        if len(srcs) == 1:
            where.append("source_id = ?")
            params.append(srcs[0])
        else:
            where.append("source_id IN (" + ",".join("?" * len(srcs)) + ")")
            params += srcs
    cands = dsl.get("entity_cands")
    if cands is not None:
        if not cands:
            where.append("1=0")
        else:
            where.append(
                f"EXISTS (SELECT 1 FROM entity_mentions em "
                f"WHERE em.record_id = {alias}.record_id "
                f"AND em.entity_norm IN ({','.join('?' * len(cands))}))"
            )
            params += cands
    ent = dsl.get("entity")
    if ent:
        ent_conds = []
        for e in ent.split(","):
            n = _norm(e)
            if not n:
                continue
            ent_conds.append(
                f"EXISTS (SELECT 1 FROM entity_mentions em "
                f"WHERE em.record_id = {alias}.record_id AND (em.entity_norm = ? OR em.entity_norm ILIKE ? OR levenshtein(em.entity_norm, ?) <= 2))"
            )
            params += [n, f"%{n}%", n]
        if ent_conds:
            where.append("(" + " OR ".join(ent_conds) + ")")
    dt_from = dsl.get("date_from")
    if dt_from:
        where.append("record_date >= ?")
        params.append(dt_from)
    ref = dsl.get("ref")
    if ref:
        where.append(f"{alias}.source_ref ILIKE ?")
        params.append(f"%{ref.strip()}%")
    dt_to = dsl.get("date_to")
    if dt_to:
        where.append("record_date <= ?")
        params.append(dt_to)
    min_amount = dsl.get("min_amount")
    if min_amount is not None:
        where.append("amount >= ?")
        params.append(min_amount)
    max_amount = dsl.get("max_amount")
    if max_amount is not None:
        where.append("amount <= ?")
        params.append(max_amount)
    group = dsl.get("group")
    if group:
        where.append("record_id IN (SELECT record_id FROM group_members WHERE group_id = ?)")
        params.append(group)
    party = dsl.get("party")
    if party:
        where.append("COALESCE(json_extract_string(extra,'$.party'),'') = ?")
        params.append(party)
    speaker = dsl.get("speaker")
    if speaker:
        where.append(
            f"EXISTS (SELECT 1 FROM entity_mentions em "
            f"WHERE em.record_id = {alias}.record_id AND em.entity_type='person' "
            f"AND (em.entity_norm = ? OR em.entity_norm ILIKE ?))"
        )
        params += [speaker.strip().upper(), f"%{speaker.strip().upper()}%"]
    where_sql = " AND ".join(where) if where else "1=1"
    lim = limit or dsl.get("limit") or DEFAULT_LIMIT
    return where_sql, params, lim


def _entities_for(con: duckdb.DuckDBPyConnection, record_ids: list) -> dict:
    """Entity chips (max 8 per record) for a set of record ids, one batched
    query. The per-row correlated version costs ~1.7s for a 100-row page on
    a 34M-row mentions table; this takes ~0.07s."""
    if not record_ids:
        return {}
    quoted = ",".join("'" + str(r).replace("'", "''") + "'" for r in record_ids)
    rows = con.execute(
        f"""
        SELECT record_id, string_agg(chip, ', ')
        FROM (
            SELECT record_id,
                   entity_raw || ' [' || COALESCE(role, '') || ']' AS chip,
                   ROW_NUMBER() OVER (PARTITION BY record_id ORDER BY entity_raw) AS rn
            FROM entity_mentions
            WHERE record_id IN ({quoted})
        )
        WHERE rn <= 8
        GROUP BY record_id
        """
    ).fetchall()
    return {r[0]: r[1] for r in rows}


_PAGE_COLS = (
    "record_id", "source_id", "title", "record_date", "amount", "currency",
    "capture_date", "fetch_method", "source_url", "source_ref",
)


def run_search(con: duckdb.DuckDBPyConnection, dsl: dict, limit: int | None = None) -> dict:
    dsl = dict(dsl)
    # entity name(s) -> candidate norms up front, so the scan below only ever
    # probes a tiny candidate set (and an empty set skips the scan entirely)
    ent = dsl.get("entity")
    if ent:
        names = [n for n in (_norm(e) for e in ent.split(",")) if n]
        dsl["entity_cands"] = entity_candidates(con, names) if names else []
        dsl["entity"] = None
        if not dsl["entity_cands"]:
            return {"totals": {"records": 0, "amount": 0.0}, "rows": []}
    where_sql, params, lim = build_search(dsl, limit, alias="r")
    # A bare start (no filters at all, default sort) must not materialize the
    # whole table: the landing view is just the newest rows and the totals
    # are one light pass. On a 13M-row DB the general path costs tens of
    # seconds on EVERY app start — this makes it instant.
    if where_sql == "1=1" and (dsl.get("order") or "date_desc") == "date_desc":
        totals = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount),0) FROM records"
        ).fetchone()
        if not totals[0]:
            return {"totals": {"records": 0, "amount": 0.0}, "rows": []}
        rows = con.execute(
            f"SELECT {', '.join(_PAGE_COLS)} FROM records "
            "ORDER BY record_date DESC NULLS LAST, record_id LIMIT ?",
            [lim],
        ).fetchall()
        out = [dict(zip(_PAGE_COLS, r)) for r in rows]
        ents = _entities_for(con, [r["record_id"] for r in out])
        for r in out:
            r["entities"] = ents.get(r["record_id"])
        return {
            "totals": {"records": totals[0], "amount": float(totals[1] or 0)},
            "rows": out,
        }
    # one scan of records: materialize the match set (display columns only),
    # then the totals and the page are cheap queries over that set. The temp
    # name is unique per call — run_search is reachable without the app lock
    # (group creation, scheduled searches), and a fixed name would race.
    tmp = "cmatch_" + uuid.uuid4().hex
    try:
        con.execute(
            f"CREATE TEMP TABLE {tmp} AS "
            f"SELECT r.{', '.join(_PAGE_COLS)} "
            f"FROM records r WHERE {where_sql}",
            params,
        )
        totals = con.execute(
            f"SELECT COUNT(*), COALESCE(SUM(amount),0) FROM {tmp}"
        ).fetchone()
        if not totals[0]:
            return {"totals": {"records": 0, "amount": 0.0}, "rows": []}
        orders = {
            "date_desc": "record_date DESC NULLS LAST, record_id",
            "date_asc": "record_date ASC NULLS LAST, record_id",
            "amount_desc": "amount DESC NULLS LAST, record_id",
            "amount_asc": "amount ASC NULLS LAST, record_id",
        }
        order_sql = orders.get(dsl.get("order") or "date_desc", orders["date_desc"])
        rows = con.execute(
            f"SELECT {', '.join('m.' + c for c in _PAGE_COLS)} FROM {tmp} m "
            f"ORDER BY {order_sql} LIMIT ?",
            [lim],
        ).fetchall()
    finally:
        con.execute(f"DROP TABLE IF EXISTS {tmp}")
    out = [dict(zip(_PAGE_COLS, r)) for r in rows]
    ents = _entities_for(con, [r["record_id"] for r in out])
    for r in out:
        r["entities"] = ents.get(r["record_id"])
    return {
        "totals": {"records": totals[0], "amount": float(totals[1] or 0)},
        "rows": out,
    }


def to_csv(result: dict) -> str:
    buf = io.StringIO()
    if not result["rows"]:
        return ""
    writer = csv.writer(buf)
    cols = list(result["rows"][0].keys())
    writer.writerow(cols)
    for row in result["rows"]:
        writer.writerow(["" if v is None else v for v in (row[c] for c in cols)])
    return buf.getvalue()
