from __future__ import annotations

"""Per-source prebuilt-piece install.

A piece is one source's share of the dataset — its `records`, its
`entity_mentions`, and its `sources` row — as a standalone compressed
.duckdb published alongside the app. The app downloads a piece, verifies its
checksum, decompresses it, and ingests it with an atomic per-source
wipe-and-redo, so an existing database (user state, other sources) is never
touched.

The piece metadata (file name, size, sha256, record counts) ships in
`pieces.json` next to this file; the bytes live on the public release.
"""

import hashlib
import json
import os
import pathlib
import time
import urllib.request

import duckdb
import zstandard as zstd

_HERE = pathlib.Path(__file__).parent
_MANIFEST = json.loads((_HERE / "pieces.json").read_text())

TAG = _MANIFEST["tag"]
REPO = _MANIFEST["repo"]
PIECES: dict[str, dict] = _MANIFEST["pieces"]

_CHUNK = 1 << 20


def piece_meta(source_id: str) -> dict:
    return PIECES[source_id]


def piece_url(source_id: str) -> str:
    override = os.environ.get("CANOPENER_PIECES_DIR", "").strip()
    if override:
        return "file://" + str(pathlib.Path(override) / PIECES[source_id]["file"])
    return f"https://github.com/{REPO}/releases/download/{TAG}/{PIECES[source_id]['file']}"


def _download(url: str, dst: pathlib.Path, h: hashlib.sha256, expected_size: int,
              progress=None) -> None:
    last: Exception | None = None
    tmp = dst.with_name(dst.name + ".tmp")
    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "CanOpener (piece install)"})
            done = 0
            with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
                while True:
                    chunk = r.read(_CHUNK)
                    if not chunk:
                        break
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, expected_size, f"downloading {dst.name}")
            tmp.rename(dst)
            return
        except Exception as e:
            last = e
            if tmp.exists():
                tmp.unlink()
            if attempt < 3:
                time.sleep(2.0 * attempt)
    raise last


def fetch_piece(source_id: str, cache_dir: pathlib.Path, progress=None) -> pathlib.Path:
    """Download (or reuse a cached) piece, verify its sha256, and decompress it.

    Returns the path to the unpacked .duckdb. `progress(done, total, message)`
    is called through the download.
    """
    return fetch_piece_meta(source_id, piece_url(source_id), PIECES[source_id], cache_dir, progress)


