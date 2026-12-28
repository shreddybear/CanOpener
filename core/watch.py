"""Watchlist engine: flag names / companies / lobbyists / keywords, then detect
any record that mentions a watched entity (directly, or via an entity mention).

Each match is stored as a watch_hit and can raise a push flag / alert. This is
the "real-time investigation catching" capability — after any ingest or update,
scan the fresh records against the active watchlist.
"""
from __future__ import annotations

import hashlib
import re
import uuid

import duckdb


def _norm(term: str) -> str:
    return " ".join(term.strip().upper().split())


def _watch_id(name: str, watch_type: str) -> str:
    h = hashlib.sha256(f"{watch_type}|{_norm(name)}".encode()).hexdigest()
    return f"watch-{h[:16]}"


def add_watch(con: duckdb.DuckDBPyConnection, name: str, watch_type: str = "keyword", notes: str = "") -> dict:
    name = name.strip()
    if not name:
        raise ValueError("watch name is empty")
    wid = _watch_id(name, watch_type)
    con.execute(
        """
        INSERT INTO watchlist (watch_id, name, entity_norm, watch_type, notes, active)
        VALUES (?,?,?,?,?,TRUE)
        ON CONFLICT (watch_id) DO UPDATE SET
            active = TRUE,
            notes = COALESCE(EXCLUDED.notes, watchlist.notes)
        """,
        [wid, name, _norm(name), watch_type, notes or None],
    )
    return {"watch_id": wid, "name": name, "watch_type": watch_type}


def remove_watch(con: duckdb.DuckDBPyConnection, watch_id: str) -> None:
    con.execute("DELETE FROM watchlist WHERE watch_id=?", [watch_id])
    con.execute("DELETE FROM watch_hits WHERE watch_id=?", [watch_id])


def set_active(con: duckdb.DuckDBPyConnection, watch_id: str, active: bool) -> None:
    con.execute("UPDATE watchlist SET active=? WHERE watch_id=?", [active, watch_id])


def list_watches(con: duckdb.DuckDBPyConnection) -> list[dict]:
    rows = con.execute(
        """
        SELECT w.watch_id, w.name, w.watch_type, w.notes, w.active, w.created_at,
               (SELECT COUNT(*) FROM watch_hits h WHERE h.watch_id = w.watch_id) AS hits,
               (SELECT MAX(h.created_at) FROM watch_hits h WHERE h.watch_id = w.watch_id) AS last_hit
        FROM watchlist w ORDER BY w.name
        """
    ).fetchall()
    return [
        {
            "watch_id": r[0], "name": r[1], "watch_type": r[2], "notes": r[3],
            "active": bool(r[4]), "created_at": str(r[5]), "hits": r[6], "last_hit": str(r[7]) if r[7] else None,
        }
        for r in rows
    ]


