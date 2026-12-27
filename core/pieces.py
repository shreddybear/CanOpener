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

import zstandard as zstd

_HERE = pathlib.Path(__file__).parent
_MANIFEST = json.loads((_HERE / "pieces.json").read_text())

TAG = _MANIFEST["tag"]
REPO = _MANIFEST["repo"]
PIECES: dict[str, dict] = _MANIFEST["pieces"]

_CHUNK = 1 << 20


def piece_ids() -> list[str]:
    return sorted(PIECES)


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
    meta = PIECES[source_id]
    cache_dir.mkdir(parents=True, exist_ok=True)
    zst = cache_dir / meta["file"]
    h = hashlib.sha256()
    if zst.exists() and zst.stat().st_size == meta["size"]:
        with open(zst, "rb") as f:
            while True:
                chunk = f.read(_CHUNK)
                if not chunk:
                    break
                h.update(chunk)
                if progress:
                    progress(len(chunk), meta["size"], f"hashing cached {source_id}")
    else:
        if zst.exists():
            zst.unlink()
        _download(piece_url(source_id), zst, h, meta["size"], progress)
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


def ingest_piece(con, raw_path: pathlib.Path, source_id: str) -> int:
    """Atomically replace one source's data from an unpacked piece.

    Delete the source's existing records + mentions and load the piece's in a
    single transaction — a failed load rolls back and leaves the previous data
    exactly as it was. Returns the source's record count after ingest.
    """
    # bound, not spliced: the path may carry quotes (user-chosen data dir)
    con.execute("ATTACH ? AS piece (READ_ONLY)", [str(raw_path)])
    try:
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute(
                "DELETE FROM entity_mentions WHERE record_id IN "
                "(SELECT record_id FROM records WHERE source_id = ?)",
                [source_id],
            )
            con.execute("DELETE FROM records WHERE source_id = ?", [source_id])
            con.execute("INSERT INTO records SELECT * FROM piece.records")
            con.execute("INSERT INTO entity_mentions SELECT * FROM piece.entity_mentions")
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
    return con.execute("SELECT COUNT(*) FROM records WHERE source_id = ?", [source_id]).fetchone()[0]