def fetch_piece_meta(source_id: str, url: str, meta: dict, cache_dir: pathlib.Path,
                     progress=None) -> pathlib.Path:
    """Download (or reuse a cached) piece from an explicit URL, verify the
    explicit sha256, and decompress it. Same contract as fetch_piece, but the
    file name, size and checksum come from `meta` instead of the bundled
    manifest — that is how a data-release update pulls a source's newer piece
    from the newer release. `meta` needs "file", "size" and "sha256".
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    zst = cache_dir / meta["file"]
    h = hashlib.sha256()
    if zst.exists() and zst.stat().st_size == meta["size"]:
        done = 0
        with open(zst, "rb") as f:
            while True:
                chunk = f.read(_CHUNK)
                if not chunk:
                    break
                done += len(chunk)
                h.update(chunk)
                if progress:
                    progress(done, meta["size"], f"hashing cached {source_id}")
    else:
        if zst.exists():
            zst.unlink()
        _download(url, zst, h, meta["size"], progress)
    if h.hexdigest() != meta["sha256"]:
        zst.unlink(missing_ok=True)
        raise RuntimeError(f"checksum mismatch for {source_id}: piece is not intact")
    raw = cache_dir / meta["file"][: -len(".zst")]
    stale = raw.with_name(raw.name + ".tmp")
    if raw.exists():
        if _piece_intact(raw):
            stale.unlink(missing_ok=True)
            return raw
        raw.unlink()  # partial/corrupt from a crashed decompress — redo it
    try:
        with open(zst, "rb") as fi, open(stale, "wb") as fo:
            zstd.ZstdDecompressor().copy_stream(fi, fo)
        stale.rename(raw)
    except BaseException:
        stale.unlink(missing_ok=True)
        raise
    return raw


def _piece_intact(raw: pathlib.Path) -> bool:
    """A .duckdb is only trusted when it opens and carries all three tables.

    Before the atomic rename, a decompress that died mid-write left a
    partial file at the final name; this is how that gets detected and
    re-done instead of ingested.
    """
    import duckdb

    try:
        c = duckdb.connect(str(raw), read_only=True)
    except Exception:
        return False
    try:
        tables = {r[0] for r in c.execute("SHOW TABLES").fetchall()}
        return {"records", "entity_mentions", "sources"} <= tables
    except Exception:
        return False
    finally:
        c.close()


# a rebuild of the entity_mentions indexes costs a full-table build no matter
# how much was touched, so only sources at or above this size pay for a
# per-source drop-and-rebuild; smaller ones keep the indexes and maintain
# them row-by-row (cheap at that size)
_INDEX_BULK_THRESHOLD = 100_000

# the wipe and the load run in this many hash-partitioned batches, so the
# caller can report live row counts during a single long piece instead of
# one giant unobservable transaction step
_INGEST_CHUNKS = 16


def ingest_piece(con, raw_path: pathlib.Path, source_id: str, manage_indexes: bool = True,
                 meta: dict | None = None, progress=None) -> int:
    """Atomically replace one source's data from an unpacked piece.

    Delete the source's existing records + mentions and load the piece's in a
    single transaction — a failed load rolls back and leaves the previous data
    exactly as it was. Big sources drop the entity_mentions indexes for the
    wipe and rebuild them at the end (maintaining them row-by-row through a
    million-row delete-then-insert is most of the cost of a reinstall);
    multi-source runs pass manage_indexes=False and handle the drop/rebuild
    once around the whole batch. The piece's sha256 is recorded on the source
    row so an unchanged piece is recognized and skipped on the next install.
    `meta` overrides the bundled manifest entry (record count, sha256) — pass
    it when ingesting a piece from a newer data release. `progress`, when
    given, is called as progress(stage, done, total) after every batch of the
    wipe and load (stage "clearing": old rows removed so far, total unknown;
    "loading": piece rows in so far, total = the piece's records + mentions;
    "rebuilding": the indexes rebuild is starting). Returns the source's
    record count after ingest.
    """
    meta = meta or PIECES[source_id]
    n_new = int(meta["records"])
    n_new_mentions = int(meta.get("mentions") or 0)
    load_total = n_new + n_new_mentions

    def _report(stage: str, done: int, total: int | None) -> None:
        if progress is not None:
            progress(stage, done, total)

    drop_idx = manage_indexes and n_new >= _INDEX_BULK_THRESHOLD
    # bound, not spliced: the path may carry quotes (user-chosen data dir)
    con.execute("ATTACH ? AS piece (READ_ONLY)", [str(raw_path)])
    try:
        con.execute("BEGIN TRANSACTION")
        try:
            if drop_idx:
                con.execute("DROP INDEX IF EXISTS idx_em_norm")
                con.execute("DROP INDEX IF EXISTS idx_em_record")
            # the old rows, listed once: every wipe batch joins a slice of
            # this, so the records table is scanned a single time
            con.execute("DROP TABLE IF EXISTS _wipe")
            con.execute(
                "CREATE TEMP TABLE _wipe AS "
                "SELECT record_id, row_number() OVER () AS rn "
                "FROM records WHERE source_id = ?",
                [source_id],
            )
            cleared = 0
            row = con.execute(
                "SELECT COUNT(*), MIN(rn), MAX(rn) FROM _wipe"
            ).fetchone()
            if row[0] > 0:
                span = max(1, (row[2] - row[1] + 1) // _INGEST_CHUNKS)
                for k in range(_INGEST_CHUNKS):
                    lo = row[1] + k * span
                    hi = row[2] if k == _INGEST_CHUNKS - 1 else lo + span - 1
                    cleared += con.execute(
                        "DELETE FROM entity_mentions em USING "
                        "(SELECT record_id FROM _wipe WHERE rn BETWEEN ? AND ?) d "
                        "WHERE em.record_id = d.record_id",
                        [lo, hi],
                    ).rowcount or 0
                    _report("clearing", cleared, None)
                for k in range(_INGEST_CHUNKS):
                    lo = row[1] + k * span
                    hi = row[2] if k == _INGEST_CHUNKS - 1 else lo + span - 1
                    cleared += con.execute(
                        "DELETE FROM records USING "
                        "(SELECT record_id FROM _wipe WHERE rn BETWEEN ? AND ?) d "
                        "WHERE records.record_id = d.record_id",
                        [lo, hi],
                    ).rowcount or 0
                    _report("clearing", cleared, None)
            con.execute("DROP TABLE IF EXISTS _wipe")
            loaded = 0
            for k in range(_INGEST_CHUNKS):
                loaded += con.execute(
                    "INSERT INTO records SELECT * FROM piece.records "
                    "WHERE mod(hash(record_id), ?) = ?",
                    [_INGEST_CHUNKS, k],
                ).rowcount or 0
                _report("loading", loaded, load_total)
            for k in range(_INGEST_CHUNKS):
                loaded += con.execute(
                    "INSERT INTO entity_mentions SELECT * FROM piece.entity_mentions "
                    "WHERE mod(hash(record_id), ?) = ?",
                    [_INGEST_CHUNKS, k],
                ).rowcount or 0
                _report("loading", loaded, load_total)
            con.execute(
                """
                INSERT INTO sources (source_id, display_name, source_class, live_url, mirror_url,
                                     license, tos_notes, records_total, last_ingest_at, status,
                                     install_method)
                SELECT source_id, display_name, source_class, live_url, mirror_url,
                       license, tos_notes, records_total, now(), 'active', 'prebuilt'
                FROM piece.sources
                ON CONFLICT (source_id) DO UPDATE SET
                  display_name = EXCLUDED.display_name,
                  source_class = EXCLUDED.source_class,
                  live_url = EXCLUDED.live_url,
                  mirror_url = EXCLUDED.mirror_url,
                  license = EXCLUDED.license,
                  tos_notes = EXCLUDED.tos_notes,
                  records_total = EXCLUDED.records_total,
                  last_ingest_at = EXCLUDED.last_ingest_at,
                  install_method = 'prebuilt'
                """
            )
            con.execute("UPDATE sources SET piece_sha256 = ? WHERE source_id = ?",
                        [meta["sha256"], source_id])
            if drop_idx:
                # rebuild after the inserts: a bulk build, no per-row
                # maintenance. Each build gets its own progress beat — a
                # full-table index build over tens of millions of mentions
                # runs for a minute or more and must not look frozen
                _report("rebuilding", load_total, load_total)
                con.execute("CREATE INDEX IF NOT EXISTS idx_em_norm ON entity_mentions(entity_norm)")
                _report("rebuilding", load_total, load_total)
                con.execute("CREATE INDEX IF NOT EXISTS idx_em_record ON entity_mentions(record_id)")
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        from . import db as dbmod

        # keep the entity-name index current from the piece's own mentions
        # (small diff, not a full re-scan — this runs once per piece)
        dbmod._ensure_entity_norms(con)
        con.execute(
            "INSERT INTO entity_norms "
            "SELECT DISTINCT em.entity_norm FROM piece.entity_mentions em "
            "WHERE em.entity_norm IS NOT NULL "
            "EXCEPT SELECT entity_norm FROM entity_norms"
        )
    finally:
        con.execute("DETACH piece")
        # flush the work behind this piece so no large .wal is left behind.
        # Best effort: a checkpoint cannot run while another write
        # transaction is active in-process (a concurrent fetch, a startup
        # migration); the data is committed either way, and the WAL flushes
        # at the next checkpoint or when the app closes
        try:
            con.execute("CHECKPOINT")
        except duckdb.TransactionException:
            pass
    return con.execute("SELECT COUNT(*) FROM records WHERE source_id = ?", [source_id]).fetchone()[0]
