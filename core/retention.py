"""Retention policies — per-record precedence.

Policies are layered, the way the UI has always promised: for each record,
the MOST SPECIFIC armed policy that applies to it (entity > search > group >
source > global) decides what would be removed. An armed entity policy only
reaches records that mention that entity; an armed source policy only reaches
that source; the global policy is the floor. There is no single "winning"
policy for the whole database — precedence is resolved record by record, in
SQL, so a preview counts exactly what a mark would touch.

Rules (each evaluated against the record's own dates — no outside input):
  keep_all            nothing
  years_from_record   record_date older than N years
  days_from_capture   capture_date older than N days
  one_shot            on-demand/user-supplied fetches, captured N days ago
                      (default 30) — the live-cache rule

Records flagged keep are never touched, and already-marked records are not
marked twice. Nothing here deletes: mark, then purge after the grace period.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import duckdb

from core.db import WRITE_LOCK

SCOPE_RANK = {"entity": 5, "search": 4, "group": 3, "source": 2, "global": 1}
DEFAULT_GRACE_SECONDS = 24 * 3600
RULES = ("keep_all", "years_from_record", "days_from_capture", "one_shot")

# A record is "affected" when the rule of its most specific armed policy
# says to drop it. `winner` resolves precedence per record; the rule is
# evaluated against that record's own columns.
_WINNER = """
WITH pol AS (
    SELECT policy_id, scope, scope_ref, rule, value,
           CASE scope
               WHEN 'entity' THEN 5 WHEN 'search' THEN 4 WHEN 'group' THEN 3
               WHEN 'source' THEN 2 ELSE 1
           END AS rank
    FROM policies WHERE armed = TRUE
),
winner AS (
    SELECT record_id, policy_id, rule, value
    FROM (
        SELECT r.record_id, p.policy_id, p.rule, p.value,
               ROW_NUMBER() OVER (
                   PARTITION BY r.record_id
                   ORDER BY p.rank DESC, p.policy_id
               ) AS rn
        FROM records r
        JOIN pol p
          ON p.scope = 'global'
          OR (p.scope = 'source' AND r.source_id = p.scope_ref)
          OR (p.scope IN ('search', 'group')
              AND EXISTS (SELECT 1 FROM group_members m
                          WHERE m.group_id = p.scope_ref AND m.record_id = r.record_id))
          OR (p.scope = 'entity'
              AND EXISTS (SELECT 1 FROM entity_mentions m
                          WHERE m.entity_norm = p.scope_ref AND m.record_id = r.record_id))
    )
    WHERE rn = 1
)
"""

# interval math from a column value: n * INTERVAL '1 year' (DuckDB 2.x).
# Dates come from the record's own row (r); rule/value from its winning policy (w).
_RULE_EVAL = """
    CASE w.rule
        WHEN 'keep_all' THEN FALSE
        WHEN 'years_from_record'
            THEN r.record_date IS NOT NULL
                 AND r.record_date < CURRENT_DATE - (w.value * INTERVAL '1 year')
        WHEN 'days_from_capture'
            THEN r.capture_date < now() - (w.value * INTERVAL '1 day')
        WHEN 'one_shot'
            THEN r.fetch_method IN ('on_demand', 'user_supplied')
                 AND r.capture_date < now() - (COALESCE(w.value, 30) * INTERVAL '1 day')
    END
"""

# keep flags live in record_keeps (survive re-ingest), not on the row
_GUARD = "r.record_id NOT IN (SELECT record_id FROM record_keeps) AND r.record_id NOT IN (SELECT record_id FROM purge_marks)"


def _affected_query(select: str, group_by: str = "") -> str:
    return f"""
{_WINNER}
SELECT {select}
FROM winner w
JOIN records r ON r.record_id = w.record_id
WHERE ({_RULE_EVAL})
  AND {_GUARD}{(" GROUP BY " + group_by) if group_by else ""}