def scan_watch(con: duckdb.DuckDBPyConnection, watch: dict, since: str | None = None) -> int:
    """Scan records against one watch; store new hits. Returns the number of NEW
    hits found. `since` (ISO date) limits the scan to records captured on/after
    that date (used for real-time detection of fresh records).

    The watch is matched against the small distinct-norms table first (ILIKE
    pre-filter, then the whole-word regex in Python over that small set, so
    'BROOKFIELD' catches 'BROOKFIELD CORPORATIONS' but not 'BROOKFIELDISH');
    the matching norms go into a temp table, and every hit is written with one
    INSERT...SELECT...ON CONFLICT — so a watch hitting hundreds of thousands
    of records costs one bulk insert, not one existence check and one INSERT
    per hit."""
    en = watch.get("entity_norm") or _norm(watch["name"])
    # Lookarounds, not \b: a name may start or end with punctuation (INC.,
    # C-CORE), where \b either refuses to match or matches inside a longer
    # word (INC. would match INC.EXTRA).
    word_re = re.compile(r"(?<!\w)" + re.escape(en) + r"(?!\w)")
    try:
        norms_ready = bool(con.execute("SELECT COUNT(*) FROM entity_norms").fetchone()[0])
    except duckdb.Error:
        norms_ready = False
    table = "entity_norms" if norms_ready else "entity_mentions"
    rows = con.execute(
        f"SELECT DISTINCT entity_norm FROM {table} WHERE entity_norm ILIKE ?", [f"%{en}%"]
    ).fetchall()
    matched_norms = sorted({r[0] for r in rows if word_re.search(r[0] or "")})
    if not matched_norms:
        return 0
    wid = watch["watch_id"]
    before = con.execute("SELECT COUNT(*) FROM watch_hits WHERE watch_id = ?", [wid]).fetchone()[0]
    tmp = "wscan_" + uuid.uuid4().hex
    try:
        con.execute(f"CREATE TEMP TABLE {tmp} (entity_norm VARCHAR)")
        con.executemany(f"INSERT INTO {tmp} VALUES (?)", [[n] for n in matched_norms])
        # hit_id stays sha256(f"{watch_id}|{record_id}").hexdigest()[:24] —
        # the SQL hash is byte-identical to the Python one. ROW_NUMBER keeps
        # exactly one row per record (a record can mention several matching
        # norms): that makes matched_entity deterministic and guarantees the
        # inserted keys are unique before the conflict check sees them.
        since_sql = " AND r.capture_date >= ?" if since else ""
        con.execute(
            f"""
            INSERT INTO watch_hits
                (hit_id, watch_id, record_id, source_id, matched_entity, record_date, amount)
            SELECT hit_id, watch_id, record_id, source_id, matched_entity, record_date, amount
            FROM (
                SELECT substr(sha256(? || '|' || em.record_id), 1, 24) AS hit_id,
                       ? AS watch_id, em.record_id,
                       r.source_id AS source_id,
                       COALESCE(em.entity_raw, em.entity_norm) AS matched_entity,
                       r.record_date, r.amount,
                       ROW_NUMBER() OVER (PARTITION BY em.record_id ORDER BY em.entity_raw) AS rn
                FROM entity_mentions em
                JOIN records r ON r.record_id = em.record_id
                WHERE em.entity_norm IN (SELECT entity_norm FROM {tmp}){since_sql}
            )
            WHERE rn = 1
            ON CONFLICT (hit_id) DO NOTHING
            """,
            [wid, wid] + ([since] if since else []),
        )
    finally:
        con.execute(f"DROP TABLE IF EXISTS {tmp}")
    after = con.execute("SELECT COUNT(*) FROM watch_hits WHERE watch_id = ?", [wid]).fetchone()[0]
    return after - before


def scan_all(con: duckdb.DuckDBPyConnection, since: str | None = None) -> dict:
    """Run every active watch against the records (optionally only fresh records
    captured on/after `since`). Returns per-watch new-hit counts + totals."""
    watches = [
        {"watch_id": r[0], "name": r[1], "entity_norm": r[2]}
        for r in con.execute("SELECT watch_id, name, entity_norm FROM watchlist WHERE active").fetchall()
    ]
    out: dict[str, int] = {}
    total = 0
    for w in watches:
        n = scan_watch(con, w, since=since)
        if n:
            out[w["name"]] = n
            total += n
    return {"watches_scanned": len(watches), "new_hits": total, "by_watch": out}


def recent_hits(con: duckdb.DuckDBPyConnection, limit: int = 50) -> list[dict]:
    rows = con.execute(
        """
        SELECT h.hit_id, h.watch_id, w.name, h.record_id, h.source_id, h.matched_entity,
               h.record_date, h.amount, h.created_at, h.notified, r.title, r.source_url
        FROM watch_hits h
        JOIN watchlist w ON w.watch_id = h.watch_id
        LEFT JOIN records r ON r.record_id = h.record_id
        ORDER BY h.created_at DESC
        LIMIT ?
        """,
        [limit],
    ).fetchall()
    return [
        {
            "hit_id": r[0], "watch_id": r[1], "watch_name": r[2], "record_id": r[3], "source_id": r[4],
            "matched_entity": r[5], "record_date": str(r[6])[:10] if r[6] else None, "amount": float(r[7]) if r[7] is not None else None,
            "created_at": str(r[8]), "notified": bool(r[9]), "title": r[10], "source_url": r[11],
        }
        for r in rows
    ]


def mark_notified(con: duckdb.DuckDBPyConnection, hit_id: str) -> None:
    con.execute("UPDATE watch_hits SET notified=TRUE WHERE hit_id=?", [hit_id])
