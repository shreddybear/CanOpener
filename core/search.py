from __future__ import annotations

import csv
import io

import duckdb

DEFAULT_LIMIT = 50


def _norm(term: str) -> str:
    return " ".join(term.strip().upper().split())


def build_search(
    dsl: dict,
    limit: int | None = None,
    alias: str = "records",
) -> tuple[str, list, int]:
    where: list[str] = []
    params: list = []
    q = dsl.get("q")
    if q:
        where.append("(title ILIKE ? OR COALESCE(extra,'') ILIKE ?)")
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


def run_search(con: duckdb.DuckDBPyConnection, dsl: dict, limit: int | None = None) -> dict:
    where_sql, params, lim = build_search(dsl, limit, alias="r")
    orders = {
        "date_desc": "r.record_date DESC NULLS LAST, r.record_id",
        "date_asc": "r.record_date ASC NULLS LAST, r.record_id",
        "amount_desc": "r.amount DESC NULLS LAST, r.record_id",
        "amount_asc": "r.amount ASC NULLS LAST, r.record_id",
    }
    order_sql = orders.get(dsl.get("order") or "date_desc", orders["date_desc"])
    totals = con.execute(
        f"SELECT COUNT(*), COALESCE(SUM(amount),0) FROM records r WHERE {where_sql}", params
    ).fetchone()
    rows = con.execute(
        f"""
        SELECT r.record_id, r.source_id, r.title, r.record_date, r.amount, r.currency,
               r.capture_date, r.fetch_method, r.source_url, r.source_ref,
               (SELECT string_agg(em.entity_raw || ' [' || COALESCE(em.role,'') || ']', ', ')
                FROM entity_mentions em WHERE em.record_id = r.record_id LIMIT 8) AS entities
        FROM records r
        WHERE {where_sql}
        ORDER BY {order_sql}
        LIMIT ?
        """,
        params + [lim],
    ).fetchall()
    cols = [
        "record_id", "source_id", "title", "record_date", "amount", "currency",
        "capture_date", "fetch_method", "source_url", "source_ref", "entities",
    ]
    return {
        "totals": {"records": totals[0], "amount": float(totals[1] or 0)},
        "rows": [dict(zip(cols, r)) for r in rows],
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