"""


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def norm_name(name: str) -> str:
    """Normalize an entity name the same way entity search does."""
    return " ".join(str(name or "").strip().upper().split())


def add_policy(
    con: duckdb.DuckDBPyConnection,
    scope: str,
    rule: str,
    value: int | None = None,
    scope_ref: str | None = None,
    armed: bool = True,
) -> str:
    if scope not in SCOPE_RANK:
        raise ValueError(f"bad scope: {scope}")
    if rule not in RULES:
        raise ValueError(f"bad rule: {rule}")
    if scope != "global" and not (scope_ref or "").strip():
        raise ValueError(f"{scope} policies need a scope_ref")
    if rule in ("years_from_record", "days_from_capture") and value is None:
        raise ValueError(f"{rule} needs a value")
    if scope == "entity":
        scope_ref = norm_name(scope_ref)
    pid = new_id("p")
    with WRITE_LOCK:
        con.execute(
            "INSERT INTO policies (policy_id, scope, scope_ref, rule, value, armed) VALUES (?,?,?,?,?,?)",
            [pid, scope, scope_ref, rule, value, armed],
        )
    return pid


def list_policies(con: duckdb.DuckDBPyConnection) -> list[tuple]:
    return con.execute(
        "SELECT policy_id, scope, COALESCE(scope_ref,'-'), rule, COALESCE(value,-1), armed FROM policies ORDER BY scope, policy_id"
    ).fetchall()


def _single_global_winner(con: duckdb.DuckDBPyConnection) -> dict | None:
    """The one policy that decides every record, when every armed policy is
    global (the common case — no per-record join or window needed). Among
    armed globals they rank equally, so the lowest policy_id wins, exactly
    as the general path's tie-break does."""
    row = con.execute(
        "SELECT COUNT(*) FROM policies WHERE armed = TRUE AND scope <> 'global'"
    ).fetchone()
    if row[0]:
        return None
    w = con.execute(
        "SELECT policy_id, rule, value FROM policies "
        "WHERE armed = TRUE AND scope = 'global' ORDER BY policy_id LIMIT 1"
    ).fetchone()
    return {"policy_id": w[0], "rule": w[1], "value": w[2]} if w else None


def _single_rule_pred(rule: str, value) -> str:
    """The rule evaluated with a literal — no winner CTE, one plain scan."""
    v = int(value) if value is not None else None
    if rule == "keep_all":
        return "1=0"
    if rule == "years_from_record":
        return f"record_date IS NOT NULL AND record_date < CURRENT_DATE - ({v} * INTERVAL '1 year')"
    if rule == "days_from_capture":
        return f"capture_date < now() - ({v} * INTERVAL '1 day')"
    if rule == "one_shot":
        v = v if v is not None else 30
        return (f"fetch_method IN ('on_demand', 'user_supplied') "
                f"AND capture_date < now() - ({v} * INTERVAL '1 day')")
    raise ValueError(f"unknown rule: {rule}")


def dry_run(con: duckdb.DuckDBPyConnection) -> dict:
    """What a mark would touch, under per-record precedence."""
    w = _single_global_winner(con)
    if w is None and con.execute("SELECT COUNT(*) FROM policies WHERE armed = TRUE").fetchone()[0] == 0:
        return {"records_to_remove": 0, "amount_affected": 0.0, "per_policy": []}
    if w is not None:
        row = con.execute(
            f"SELECT COUNT(*) AS n, COALESCE(SUM(r.amount), 0) AS amt FROM records r "
            f"WHERE {_single_rule_pred(w['rule'], w['value'])} AND {_GUARD}"
        ).fetchone()
        per = [] if row[0] == 0 else [(w["policy_id"], int(row[0]))]
        return {
            "records_to_remove": int(row[0] or 0),
            "amount_affected": float(row[1] or 0),
            "per_policy": [{"policy_id": pid, "records": n} for pid, n in per],
        }
    # one pass over the expensive winner CTE: land the affected rows in a
    # per-call temp table, then the totals and the per-policy counts are
    # cheap aggregates over it (the unique name keeps parallel dry runs
    # apart, as in search.run_search / watch.scan_watch)
    tmp = "_dryrun_" + uuid.uuid4().hex
    try:
        con.execute(
            f"CREATE TEMP TABLE {tmp} AS " + _affected_query("w.policy_id, r.amount")
        )
        row = con.execute(
            f"SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS amt FROM {tmp}"
        ).fetchone()
        per = con.execute(
            f"SELECT policy_id AS pid, COUNT(*) AS n FROM {tmp} GROUP BY policy_id"
        ).fetchall()
    finally:
        con.execute(f"DROP TABLE IF EXISTS {tmp}")
    return {
        "records_to_remove": int(row[0] or 0),
        "amount_affected": float(row[1] or 0),
        "per_policy": [{"policy_id": pid, "records": int(n)} for pid, n in per],
    }


