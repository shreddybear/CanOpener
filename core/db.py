from __future__ import annotations

import os
import pathlib
import threading

import duckdb

DEFAULT_DB_REL = "data/canopener.duckdb"

# R2-04: the one process-wide lock for database writes. Held only around
# writes, never across a network fetch or a data install; reads take no
# lock. Re-entrant, because a caller that already holds it invokes
# another writer (api_live -> seed -> add_policy, api_live ->
# add_entity_norms) and must not deadlock on itself while every other
# thread stays excluded.
WRITE_LOCK = threading.RLock()


def db_path(explicit: str | None = None) -> pathlib.Path:
    if explicit:
        return pathlib.Path(explicit)
    env = os.environ.get("CANOPENER_DB")
    if env:
        return pathlib.Path(env)
    root = pathlib.Path(__file__).resolve().parent.parent
    return root / DEFAULT_DB_REL


def open_db(path: str | None = None, create: bool = True) -> duckdb.DuckDBPyConnection:
    p = db_path(path)
    if create:
        p.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(p))
    if create:
        init_schema(con)
    return con


def init_schema(con: duckdb.DuckDBPyConnection) -> None:
    sql = (pathlib.Path(__file__).parent / "schema.sql").read_text()
    for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
        con.execute(stmt)
    ensure_default_policy(con)


def ensure_default_policy(con: duckdb.DuckDBPyConnection) -> None:
    n = con.execute("SELECT COUNT(*) FROM policies WHERE scope='global'").fetchone()[0]
    if n == 0:
        con.execute(
            "INSERT INTO policies (policy_id, scope, scope_ref, rule, value, armed) "
            "VALUES ('p-global-keep-all', 'global', NULL, 'keep_all', NULL, TRUE)"
        )


def entity_norms_count(con: duckdb.DuckDBPyConnection) -> int:
    """Row count of the entity_norms table; -1 if the table does not exist."""
    try:
        return con.execute("SELECT COUNT(*) FROM entity_norms").fetchone()[0]
    except duckdb.Error:
        return -1


def sync_entity_norms(con: duckdb.DuckDBPyConnection) -> int:
    """Keep entity_norms (distinct entity norms) current with entity_mentions.

    The search engine resolves entity names against this small table instead
    of the full mention table. Call after any path that inserts mentions
    (prebuilt piece, official fetch, live cache, update). Idempotent.
    """
    with WRITE_LOCK:
        _ensure_entity_norms(con)
        con.execute(
            "INSERT INTO entity_norms "
            "SELECT DISTINCT entity_norm FROM entity_mentions "
            "WHERE entity_norm IS NOT NULL "
            "EXCEPT SELECT entity_norm FROM entity_norms"
        )
        return con.execute("SELECT COUNT(*) FROM entity_norms").fetchone()[0]


def sync_entity_norms_for_source(con: duckdb.DuckDBPyConnection, source_id: str) -> int:
    """The source-scoped sync: only the norms this source just loaded.

    The ingest/update paths call this so each one keeps entity_norms
    current without re-scanning the whole mention table. Idempotent.
    """
    with WRITE_LOCK:
        _ensure_entity_norms(con)
        con.execute(
            """
            INSERT INTO entity_norms
            SELECT DISTINCT m.entity_norm
            FROM entity_mentions m
            JOIN records r ON r.record_id = m.record_id
            WHERE r.source_id = ? AND m.entity_norm IS NOT NULL
            EXCEPT SELECT entity_norm FROM entity_norms
            """,
            [source_id],
        )
        return con.execute("SELECT COUNT(*) FROM entity_norms").fetchone()[0]


