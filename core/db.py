from __future__ import annotations

import os
import pathlib

import duckdb

DEFAULT_DB_REL = "data/canopener.duckdb"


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
    _ensure_entity_norms(con)
    for n in dict.fromkeys(norms):  # dedupe, keep order
        con.execute(
            "INSERT INTO entity_norms SELECT ? "
            "WHERE NOT EXISTS (SELECT 1 FROM entity_norms WHERE entity_norm = ?)",
            [n, n],
        )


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