def mark(con: duckdb.DuckDBPyConnection) -> int:
    """Mark every record its own most-specific armed policy affects."""
    w = _single_global_winner(con)
    if w is None and con.execute("SELECT COUNT(*) FROM policies WHERE armed = TRUE").fetchone()[0] == 0:
        return con.execute("SELECT COUNT(*) FROM purge_marks").fetchone()[0]
    if w is not None:
        con.execute(
            f"""
            INSERT INTO purge_marks (record_id, policy_id, marked_at)
            SELECT record_id, ?, now() FROM records r
            WHERE {_single_rule_pred(w['rule'], w['value'])} AND {_GUARD}
            ON CONFLICT (record_id) DO NOTHING
            """,
            [w["policy_id"]],
        )
        return con.execute("SELECT COUNT(*) FROM purge_marks").fetchone()[0]
    con.execute(
        f"""
{_WINNER}
INSERT INTO purge_marks (record_id, policy_id, marked_at)
SELECT w.record_id, w.policy_id, now()
FROM winner w
JOIN records r ON r.record_id = w.record_id
WHERE ({_RULE_EVAL})
  AND {_GUARD}
ON CONFLICT (record_id) DO NOTHING
"""
    )
    return con.execute("SELECT COUNT(*) FROM purge_marks").fetchone()[0]


def unmark(con: duckdb.DuckDBPyConnection, policy_id: str | None = None) -> int:
    if policy_id:
        con.execute("DELETE FROM purge_marks WHERE policy_id = ?", [policy_id])
    else:
        con.execute("DELETE FROM purge_marks")
    return con.execute("SELECT COUNT(*) FROM purge_marks").fetchone()[0]


def purge(con: duckdb.DuckDBPyConnection, grace_seconds: int = DEFAULT_GRACE_SECONDS) -> int:
    """Delete only records whose mark is older than the grace period.

    One transaction: the expiring ids go into a temp table, then the
    dependent rows (mentions, watch hits, group membership), the records
    and finally the marks are deleted by id. That replaces the old
    follow-up delete that anti-joined every mention row against records.
    """
    con.execute("BEGIN TRANSACTION")
    try:
        con.execute(
            f"""
            CREATE TEMP TABLE _purge_ids AS
            SELECT record_id FROM purge_marks
            WHERE marked_at < now() - INTERVAL '{int(grace_seconds)} seconds'
            """
        )
        for table in ("entity_mentions", "watch_hits", "group_members", "records"):
            con.execute(
                f"DELETE FROM {table} WHERE record_id IN (SELECT record_id FROM _purge_ids)"
            )
        con.execute(
            "DELETE FROM purge_marks WHERE record_id IN (SELECT record_id FROM _purge_ids)"
        )
        con.execute("COMMIT")
        con.execute("DROP TABLE IF EXISTS _purge_ids")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return con.execute("SELECT COUNT(*) FROM purge_marks").fetchone()[0]


def set_keep_flag(con: duckdb.DuckDBPyConnection, record_id: str, keep: bool) -> None:
    """Live in record_keeps, not on records, so a re-ingest (which deletes
    and re-inserts a source's rows) can never wipe a keep flag."""
    if keep:
        con.execute(
            "INSERT INTO record_keeps (record_id) VALUES (?) ON CONFLICT (record_id) DO NOTHING",
            [record_id],
        )
    else:
        con.execute("DELETE FROM record_keeps WHERE record_id = ?", [record_id])


def has_keep_flag(con: duckdb.DuckDBPyConnection, record_id: str) -> bool:
    return bool(
        con.execute("SELECT 1 FROM record_keeps WHERE record_id = ?", [record_id]).fetchone()
    )


def seed_live_retention_policy(con: duckdb.DuckDBPyConnection, days: int = 30) -> str | None:
    """Idempotent: ensure a global armed one-shot policy exists for live (on_demand) fetches.

    The check and the insert are one critical section: two parallel
    live searches must not both see "no policy" and both insert one."""
    with WRITE_LOCK:
        row = con.execute(
            "SELECT policy_id FROM policies WHERE scope='global' AND rule='one_shot'"
        ).fetchone()
        if row:
            return row[0]
        return add_policy(con, "global", "one_shot", value=days, scope_ref=None, armed=True)
