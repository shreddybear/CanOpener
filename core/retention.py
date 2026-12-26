from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

import duckdb

SCOPE_RANK = {"entity": 5, "search": 4, "group": 3, "source": 2, "global": 1}
DEFAULT_GRACE_SECONDS = 24 * 3600


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def rule_predicate(rule: str, value: int | None) -> str:
    if rule == "keep_all":
        return "1=0"
    if rule == "years_from_record":
        return f"record_date IS NOT NULL AND record_date < (CURRENT_DATE - INTERVAL '{int(value)} years')"
    if rule == "days_from_capture":
        return f"capture_date < (now() - INTERVAL '{int(value)} days')"
    if rule == "one_shot":
        days = int(value) if value is not None else 30
        return f"(fetch_method IN ('on_demand','user_supplied') AND capture_date < (now() - INTERVAL '{days} days'))"
    raise ValueError(f"unknown rule: {rule}")


def add_policy(
    con: duckdb.DuckDBPyConnection,
    scope: str,
    rule: str,
    value: int | None = None,
    scope_ref: str | None = None,
    armed: bool = True,
) -> str:
    pid = new_id("p")
    con.execute(
        "INSERT INTO policies (policy_id, scope, scope_ref, rule, value, armed) VALUES (?,?,?,?,?,?)",
        [pid, scope, scope_ref, rule, value, armed],
    )
    return pid


def list_policies(con: duckdb.DuckDBPyConnection) -> list[tuple]:
    return con.execute(
        "SELECT policy_id, scope, COALESCE(scope_ref,'-'), rule, COALESCE(value,-1), armed FROM policies ORDER BY scope, policy_id"
    ).fetchall()


def winning_policy(con: duckdb.DuckDBPyConnection) -> dict:
    rows = con.execute(
        "SELECT policy_id, scope, scope_ref, rule, value, armed FROM policies WHERE armed = TRUE"
    ).fetchall()
    best = None
    best_rank = 0
    for pid, scope, scope_ref, rule, value, armed in rows:
        rank = SCOPE_RANK.get(scope, 0)
        if rank > best_rank or (rank == best_rank and rule != "keep_all" and best and best["rule"] == "keep_all"):
            best = {"policy_id": pid, "scope": scope, "scope_ref": scope_ref, "rule": rule, "value": value}
            best_rank = rank
    if best is None:
        best = {"policy_id": "p-global-keep-all", "scope": "global", "scope_ref": None, "rule": "keep_all", "value": None}
    return best


def affected_predicate(con: duckdb.DuckDBPyConnection) -> tuple[str, list]:
    """DELETE-driving predicate for the armed policy, as (sql, params).

    scope_ref comes from free text in the Policies UI and the server binds to
    the LAN, so it is bound as a parameter — never spliced into the SQL.
    """
    pol = winning_policy(con)
    base = rule_predicate(pol["rule"], pol["value"])
    params: list = []
    if pol["scope"] == "source" and pol["scope_ref"]:
        base = "(source_id = ?) AND (" + base + ")"
        params.append(pol["scope_ref"])
    if pol["scope"] in ("search", "group") and pol["scope_ref"]:
        base = "(record_id IN (SELECT record_id FROM group_members WHERE group_id = ?)) AND (" + base + ")"
        params.append(pol["scope_ref"])
    return (
        f"({base}) AND keep_flag = FALSE AND record_id NOT IN (SELECT record_id FROM purge_marks)",
        params,
    )


def dry_run(con: duckdb.DuckDBPyConnection) -> dict:
    pred, params = affected_predicate(con)
    row = con.execute(
        f"SELECT COUNT(*), COALESCE(SUM(amount),0) FROM records WHERE {pred}", params
    ).fetchone()
    return {"policy": winning_policy(con), "records_to_remove": row[0], "amount_affected": float(row[1] or 0)}


def mark(con: duckdb.DuckDBPyConnection) -> int:
    pred, params = affected_predicate(con)
    pol = winning_policy(con)
    con.execute(
        "INSERT INTO purge_marks (record_id, policy_id, marked_at) "
        f"SELECT record_id, ?, now() FROM records WHERE {pred} "
        "ON CONFLICT (record_id) DO NOTHING",
        [pol["policy_id"]] + params,
    )
    return con.execute("SELECT COUNT(*) FROM purge_marks").fetchone()[0]


def unmark(con: duckdb.DuckDBPyConnection, policy_id: str | None = None) -> int:
    if policy_id:
        con.execute("DELETE FROM purge_marks WHERE policy_id = ?", [policy_id])
    else:
        con.execute("DELETE FROM purge_marks")
    return con.execute("SELECT COUNT(*) FROM purge_marks").fetchone()[0]


def purge(con: duckdb.DuckDBPyConnection, grace_seconds: int = DEFAULT_GRACE_SECONDS) -> int:
    con.execute(
        f"""
        DELETE FROM records WHERE record_id IN (
            SELECT record_id FROM purge_marks
            WHERE marked_at < now() - INTERVAL '{grace_seconds} seconds'
        )
        """
    )
    con.execute(
        """
        DELETE FROM entity_mentions WHERE record_id NOT IN (SELECT record_id FROM records)
        """
    )
    con.execute(
        f"""
        DELETE FROM purge_marks WHERE marked_at < now() - INTERVAL '{grace_seconds} seconds'
        """
    )
    return con.execute("SELECT COUNT(*) FROM purge_marks").fetchone()[0]


def set_keep_flag(con: duckdb.DuckDBPyConnection, record_id: str, keep: bool) -> None:
    con.execute("UPDATE records SET keep_flag = ? WHERE record_id = ?", [keep, record_id])


def seed_live_retention_policy(con: duckdb.DuckDBPyConnection, days: int = 30) -> str | None:
    """Idempotent: ensure a global armed one-shot policy exists for live (on_demand) fetches."""
    row = con.execute(
        "SELECT policy_id FROM policies WHERE scope='global' AND rule='one_shot'"
    ).fetchone()
    if row:
        return row[0]
    return add_policy(con, "global", "one_shot", value=days, scope_ref=None, armed=True)
