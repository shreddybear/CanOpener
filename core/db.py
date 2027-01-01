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
    changed (0 when already migrated).     Idempotent. The UPDATE over
    records (a primary-key change) is the slow part — a tens-of-seconds
    one-time cost on a large database.
    """
    if _migration_done(con, "briefing_rekey"):
        return 0
    con.execute("CREATE TEMP TABLE _bn_map AS " + _bn_map_sql())
    try:
        n_need = con.execute(
            "SELECT COUNT(*) FROM records r JOIN _bn_map x ON r.record_id = x.old_rid "
            "WHERE r.record_id <> x.new_rid"
        ).fetchone()[0]
        if not n_need:
            # nothing to rekey: record that this database was checked, so
            # later startups skip the one-time distinct scan of every record
            _mark_migrated(con, "briefing_rekey")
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


def _migration_done(con: duckdb.DuckDBPyConnection, name: str) -> bool:
    try:
        return con.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE name = ?", [name]
        ).fetchone()[0] > 0
    except duckdb.Error:
        return False


def _mark_migrated(con: duckdb.DuckDBPyConnection, name: str) -> None:
    # idempotent: the no-op path of a migration marks "checked, already in
    # the new shape" the same as the applied path does
    con.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(name VARCHAR PRIMARY KEY, applied_at TIMESTAMP WITH TIME ZONE DEFAULT now())"
    )
    with WRITE_LOCK:
        con.execute(
            "INSERT INTO schema_migrations (name) VALUES (?) "
            "ON CONFLICT (name) DO NOTHING",
            [name],
        )


def grants_amendments_fold_needed(con: duckdb.DuckDBPyConnection) -> bool:
    """Cheap pre-check (no writes): True when the one-time fold of grant
    amendment rows has not yet run on this database."""
    if _migration_done(con, "grants_amendments_fold"):
        return False
    # old shape: amendment chains with no history stored. New-shape data
    # (folded rows carry amendment_history) never matches, so a database
    # ingested after the change does not re-trigger the migration.
    try:
        return con.execute(
            "SELECT COUNT(*) FROM ("
            " SELECT source_ref FROM records WHERE source_id = 'grants' AND source_ref <> '' "
            " GROUP BY source_ref "
            " HAVING COUNT(*) > 1"
            "   AND COUNT(DISTINCT json_extract_string(extra, '$.amendment_number')) > 1"
            "   AND SUM(CASE WHEN json_extract_string(extra, '$.amendment_history') IS NOT NULL"
            "                THEN 1 ELSE 0 END) = 0"
            ")"
        ).fetchone()[0] > 0
    except duckdb.Error:
        return False


def migrate_grants_amendments(con: duckdb.DuckDBPyConnection, csv_dir: pathlib.Path) -> int:
    """R2-15 one-time migration: an amended grant agreement arrives in the
    source CSV as several rows (the original plus one row per amendment),
    each repeating the full agreement value, so totals counted the
    agreement once per version. Fold each (ref, agreement, recipient)
    group to its latest version, carrying the earlier versions in
    extra.amendment_history.

    The fold needs the recipient business number, which the old rows do
    not store, so the source's own CSV re-ingests the rows through the
    connector's folding logic. No-op when already applied (marker row) or
    when the CSV is not on disk (deferred, retried on a later startup).
    Returns the number of rows folded (0 when nothing changed).
    """
    if not grants_amendments_fold_needed(con):
        # nothing to fold: record that this database was checked, so later
        # startups skip the repeated scan of the grants rows
        _mark_migrated(con, "grants_amendments_fold")
        return 0
    csvs = list(csv_dir.glob("grants*.csv"))
    if not csvs:
        print("[migration] grants amendments: no local CSV, fold deferred", flush=True)
        return 0
    before = con.execute(
        "SELECT COUNT(*) FROM records WHERE source_id = 'grants'"
    ).fetchone()[0]
    from connectors.grants import GrantsConnector

    GrantsConnector(str(csv_dir)).ingest(con)
    after = con.execute(
        "SELECT COUNT(*) FROM records WHERE source_id = 'grants'"
    ).fetchone()[0]
    _mark_migrated(con, "grants_amendments_fold")
    return before - after


def contracts_amendments_fold_needed(con: duckdb.DuckDBPyConnection) -> bool:
    """Cheap pre-check (no writes): True when the one-time fold of contract
    amendment rows has not yet run on this database. The old shape keeps one
    row per (contract, amendment); the folded shape keeps one row per
    contract, so any reference number with more than one row is the old shape
    (new-shape data never matches)."""
    if _migration_done(con, "contracts_amendments_fold"):
        return False
    try:
        return con.execute(
            "SELECT COUNT(*) FROM ("
            " SELECT source_ref FROM records WHERE source_id = 'contracts' AND source_ref <> '' "
            " GROUP BY source_ref HAVING COUNT(*) > 1)"
        ).fetchone()[0] > 0
    except duckdb.Error:
        return False


def migrate_contracts_amendments(con: duckdb.DuckDBPyConnection, csv_dir: pathlib.Path) -> int:
    """R2-16 one-time migration: a contract arrives in the CanadaBuys files as
    one row per amendment (the original plus each amendment), so totals
    counted the contract once per version and summed the per-amendment
    deltas. Fold each reference number to its latest amendment, counting the
    contract's total value once and carrying the earlier amendments in
    extra.amendment_history.

    The fold needs the amendment number and date, which the old rows do not
    store (they only live in the row id's hash), so the source's own CSVs
    re-ingest the rows through the connector's folding logic. No-op when
    already applied (marker row) or when the CSVs are not on disk (deferred,
    retried on a later startup). Returns the number of rows folded.
    """
    if not contracts_amendments_fold_needed(con):
        # nothing to fold: record that this database was checked, so later
        # startups skip the repeated scan of the contract rows
        _mark_migrated(con, "contracts_amendments_fold")
        return 0
    if not list(csv_dir.glob("*contractHistory*.csv")):
        print("[migration] contracts: no local CSV, fold deferred", flush=True)
        return 0
    before = con.execute(
        "SELECT COUNT(*) FROM records WHERE source_id = 'contracts'"
    ).fetchone()[0]
    from connectors.contracts import ContractsConnector

    ContractsConnector(str(csv_dir)).ingest(con)
    after = con.execute(
        "SELECT COUNT(*) FROM records WHERE source_id = 'contracts'"
    ).fetchone()[0]
    _mark_migrated(con, "contracts_amendments_fold")
    return before - after


def ati_dedup_needed(con: duckdb.DuckDBPyConnection) -> bool:
    """Cheap pre-check (no writes): True when the one-time Access to
    Information de-duplication has not yet run. The old shape kept one row per
    disclosure, so the same request (number, year, month, department) could
    appear twice with whitespace variants; the deduped shape keeps one row
    per real request."""
    if _migration_done(con, "ati_dedup"):
        return False
    try:
        return con.execute(
            "SELECT COUNT(*) FROM ("
            " SELECT TRIM(COALESCE(source_ref, '')) r, "
            "        TRIM(COALESCE(json_extract_string(extra, '$.year'), '')) y, "
            "        TRIM(COALESCE(json_extract_string(extra, '$.month'), '')) m, "
            "        TRIM(COALESCE(json_extract_string(extra, '$.owner_org'), '')) o "
            " FROM records WHERE source_id = 'ati' "
            " GROUP BY r, y, m, o HAVING COUNT(*) > 1)"
        ).fetchone()[0] > 0
    except duckdb.Error:
        return False


def migrate_ati_dedup(con: duckdb.DuckDBPyConnection, csv_dir: pathlib.Path) -> int:
    """R2-16 one-time migration: the Access to Information source occasionally
    re-discloses the same request with whitespace variants in the department
    code, so the same request was kept twice. Re-ingest from the local CSV
    through the connector's de-duplication. No-op when already applied
    (marker row) or when the CSV is not on disk (deferred). Returns the number
    of rows removed.
    """
    if not ati_dedup_needed(con):
        # nothing to dedup: record that this database was checked, so later
        # startups skip the repeated scan of the ATI rows
        _mark_migrated(con, "ati_dedup")
        return 0
    if not (csv_dir / "ati-all.csv").exists() and not (csv_dir / "ati.csv").exists():
        print("[migration] ati: no local CSV, dedup deferred", flush=True)
        return 0
    before = con.execute("SELECT COUNT(*) FROM records WHERE source_id = 'ati'").fetchone()[0]
    from connectors.ati import AtiConnector

    AtiConnector(str(csv_dir)).ingest(con)
    after = con.execute("SELECT COUNT(*) FROM records WHERE source_id = 'ati'").fetchone()[0]
    _mark_migrated(con, "ati_dedup")
    return before - after


def committee_evidence_stub_fold_needed(con: duckdb.DuckDBPyConnection) -> bool:
    """Cheap pre-check (no writes): True when the one-time removal of redundant
    committee-evidence editions has not yet run. The old shape kept a metadata
    stub for a meeting even when a parseable XML transcript of the same meeting
    (committee + evidence number + session) was also ingested; the folded shape
    drops that stub, keeping the XML as the meeting's single record."""
    if _migration_done(con, "committee_evidence_stub_fold"):
        return False
    # the XML per-turn rows and the PDF/HTML stubs use different evidence
    # numbering in extra (transcript meeting number vs the file's EV number),
    # so they cannot be matched on database fields; the presence of any
    # stub is the old shape (a database ingested by the current connector
    # still has PDF-only stubs, so the re-ingest is idempotent for it).
    try:
        return con.execute(
            "SELECT COUNT(*) FROM records WHERE source_id = 'committee_evidence' "
            " AND json_extract_string(extra, '$.format') IN ('pdf','htm','popover','0')"
        ).fetchone()[0] > 0
    except duckdb.Error:
        return False


def migrate_committee_evidence_stub_fold(con: duckdb.DuckDBPyConnection, sources_dir: pathlib.Path) -> int:
    """R2-16 one-time migration: a committee meeting arrives in the Library of
    Parliament archive in several editions — the full XML transcript plus older
    PDF/HTML editions of the same meeting. The XML holds the complete record
    (one row per speaking turn), so the PDF/HTML stub for the same meeting is
    redundant and double-counts it. Re-ingest from the local files through the
    connector, which now skips a non-XML edition when the meeting has a
    parseable XML transcript. No-op when already applied (marker row) or when
    the files are not on disk (deferred). Returns the number of stubs removed.
    """
    if not committee_evidence_stub_fold_needed(con):
        # nothing to fold: record that this database was checked, so later
        # startups skip the repeated scan of the committee-evidence rows
        _mark_migrated(con, "committee_evidence_stub_fold")
        return 0
    ce_dir = sources_dir / "committee_evidence"
    if not ce_dir.is_dir() or not any(ce_dir.iterdir()):
        print("[migration] committee_evidence: no local files, fold deferred", flush=True)
        return 0
    before = con.execute(
        "SELECT COUNT(*) FROM records WHERE source_id = 'committee_evidence'"
    ).fetchone()[0]
    from connectors.committee_evidence import CommitteeEvidenceConnector

    CommitteeEvidenceConnector(str(ce_dir)).ingest(con)
    after = con.execute(
        "SELECT COUNT(*) FROM records WHERE source_id = 'committee_evidence'"
    ).fetchone()[0]
    _mark_migrated(con, "committee_evidence_stub_fold")
    return before - after


def elections_leadership_fold_needed(con: duckdb.DuckDBPyConnection) -> bool:
    """Cheap pre-check (no writes): True when the one-time fold of the
    per-leadership-contestant repeat rows has not yet run. The old shape
    carries the singular extra key leadership_contestant; the folded shape
    carries the leadership_contestants list, so a database ingested by the
    current connector does not re-trigger the migration."""
    if _migration_done(con, "elections_leadership_fold"):
        return False
    try:
        return con.execute(
            "SELECT COUNT(*) FROM records WHERE source_id = 'elections' "
            "AND json_extract_string(extra, '$.leadership_contestant') IS NOT NULL"
        ).fetchone()[0] > 0
    except duckdb.Error:
        return False


def migrate_elections_leadership(con: duckdb.DuckDBPyConnection, csv_dir: pathlib.Path) -> int:
    """R2-16 one-time migration: a contribution directed to a leadership
    contest arrives in the Elections Canada file once per leadership
    contestant (and on more than one return), so the leadership rows
    counted the same physical contribution several times. Re-ingest the
    source through the connector, which folds each repeat group to its
    first row in file order (the record id is unchanged) and carries the
    distinct contestants on the kept row. No-op when already applied
    (marker row) or when the CSV is not on disk (deferred, retried on a
    later startup). Returns the number of rows folded.
    """
    if not elections_leadership_fold_needed(con):
        # nothing to fold: record that this database was checked, so later
        # startups skip the repeated scan of the elections rows
        _mark_migrated(con, "elections_leadership_fold")
        return 0
    csv = csv_dir / "PoliticalFinance" / "od_cntrbtn_audt_e.csv"
    if not csv.exists():
        print("[migration] elections: no local CSV, leadership fold deferred", flush=True)
        return 0
    before = con.execute("SELECT COUNT(*) FROM records WHERE source_id = 'elections'").fetchone()[0]
    from connectors.elections import ElectionsConnector

    ElectionsConnector(str(csv_dir)).ingest(con)
    after = con.execute("SELECT COUNT(*) FROM records WHERE source_id = 'elections'").fetchone()[0]
    _mark_migrated(con, "elections_leadership_fold")
    return before - after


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
