from __future__ import annotations

"""Prebuilt-bundle install: download the release assets, verify the
checksum, decompress, and swap the database file in — with a progress
state the UI can poll.

The bundle is dataset-only (sources + records + entity_mentions). It never
carries user state (watchlists, saved searches, groups, policies), so the
server refuses to install it over a database that already has records.
"""

import hashlib
import os
import pathlib
import threading
import time
import urllib.request

import duckdb
import zstandard as zstd

REPO = "shreddybear/CanOpener"
BUNDLE_TAG = "data-2026-12-23"

# The 2.35 GB archive ships as two release assets (GitHub caps one asset
# at 2 GiB); concatenated they are the original file byte-for-byte.
PARTS = [
    f"canopener-{BUNDLE_TAG}.duckdb.zst.part1",
    f"canopener-{BUNDLE_TAG}.duckdb.zst.part2",
]
PART_SIZES = [2_000_000_000, 349_880_849]
TOTAL_SIZE = sum(PART_SIZES)
UNCOMPRESSED_SIZE = 6_920_351_744
BUNDLE_RECORDS = 13_082_836
BUNDLE_SOURCES = 25
EXPECTED_SHA256 = os.environ.get(
    "CANOPENER_BUNDLE_SHA256",
    "2517823ed8bf863bdae072ebf27d73d6307033b104391a4b86fd8487f8381c78",
)
RELEASE_URL = f"https://github.com/{REPO}/releases/tag/{BUNDLE_TAG}"

_CHUNK = 1 << 20

_PHASES = [
    ("downloading", 0.55),
    ("verifying", 0.02),
    ("decompressing", 0.40),
    ("installing", 0.03),
]


def parts_urls() -> list[str]:
    override = os.environ.get("CANOPENER_BUNDLE_PARTS", "").strip()
    if override:
        return ["file://" + p.strip() for p in override.split(",") if p.strip()]
    return [
        f"https://github.com/{REPO}/releases/download/{BUNDLE_TAG}/{name}"
        for name in PARTS
    ]


_JOB = {
    "state": "idle",
    "phase": None,
    "bytes_done": 0,
    "bytes_total": TOTAL_SIZE,
    "percent": 0,
    "message": "",
    "error": None,
    "records": None,
    "started_at": None,
    "finished_at": None,
}
_JLOCK = threading.Lock()
_THREAD: threading.Thread | None = None
_TLOCK = threading.Lock()


def _recompute_percent() -> None:
    names = [n for n, _ in _PHASES]
    if _JOB["state"] not in names:
        _JOB["percent"] = 100 if _JOB["state"] == "done" else 0
        return
    i = names.index(_JOB["state"])
    before = sum(w for _, w in _PHASES[:i])
    w = _PHASES[i][1]
    if _JOB["state"] in ("verifying", "installing"):
        frac = 1.0
    else:
        frac = min(1.0, _JOB["bytes_done"] / _JOB["bytes_total"]) if _JOB["bytes_total"] else 0.0
    _JOB["percent"] = round((before + frac * w) * 100)


def _set(**kw) -> None:
    with _JLOCK:
        _JOB.update(kw)
        if "phase" in kw and kw["phase"] is not None:
            _JOB["state"] = kw["phase"]
            _JOB["bytes_done"] = 0
        if "percent" not in kw:
            _recompute_percent()


def _bump(n: int) -> None:
    with _JLOCK:
        _JOB["bytes_done"] = min(_JOB["bytes_total"], _JOB["bytes_done"] + n)
        _recompute_percent()


def get_status() -> dict:
    with _JLOCK:
        return dict(_JOB)


def reset() -> None:
    with _JLOCK:
        _JOB.update(
            state="idle", phase=None, bytes_done=0, percent=0,
            message="", error=None, records=None, started_at=None, finished_at=None,
        )


class _SeqReader:
    def __init__(self, paths: list[pathlib.Path]) -> None:
        self._paths = list(paths)
        self._i = 0
        self._f = open(self._paths[0], "rb")

    def read(self, n: int) -> bytes:
        while True:
            data = self._f.read(n)
            if data:
                return data
            self._f.close()
            self._i += 1
            if self._i >= len(self._paths):
                return b""
            self._f = open(self._paths[self._i], "rb")

    def close(self) -> None:
        try:
            self._f.close()
        except Exception:
            pass


