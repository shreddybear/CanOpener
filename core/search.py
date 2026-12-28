from __future__ import annotations

import csv
import io
import uuid

import duckdb

DEFAULT_LIMIT = 50


def _norm(term: str) -> str:
    return " ".join(term.strip().upper().split())


def entity_norms_ready(con: duckdb.DuckDBPyConnection) -> bool:
    """Has the small distinct-norms table been built? One light COUNT —
    this must never block: any waiting for the background build happens
    OUTSIDE the connection lock, in the caller."""
    try:
        return bool(con.execute("SELECT COUNT(*) FROM entity_norms").fetchone()[0])
    except duckdb.Error:
        return False


def _entity_mentions_present(con: duckdb.DuckDBPyConnection) -> bool:
    try:
        return bool(con.execute("SELECT COUNT(*) FROM entity_mentions").fetchone()[0])
    except duckdb.Error:
        return False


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
        # a levenshtein <= 2 match is always within 2 characters of length —
        # the abs(length() - length()) guard lets the engine reject most rows
        # before the edit-distance math
        conds.append(
            "(entity_norm = ? OR entity_norm ILIKE ? "
            "OR (abs(length(entity_norm) - length(?)) <= 2 AND levenshtein(entity_norm, ?) <= 2))"
        )
        params += [n, f"%{n}%", n, n]
    if not conds:
        return []
    table = "entity_norms"
    if not entity_norms_ready(con):
        if not _entity_mentions_present(con):
            return []  # no data at all: no hits, no waiting
        table = "entity_mentions"  # build not landed: slower, but exact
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
                f"WHERE em.record_id = {alias}.record_id AND (em.entity_norm = ? OR em.entity_norm ILIKE ? "
                f"OR (abs(length(em.entity_norm) - length(?)) <= 2 AND levenshtein(em.entity_norm, ?) <= 2)))"
            )
            params += [n, f"%{n}%", n, n]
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


def record_ids(con: duckdb.DuckDBPyConnection, dsl: dict) -> tuple[str, list]:
    """(where_sql, params) matching a search DSL over ALL records — no limit,
    no display columns. Batch jobs (scheduled searches) insert straight from
    this so a large match set never has to fit in Python memory. The saved
    DSL's own limit, if any, is ignored: a scheduled run covers every match."""
    d = dict(dsl)
    ent = d.get("entity")
    if ent:
        names = [n for n in (_norm(e) for e in ent.split(",")) if n]
        d["entity_cands"] = entity_candidates(con, names) if names else []
        d["entity"] = None
        if not d["entity_cands"]:
            return "1=0", []
    where_sql, params, _ = build_search(d, alias="r")
    return where_sql, params


def _entities_for(con: duckdb.DuckDBPyConnection, record_ids: list) -> dict:
    """Entity chips (max 8 per record) for a set of record ids, one batched
    query. The per-row correlated version costs ~1.7s for a 100-row page on
    a 34M-row mentions table; this takes ~0.07s. The ids ride in a temp
    table (up to 200k for /api/export — a quoted IN list is the bottleneck)."""
    if not record_ids:
        return {}
    tmp = "echips_" + uuid.uuid4().hex
    try:
        con.execute(f"CREATE TEMP TABLE {tmp} (record_id VARCHAR)")
        con.execute(
            f"INSERT INTO {tmp} SELECT unnest(?::VARCHAR[])",
            [[str(r) for r in record_ids]],
        )
        rows = con.execute(
            f"""
            SELECT record_id, string_agg(chip, ', ' ORDER BY chip)
            FROM (
                SELECT m.record_id AS record_id,
                       m.entity_raw || ' [' || COALESCE(m.role, '') || ']' AS chip,
                       ROW_NUMBER() OVER (PARTITION BY m.record_id ORDER BY m.entity_raw) AS rn
                FROM entity_mentions m
                JOIN {tmp} t ON t.record_id = m.record_id
            )
            WHERE rn <= 8
            GROUP BY record_id
            """
        ).fetchall()
    finally:
        con.execute(f"DROP TABLE IF EXISTS {tmp}")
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
        # only what the totals and the ordering need — materializing every
        # display column of a large match set is what made the scan slow
        con.execute(
            f"CREATE TEMP TABLE {tmp} AS "
            f"SELECT r.record_id, r.record_date, r.amount FROM records r WHERE {where_sql}",
            params,
        )
        totals = con.execute(
            f"SELECT COUNT(*), COALESCE(SUM(amount),0) FROM {tmp}"
        ).fetchone()
        if not totals[0]:
            return {"totals": {"records": 0, "amount": 0.0}, "rows": []}
        orders = {
            "date_desc": "t.record_date DESC NULLS LAST, t.record_id",
            "date_asc": "t.record_date ASC NULLS LAST, t.record_id",
            "amount_desc": "t.amount DESC NULLS LAST, t.record_id",
            "amount_asc": "t.amount ASC NULLS LAST, t.record_id",
        }
        order_sql = orders.get(dsl.get("order") or "date_desc", orders["date_desc"])
        # one join instead of a quoted IN list of every page id: up to 200k
        # ids for /api/export, and an inner join skips rows a purge removed
        # between the match scan and this fetch instead of a KeyError
        drows = con.execute(
            f"SELECT {', '.join('r.' + c for c in _PAGE_COLS)} "
            f"FROM {tmp} t JOIN records r ON r.record_id = t.record_id "
            f"ORDER BY {order_sql} LIMIT ?",
            [lim],
        ).fetchall()
    finally:
        con.execute(f"DROP TABLE IF EXISTS {tmp}")
    out = [dict(zip(_PAGE_COLS, r)) for r in drows]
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