def _ensure_entity_norms(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("CREATE TABLE IF NOT EXISTS entity_norms (entity_norm VARCHAR NOT NULL)")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_entity_norms ON entity_norms(entity_norm)")


def add_entity_norms(con: duckdb.DuckDBPyConnection, norms: list[str]) -> None:
    """Add a known set of norms (e.g. from a small live-cache insert) without
    re-scanning the mention table."""
    if not norms:
        return
    with WRITE_LOCK:
        _ensure_entity_norms(con)
        for n in dict.fromkeys(norms):  # dedupe, keep order
            con.execute(
                "INSERT INTO entity_norms SELECT ? "
                "WHERE NOT EXISTS (SELECT 1 FROM entity_norms WHERE entity_norm = ?)",
                [n, n],
            )


def _bn_map_sql() -> str:
    # must match the key the briefing_notes connector builds:
    # "briefing_notes|{ref}|{title}|{date}|{addressee}|{sector}|{owner_org}"
    # plus the connector's per-key duplicate counter — the first occurrence
    # of a key keeps it, later identical rows get |2, |3 (file order in the
    # connector; ROW_NUMBER over the old id keeps this map deterministic,
    # and which duplicate gets |2 does not matter, their content is the same)
    return (
        "WITH keyed AS ("
        " SELECT record_id AS old_rid, "
        "'briefing_notes|' || COALESCE(source_ref, '') || '|' || title || '|' || "
        "COALESCE(record_date::VARCHAR, '') || '|' || "
        "COALESCE(extra::JSON->>'addressee', '') || '|' || "
        "COALESCE(extra::JSON->>'originating_sector', '') || '|' || "
        "COALESCE(extra::JSON->>'owner_org', '') AS base_key"
        " FROM records WHERE source_id = 'briefing_notes'"
        "), numbered AS ("
        " SELECT old_rid, base_key,"
        "        ROW_NUMBER() OVER (PARTITION BY base_key ORDER BY old_rid) AS n"
        " FROM keyed"
        ")"
        "SELECT old_rid,"
        " 'rec-' || substr(sha256(CASE WHEN n = 1 THEN base_key"
        "        ELSE base_key || '|' || n END), 1, 24) AS new_rid"
        " FROM numbered"
    )


def _bn_rekey_count(con: duckdb.DuckDBPyConnection) -> int:
    """How many briefing note ids differ from their stable content id."""
    con.execute("CREATE TEMP TABLE _bn_map AS " + _bn_map_sql())
    try:
        return con.execute(
            "SELECT COUNT(*) FROM records r JOIN _bn_map x ON r.record_id = x.old_rid "
            "WHERE r.record_id <> x.new_rid"
        ).fetchone()[0]
    finally:
        con.execute("DROP TABLE IF EXISTS _bn_map")


def briefing_rekey_needed(con: duckdb.DuckDBPyConnection) -> bool:
    """Cheap pre-check (no writes): True when the one-time B19 rekey has not
    yet run on this database."""
    return _bn_rekey_count(con) > 0


def migrate_briefing_rekey(con: duckdb.DuckDBPyConnection) -> int:
    """B19 one-time migration: re-key briefing note ids from the old
    row-index scheme to the stable content scheme, carrying every reference
    (groups, watch hits, keep flags, purge marks, mentions) across.

    Identical notes (one content key) rekey to distinct ids: the first
    keeps the base key, the later ones get |2, |3 — same counter as the
    connector, so the map never collides. Returns the number of ids
    changed (0 when already migrated). Idempotent. The UPDATE over
    records (a primary-key change) is the slow part — a tens-of-seconds
    one-time cost on a large database.
    """
    con.execute("CREATE TEMP TABLE _bn_map AS " + _bn_map_sql())
    try:
        n_need = con.execute(
            "SELECT COUNT(*) FROM records r JOIN _bn_map x ON r.record_id = x.old_rid "
            "WHERE r.record_id <> x.new_rid"
        ).fetchone()[0]
        if not n_need:
            return 0
        con.execute("BEGIN TRANSACTION")
        try:
            for t in ("entity_mentions", "group_members", "watch_hits", "record_keeps", "purge_marks"):
                con.execute(
                    f"UPDATE {t} SET record_id = x.new_rid FROM _bn_map x "
                    "WHERE record_id = x.old_rid AND record_id <> x.new_rid"
                )
            con.execute(
                "UPDATE records SET record_id = x.new_rid FROM _bn_map x "
                "WHERE record_id = x.old_rid AND record_id <> x.new_rid"
            )
            con.execute("COMMIT")
            return n_need
        except Exception:
            con.execute("ROLLBACK")
            raise
    finally:
        con.execute("DROP TABLE IF EXISTS _bn_map")


def sources_summary(con: duckdb.DuckDBPyConnection) -> list[tuple]:
    return con.execute(
        """
        SELECT s.source_id, s.display_name, s.source_class,
               (SELECT COUNT(*) FROM records r WHERE r.source_id = s.source_id),
               s.last_ingest_at,
               (SELECT MIN(r.record_date) FROM records r WHERE r.source_id = s.source_id),
               (SELECT MAX(r.record_date) FROM records r WHERE r.source_id = s.source_id)
        FROM sources s ORDER BY s.source_id
        """
    ).fetchall()


def normalize_name(raw: str | None) -> str:
    if not raw or raw.strip().lower() in ("null", ""):
        return ""
    return " ".join(raw.strip().upper().split())