def _download(url: str, dst: pathlib.Path, h: hashlib.sha256) -> None:
    last: Exception | None = None
    tmp = dst.with_name(dst.name + ".tmp")
    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "CanOpener (bundle install)"})
            with urllib.request.urlopen(req, timeout=120) as r:
                with open(tmp, "wb") as f:
                    while True:
                        chunk = r.read(_CHUNK)
                        if not chunk:
                            break
                        f.write(chunk)
                        h.update(chunk)
                        _bump(len(chunk))
            tmp.rename(dst)
            return
        except Exception as e:
            last = e
            if tmp.exists():
                tmp.unlink()
            print(f"[bundle] download attempt {attempt} failed: {type(e).__name__}: {e}", flush=True)
            time.sleep(2.0 * attempt)
    raise last


def _run(db_path: str, on_replaced) -> None:
    p = pathlib.Path(db_path)
    cache = p.parent / "cache" / "bundle"
    new = p.with_name(p.name + ".new")
    try:
        cache.mkdir(parents=True, exist_ok=True)
        _set(phase="downloading", message="Downloading part 1 of 2…", started_at=time.time())
        parts: list[pathlib.Path] = []
        h = hashlib.sha256()
        for i, (url, name, size) in enumerate(zip(parts_urls(), PARTS, PART_SIZES)):
            dst = cache / name
            if dst.exists() and dst.stat().st_size == size:
                _set(message=f"Part {i + 1} already cached — hashing…")
                with open(dst, "rb") as f:
                    while True:
                        chunk = f.read(_CHUNK)
                        if not chunk:
                            break
                        h.update(chunk)
                        _bump(len(chunk))
            else:
                _set(message=f"Downloading part {i + 1} of 2 — {name}")
                _download(url, dst, h)
            parts.append(dst)
        _set(phase="verifying", message="Checking the checksum…")
        if h.hexdigest() != EXPECTED_SHA256:
            raise RuntimeError(
                f"checksum mismatch: got {h.hexdigest()[:16]}…, expected {EXPECTED_SHA256[:16]}…"
            )
        _set(phase="decompressing", message=f"Unpacking the database ({TOTAL_SIZE / 1e9:.2f} GB → {UNCOMPRESSED_SIZE / 1e9:.1f} GB)…")
        reader = zstd.ZstdDecompressor().stream_reader(_SeqReader(parts), closefd=False)
        written = 0
        try:
            with open(new, "wb") as out:
                while True:
                    chunk = reader.read(_CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
                    written += len(chunk)
                    _bump(len(chunk))
        finally:
            reader.close()
        if written != UNCOMPRESSED_SIZE:
            raise RuntimeError(f"unpacked size {written:,} != expected {UNCOMPRESSED_SIZE:,}")
        _set(phase="installing", message="Swapping in the new database…")
        if on_replaced:
            on_replaced()
        wal = p.with_name(p.name + ".wal")
        if wal.exists():
            wal.unlink()
        if p.exists():
            p.unlink()
        new.rename(p)
        con = duckdb.connect(str(p), read_only=True)
        try:
            n = con.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            ns = con.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        finally:
            con.close()
        _set(
            state="done", phase=None, percent=100, records=n,
            message=f"Installed — {ns} sources, {n:,} records", finished_at=time.time(),
        )
        print(f"[bundle] installed: {ns} sources, {n:,} records → {p}", flush=True)
    except Exception as e:
        try:
            new.unlink(missing_ok=True)
        except Exception:
            pass
        _set(state="error", phase=None, error=f"{type(e).__name__}: {e}", message="Install failed", finished_at=time.time())
        print(f"[bundle] install failed: {type(e).__name__}: {e}", flush=True)


def start_install(db_path: str, on_replaced=None) -> dict:
    global _THREAD
    with _TLOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return get_status()
        _THREAD = threading.Thread(target=_run, args=(db_path, on_replaced), daemon=True)
        _THREAD.start()
    return get_status()
