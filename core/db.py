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
