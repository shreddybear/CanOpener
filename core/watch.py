"""Watchlist engine: flag names / companies / lobbyists / keywords, then detect
any record that mentions a watched entity (directly, or via an entity mention).

Each match is stored as a watch_hit and can raise a push flag / alert. This is
the "real-time investigation catching" capability — after any ingest or update,
scan the fresh records against the active watchlist.
"""
from __future__ import annotations

import hashlib
import re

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

    Two-stage for speed on a 10M+ row index: a fast ILIKE substring pre-filter
    over entity_mentions, then a whole-word match in Python (so 'BROOKFIELD'
    catches 'BROOKFIELD CORPORATIONS' but not 'BROOKFIELDISH')."""
    en = watch.get("entity_norm") or _norm(watch["name"])
    # Lookarounds, not \b: a name may start or end with punctuation (INC.,
    # C-CORE), where \b either refuses to match or matches inside a longer
    # word (INC. would match INC.EXTRA).
    word_re = re.compile(r"(?<!\w)" + re.escape(en) + r"(?!\w)")
    if since:
        rows = con.execute(
            """
            SELECT em.record_id, em.entity_norm, em.entity_raw
            FROM entity_mentions em JOIN records r ON r.record_id = em.record_id
            WHERE em.entity_norm ILIKE ? AND r.capture_date >= ?
            """,
            [f"%{en}%", since],
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT record_id, entity_norm, entity_raw FROM entity_mentions WHERE entity_norm ILIKE ?",
            [f"%{en}%"],
        ).fetchall()
    matched: dict[str, str] = {}
    for record_id, enorm, eraw in rows:
        if word_re.search(enorm or ""):
            matched.setdefault(record_id, eraw or enorm)
    if not matched:
        return 0
    # batch-fetch the record details for the matched record ids (chunked IN list)
    rec_ids = list(matched)
    details: dict[str, tuple] = {}
    chunk = 500
    for i in range(0, len(rec_ids), chunk):
        part = rec_ids[i : i + chunk]
        marks = ",".join("?" * len(part))
        for rid, sid, rdate, amt in con.execute(
            f"SELECT record_id, source_id, record_date, amount FROM records WHERE record_id IN ({marks})", part
        ).fetchall():
            details[rid] = (sid, rdate, amt)
    new = 0
    for record_id, entity_raw in matched.items():
        hit_id = hashlib.sha256(f"{watch['watch_id']}|{record_id}".encode()).hexdigest()[:24]
        if con.execute("SELECT 1 FROM watch_hits WHERE hit_id=?", [hit_id]).fetchone():
            continue
        sid, rdate, amt = details.get(record_id, (None, None, None))
        con.execute(
            "INSERT INTO watch_hits (hit_id, watch_id, record_id, source_id, matched_entity, record_date, amount) "
            "VALUES (?,?,?,?,?,?,?)",
            [hit_id, watch["watch_id"], record_id, sid, entity_raw, rdate, amt],
        )
        new += 1
    return new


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
