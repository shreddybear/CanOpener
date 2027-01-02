from __future__ import annotations

import atexit
import hashlib
import json
import pathlib
import threading
import time
from datetime import date, datetime

import duckdb
from flask import Flask, Response, g, jsonify, request, send_from_directory

from core import db as dbmod
from core import live as live_mod
from core import retention
from core import analysis
from core import narrative as narr_mod
from core import search
from core import setup as setup_mod
from core import pieces as pieces_mod
from core import update_check as updates_mod
from core import watch as watch_mod
from connectors import registry

LIVE_SECTIONS = list(live_mod.SECTIONS)

QUEUED_SOURCES = []

# A per-request database connection replaces the old shared connection plus
# global lock (S8). DuckDB connections are not thread-safe, but every
# connection opened in this process to the same file shares one database
# instance with MVCC — concurrent requests no longer queue behind each other,
# and the background threads (scheduler, warmup, installs) already run on
# their own connections to the same instance.
#
# The read-only endpoints cache their payloads against this counter, which is
# bumped on every change to the data (ingest, update, purge, live insert).
_DATA_VERSION = {"n": 0}
_DATA_VERSION_LOCK = threading.Lock()
_ROUTE_CACHE: dict = {}
_ROUTE_CACHE_LOCK = threading.Lock()


def bump_data_version() -> None:
    with _DATA_VERSION_LOCK:
        _DATA_VERSION["n"] += 1


def data_version() -> int:
    with _DATA_VERSION_LOCK:
        return _DATA_VERSION["n"]


def cached_route(key, compute):
    """Run compute() and remember the payload until the data version changes.
    If data changes while computing, the payload is thrown away (recomputed on
    the next request) rather than served stale."""
    v = data_version()
    with _ROUTE_CACHE_LOCK:
        hit = _ROUTE_CACHE.get(key)
        if hit and hit[0] == v:
            return hit[1]
    payload = compute()
    if data_version() == v:
        with _ROUTE_CACHE_LOCK:
            _ROUTE_CACHE[key] = (v, payload)
    return payload

# the servers that are serving this app (werkzeug objects, registered by the
# entry point via register_shutdown_hooks): stopping them is what lets the
# web interface shut the app down gracefully without a console or Ctrl-C
_SHUTDOWN_HOOKS: list = []

# window mode: the desktop window's destroy callback (pywebview Window.destroy).
# JS window.close() cannot close a WebView2 main window, so after the server
# stops the window must be destroyed from the Python side.
_WINDOW_CLOSE = {"fn": None}


def register_shutdown_hooks(servers: list) -> None:
    # alias the list, don't copy it: the entry point registers its servers
    # into this same list AFTER this call (the main server is created and
    # appended after the hook is registered)
    global _SHUTDOWN_HOOKS
    _SHUTDOWN_HOOKS = servers


def register_window_close(fn) -> None:
    global _WINDOW_CLOSE
    _WINDOW_CLOSE["fn"] = fn


# the anchor connection (R2-01): one connection held open from startup until
# shutdown. While it is held, every per-request duckdb.connect() shares the
# in-process database instance, so a request's connect is ~0.2 ms instead of
# re-opening the file (~20 ms). It also holds the file lock, so a second
# CanOpener process cannot open the database while this one is idle —
# app.py's second-instance check relies on that.
_ANCHOR = {"con": None, "registered": False}


def _close_anchor() -> None:
    con = _ANCHOR["con"]
    if con is not None:
        _ANCHOR["con"] = None
        try:
            con.close()
        except Exception:
            pass


def get_db(db_path: str):
    # the request's own connection (created once per request, closed in the
    # teardown); a plain connect — the schema is initialized at startup
    con = getattr(g, "con", None)
    if con is None or getattr(g, "db_path", None) != db_path:
        con = duckdb.connect(db_path)
        g.con = con
        g.db_path = db_path
    return con


def _query(con, sql, params=()):
    cur = con.execute(sql, list(params))
    rows = cur.fetchall()
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in rows]


def _one(con, sql, params=()):
    rows = _query(con, sql, params)
    return rows[0] if rows else None


def _ser(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def _norm(term: str) -> str:
    return " ".join(term.strip().upper().split())


def resolve_entity(con, name: str) -> list[str]:
    """Every norm that is the same entity as `name` under the active merges —
    the connected component of the merge graph, walked until nothing new is
    found, so chained merges (A->B, B->C) resolve fully and cycles terminate."""
    n = _norm(name)
    out = {n}
    frontier = {n}
    while frontier:
        ph = ",".join("?" * len(frontier))
        rows = _query(
            con,
            f"""
            SELECT source_entity, target_entity FROM merge_events
            WHERE reverted_at IS NULL
              AND (source_entity IN ({ph}) OR target_entity IN ({ph}))
            """,
            list(frontier) + list(frontier),
        )
        nxt = set()
        for r in rows:
            for side in (r["source_entity"], r["target_entity"]):
                if side not in out:
                    nxt.add(side)
        out |= nxt
        frontier = nxt
    return sorted(out)


def dsl_from_args(args, limit: int = 50) -> dict:
    def s(k):
        v = args.get(k)
        return v if v not in (None, "") else None

    out = {
        "q": s("q"),
        "entity": s("entity"),
        "source": s("source"),
        "ref": s("ref"),
        "order": s("order"),
        "date_from": s("date_from"),
        "date_to": s("date_to"),
        "group": s("group"),
        "party": s("party"),
        "speaker": s("speaker"),
        "limit": limit,
    }
    for k in ("min_amount", "max_amount"):
        v = s(k)
        if v is not None:
            try:
                out[k] = float(v)
            except ValueError:
                pass
    return out


SCHEDULE_INTERVALS = {
    "hourly": "50 minutes",
    "daily": "23 hours",
    "weekly": "6 days 23 hours",
}


def _run_due_searches(db_path: str) -> None:
    con = dbmod.open_db(db_path)
    try:
        due = con.execute(
            """
            SELECT search_id, name, dsl, schedule FROM saved_searches
            WHERE schedule IN ('hourly', 'daily', 'weekly')
              AND (last_run_at IS NULL
                   OR last_run_at < now() - CASE schedule
                       WHEN 'hourly' THEN INTERVAL '50 minutes'
                       WHEN 'daily' THEN INTERVAL '23 hours'
                       ELSE INTERVAL '6 days 23 hours' END)
            """
        ).fetchall()
        for sid, name, dsl, sched in due:
            d = json.loads(dsl) if dsl else {}
            where_sql, params = search.record_ids(con, d)
            n = con.execute(
                f"SELECT COUNT(*) FROM records r WHERE {where_sql}", params
            ).fetchone()[0]
            if not n:
                con.execute("UPDATE saved_searches SET last_run_at = now() WHERE search_id = ?", [sid])
                continue
            import uuid

            gid = "sched-" + uuid.uuid4().hex[:12]
            day = time.strftime("%Y-%m-%d")
            con.execute(
                "INSERT INTO groups (group_id, name, definition, is_preset) VALUES (?,?,?,FALSE)",
                [gid, f"{name} — scheduled {day}", json.dumps(d)],
            )
            con.execute(
                f"INSERT INTO group_members (group_id, record_id) "
                f"SELECT ?, r.record_id FROM records r WHERE {where_sql}",
                [gid] + list(params),
            )
            con.execute("UPDATE saved_searches SET last_run_at = now() WHERE search_id = ?", [sid])
            print(f"[scheduler] ran '{name}' ({sched}) — group of {n} records", flush=True)
    except Exception as e:
        print(f"[scheduler] {type(e).__name__}: {e}", flush=True)
    finally:
        con.close()


def _scheduler_loop(db_path: str) -> None:
    import time as _t

    while True:
        try:
            _run_due_searches(db_path)
        except Exception:
            pass
        _t.sleep(900)


def _seed_sources(db_path: str) -> None:
    con = dbmod.open_db(db_path)
    con.execute(
        """
        INSERT INTO sources (source_id, display_name, source_class, live_url, license, tos_notes, status)
        VALUES ('ati', 'Access to Information — completed requests (live portal)', 'B',
                'https://search.open.canada.ca/ati/', 'Access to Information Act records (Canada)',
                'Live lookups against the official ATI search portal; results are cached locally as on-demand fetches.', 'active')
        ON CONFLICT (source_id) DO UPDATE SET
          display_name = EXCLUDED.display_name,
          source_class = EXCLUDED.source_class,
          live_url = EXCLUDED.live_url
        """
    )
    con.execute(
        """
        INSERT INTO sources (source_id, display_name, source_class, live_url, license, tos_notes, status)
        VALUES ('corp', 'Federal corporate registry — Corporations Canada (live search)', 'B',
                'https://ised-isde.canada.ca/cc/lgcy/fdrlCrpSrch.html?lang=eng',
                'Corporations Canada public search (Government of Canada)',
                'Live lookups against the official federal corporate registry by corporate name, '
                'corporation number, or business number; results cached locally as on-demand fetches. '
                'Covers federal incorporations only (not provincial/territorial or financial institutions).', 'active')
        ON CONFLICT (source_id) DO UPDATE SET
          display_name = EXCLUDED.display_name,
          source_class = EXCLUDED.source_class,
          live_url = EXCLUDED.live_url
        """
    )
    for sec in ("grants", "travel", "contracts"):
        con.execute(
            "UPDATE sources SET source_class = 'A+B' WHERE source_id = ? AND source_class = 'A'",
            [sec],
        )
    con.close()


def _entity_norms_warmup(db_path: str) -> None:
    """Fill the entity_norms table in the background so the first entity
    search does not pay the one-time distinct scan. Searches still work
    while this runs (they fall back to the mention table until it lands)."""
    try:
        con = dbmod.open_db(db_path)
        try:
            if dbmod.entity_norms_count(con) in (0, -1):
                dbmod.sync_entity_norms(con)
        finally:
            con.close()
    except Exception:
        pass


def create_app(db_path: str) -> Flask:
    app = Flask(__name__, static_folder="static", static_url_path="")

    @app.teardown_appcontext
    def _close_request_connection(exc):
        con = getattr(g, "con", None)
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
            g.con = None

    con = dbmod.open_db(db_path)
    try:
        con.execute("ALTER TABLE saved_searches ADD COLUMN last_run_at TIMESTAMP WITH TIME ZONE")
    except Exception:
        pass
    try:
        con.execute("ALTER TABLE sources ADD COLUMN install_method VARCHAR")
    except Exception:
        pass
    try:
        con.execute("ALTER TABLE sources ADD COLUMN piece_sha256 VARCHAR")
    except Exception:
        pass
    try:
        con.execute("CREATE INDEX IF NOT EXISTS idx_group_members ON group_members(group_id, record_id)")
    except Exception:
        pass
    try:
        # S7: these ART indexes cost ~4x on bulk inserts (measured) and the
        # queries they were for run the same without them
        con.execute("DROP INDEX IF EXISTS idx_records_date")
        con.execute("DROP INDEX IF EXISTS idx_records_source")
    except Exception:
        pass
    try:
        # D2: the entities table was never written to or read from
        con.execute("DROP TABLE IF EXISTS entities")
    except Exception:
        pass
    try:
        con.execute("CREATE TABLE IF NOT EXISTS record_keeps (record_id VARCHAR PRIMARY KEY, kept_at TIMESTAMP WITH TIME ZONE DEFAULT now())")
    except Exception:
        pass
    try:
        # one-time migration: the keep flags used to be a column on records,
        # which a re-ingest wiped. Move any existing flags into the table.
        con.execute(
            "INSERT INTO record_keeps (record_id) "
            "SELECT record_id FROM records WHERE keep_flag = TRUE "
            "ON CONFLICT (record_id) DO NOTHING"
        )
    except Exception:
        pass
    try:
        # B19 one-time migration: re-key briefing note ids to the stable
        # content scheme (the old id embedded the CSV row index, so a
        # reordered re-ingest orphaned every reference to the notes). The
        # primary-key UPDATE makes this a tens-of-seconds one-time cost on a
        # large database — app.py shows the user a first-run notice before it
        # when briefing_rekey_needed() is true.
        n = dbmod.migrate_briefing_rekey(con)
        if n:
            print(f"[migration] briefing_notes: rekeyed {n} note ids to stable content keys", flush=True)
    except Exception as e:
        # a failed rekey must be visible, not swallowed: the database would
        # otherwise keep its old ids silently
        print(f"[migration] briefing_notes rekey failed: {type(e).__name__}: {e}", flush=True)
    try:
        # R2-15 one-time migration: fold grant amendment rows (each repeats
        # the full agreement value) into their latest version. Re-ingests
        # the source from its local CSV, so it is a minutes-scale one-time
        # cost when the CSV is present; a no-op once applied.
        n = dbmod.migrate_grants_amendments(
            con, pathlib.Path(db_path).parent / "sources" / "grants"
        )
        if n:
            print(f"[migration] grants: folded {n} amendment rows into their latest version", flush=True)
    except Exception as e:
        print(f"[migration] grants amendments failed: {type(e).__name__}: {e}", flush=True)
    try:
        # R2-16 one-time migration: fold contract amendment rows (each a
        # separate version of the same contract) into their latest version,
        # counting the contract's total value once. Re-ingests the source from
        # its local CSVs, so it is a one-time cost when the CSVs are present;
        # a no-op once applied.
        n = dbmod.migrate_contracts_amendments(
            con, pathlib.Path(db_path).parent / "sources" / "contracts"
        )
        if n:
            print(f"[migration] contracts: folded {n} amendment rows into their latest version", flush=True)
    except Exception as e:
        print(f"[migration] contracts amendments failed: {type(e).__name__}: {e}", flush=True)
    try:
        # R2-16 one-time migration: the Access to Information source re-
        # discloses some requests with whitespace variants; keep one row per
        # real request. Re-ingests from the local CSV; a no-op once applied.
        n = dbmod.migrate_ati_dedup(
            con, pathlib.Path(db_path).parent / "sources" / "ati"
        )
        if n:
            print(f"[migration] ati: removed {n} duplicate request rows", flush=True)
    except Exception as e:
        print(f"[migration] ati dedup failed: {type(e).__name__}: {e}", flush=True)
    try:
        # R2-16 one-time migration: a committee meeting arrives in several
        # editions (the full XML transcript plus older PDF/HTML editions of the
        # same meeting); the XML is the complete record, so the redundant
        # PDF/HTML stubs for a meeting that has an XML transcript are dropped.
        # Re-ingests from the local files; a no-op once applied.
        n = dbmod.migrate_committee_evidence_stub_fold(
            con, pathlib.Path(db_path).parent / "sources"
        )
        if n:
            print(f"[migration] committee_evidence: removed {n} redundant PDF/HTML editions", flush=True)
    except Exception as e:
        print(f"[migration] committee_evidence fold failed: {type(e).__name__}: {e}", flush=True)
    try:
        # R2-16 one-time migration: a contribution directed to a leadership
        # contest is reported once per leadership contestant, so the
        # leadership rows counted each physical contribution several times.
        # Re-ingests from the local CSV, folding each repeat group to its
        # first row (the distinct contestants are carried on the kept row);
        # a no-op once applied.
        n = dbmod.migrate_elections_leadership(
            con, pathlib.Path(db_path).parent / "sources" / "elections"
        )
        if n:
            print(f"[migration] elections: folded {n} per-leadership-contestant repeat rows", flush=True)
    except Exception as e:
        print(f"[migration] elections leadership fold failed: {type(e).__name__}: {e}", flush=True)
    # flush the startup migrations' catalog work now, while no other
    # connection is active: a pending .wal from the first run on a new
    # schema has been observed to block later checkpoints, and the install
    # that follows a first run must be able to checkpoint freely
    try:
        con.execute("CHECKPOINT")
    except Exception:
        pass
    # R2-01: keep this connection open for the life of the process (see
    # _ANCHOR). Closing it here is what used to leave the file unheld between
    # requests.
    if _ANCHOR["con"] is not None:
        _close_anchor()
    _ANCHOR["con"] = con
    if not _ANCHOR["registered"]:
        atexit.register(_close_anchor)
        _ANCHOR["registered"] = True
    _seed_sources(db_path)
    threading.Thread(target=_scheduler_loop, args=(db_path,), daemon=True).start()
    threading.Thread(target=_entity_norms_warmup, args=(db_path,), daemon=True).start()
    # one request to GitHub for the latest releases, in the background, so a
    # slow or absent network never delays the open (setting: on by default)
    if updates_mod.get_setting(db_path):
        threading.Thread(target=updates_mod.check, args=(db_path,), daemon=True).start()

    @app.route("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.route("/api/health")
    def health():
        con = get_db(db_path)
        total = _one(con, "SELECT COUNT(*) AS n FROM records")["n"]
        return {"ok": True, "records": total, "sources": len(registry.list_sources())}

    @app.route("/api/shutdown", methods=["POST"])
    def api_shutdown():
        # graceful stop from the web interface: the packaged app has no
        # console, so without this the only way to stop a --server run was
        # killing the process. Stop the listening servers; the process exits
        # when the entry point's serve loop returns (desktop window: closing
        # the window). The anchor connection (R2-01) is closed here so the
        # file lock is released the moment the app stops; request
        # connections close at teardown, background threads' at thread exit —
        # whichever runs last flushes the WAL. The UI tells us who is asking
        # (desktop window vs a browser tab) — logged here for diagnostics;
        # the window closes itself, a browser shows a plain farewell.
        d = request.get_json(silent=True) or {}
        mode = d.get("mode")
        who = "the desktop window" if mode == "window" else "a browser tab"
        print(f"[shutdown] requested from {who} — stopping the app", flush=True)
        for s in list(_SHUTDOWN_HOOKS):
            try:
                s.shutdown()
            except Exception as e:
                print(f"[shutdown] server stop: {type(e).__name__}: {e}", flush=True)
        _close_anchor()
        closer = _WINDOW_CLOSE["fn"]
        if closer is not None:
            # window mode: close the desktop window from the Python side —
            # the UI's own window.close() cannot close a WebView2 main window
            try:
                closer()
            except Exception as e:
                print(f"[shutdown] window close: {type(e).__name__}: {e}", flush=True)
        print("[shutdown] servers stopped, database closed — exiting", flush=True)
        return jsonify({"ok": True, "message": "shutting down", "mode": mode})

    @app.route("/api/sources")
    def api_sources():
        # cached until the data version bumps (one scan of records, the
        # live-fetched count folded in with FILTER instead of a second scan)
        payload = cached_route(
            ("sources",),
            lambda: _build_sources_payload(db_path),
        )
        return jsonify(payload)

    def _build_sources_payload(db_path_: str) -> dict:
        con = get_db(db_path_)
        rows = _query(
            con,
            """
            SELECT s.source_id,
                   ANY_VALUE(s.display_name) AS display_name,
                   ANY_VALUE(s.source_class) AS source_class,
                   ANY_VALUE(s.live_url) AS live_url,
                   ANY_VALUE(s.mirror_url) AS mirror_url,
                   ANY_VALUE(s.license) AS license,
                   ANY_VALUE(s.tos_notes) AS tos_notes,
                   ANY_VALUE(s.last_ingest_at) AS last_ingest_at,
                   ANY_VALUE(s.status) AS status,
                   COUNT(r.record_id) AS live_count,
                   COUNT(r.record_id) FILTER (WHERE r.fetch_method = 'on_demand') AS live_cached,
                   MIN(r.record_date) FILTER (WHERE r.record_date BETWEEN DATE '1950-01-01' AND CURRENT_DATE) AS min_date,
                   MAX(r.record_date) FILTER (WHERE r.record_date BETWEEN DATE '1950-01-01' AND CURRENT_DATE) AS max_date,
                   COUNT(r.record_id) FILTER (WHERE r.record_date IS NOT NULL AND (r.record_date < DATE '1950-01-01' OR r.record_date > CURRENT_DATE)) AS out_of_range
            FROM sources s
            LEFT JOIN records r ON r.source_id = s.source_id
            GROUP BY s.source_id
            ORDER BY s.source_id
            """,
        )
        for r in rows:
            for k in ("min_date", "max_date", "last_ingest_at"):
                r[k] = _ser(r[k])
        known = {s.SPEC.source_id: s.SPEC for s in registry.REGISTRY.values()}
        for r in rows:
            spec = known.get(r["source_id"])
            r["fetch_note"] = spec.tos_notes if spec else None
            r["live"] = r["source_id"] in LIVE_SECTIONS
            if r["source_id"] in LIVE_SECTIONS:
                r["live_home"] = live_mod.SECTIONS[r["source_id"]]["home"]
                r["live_name"] = live_mod.SECTIONS[r["source_id"]]["title"]
        from core import updates as updates_mod

        for r in rows:
            r["updatable"] = r["source_id"] in updates_mod.UPDATABLE
        return {"sources": rows, "queued": QUEUED_SOURCES}

    def wait_entity_norms(con, timeout: float = 60.0, poll: float = 2.0) -> bool:
        """Bounded wait for the background entity_norms build. Returns True
        when the small table has landed (fast entity searches from here on),
        False when the search should fall back to the mention table
        immediately (no data, or the build did not land in time — slower, but
        correct)."""
        import time

        deadline = time.monotonic() + timeout
        while True:
            ready = search.entity_norms_ready(con)
            present = ready or search._entity_mentions_present(con)
            if ready:
                return True
            if not present:
                return False  # nothing to wait for
            if time.monotonic() >= deadline:
                return False
            time.sleep(poll)

    def run_search_with_expansion(dsl: dict, limit: int) -> dict:
        con = get_db(db_path)
        ent = dsl.get("entity")
        if ent:
            related = resolve_entity(con, ent)
            if len(related) > 1:
                dsl["entity"] = ",".join(related)
        if dsl.get("entity"):
            # during the start-up window the norms table may still be
            # building; wait for it before searching (bounded, 60 s)
            wait_entity_norms(con)
        return search.run_search(con, dsl, limit=limit)

    @app.route("/api/search")
    def api_search():
        # 1000 so the search report (up to 1,000 results) can page everything
        # in one call
        limit = min(int(request.args.get("limit", 50)), 1000)
        res = run_search_with_expansion(dsl_from_args(request.args, limit), limit)
        con = get_db(db_path)
        install = dict(con.execute("SELECT source_id, install_method FROM sources").fetchall())
        for row in res["rows"]:
            row["record_date"] = _ser(row["record_date"])
            row["capture_date"] = _ser(row["capture_date"])
            row["amount"] = float(row["amount"]) if row.get("amount") is not None else None
            # provenance: prebuilt rows say which data release they came from
            row["data_tag"] = pieces_mod.TAG if install.get(row["source_id"]) == "prebuilt" else None
        return jsonify(res)

    @app.route("/api/record/<rid>")
    def api_record(rid):
        con = get_db(db_path)
        r = _one(con, "SELECT * FROM records WHERE record_id = ?", [rid])
        if not r:
            return jsonify({"error": "not found"}), 404
        for k in ("record_date", "capture_date", "snapshot_at"):
            r[k] = _ser(r[k])
        r["amount"] = float(r["amount"]) if r.get("amount") is not None else None
        try:
            r["extra"] = json.loads(r["extra"]) if r.get("extra") else {}
        except json.JSONDecodeError:
            r["extra"] = {}
        r["mentions"] = _query(
            con,
            "SELECT entity_norm, entity_raw, entity_type, role FROM entity_mentions WHERE record_id = ? ORDER BY role",
            [rid],
        )
        r["purged"] = bool(_one(con, "SELECT COUNT(*) AS n FROM purge_marks WHERE record_id = ?", [rid])["n"])
        # keep flag lives in record_keeps (survives re-ingest), not on the row
        r["keep_flag"] = retention.has_keep_flag(con, rid)
        # plain-language narrative, built only from this record's own facts
        # and verbatim text. Provider is pluggable (?provider=name) — an
        # LLM-assisted one would register itself and be selectable here.
        provider = (request.args.get("provider") or "").strip()
        r["narrative"] = narr_mod.narrative(r, r["mentions"], provider or None).as_dict()
        # the provenance Fetch line needs to know how this source got here:
        # a prebuilt record says so with its capture date and data release
        inst = _one(con, "SELECT install_method FROM sources WHERE source_id = ?", [r["source_id"]])
        r["install_method"] = inst["install_method"] if inst else None
        if r["install_method"] == "prebuilt":
            r["data_tag"] = pieces_mod.TAG
        return jsonify(r)

    @app.route("/api/live/<section>", methods=["POST"])
    def api_live(section):
        if section not in LIVE_SECTIONS:
            return jsonify({"error": f"no live search for '{section}'"}), 400
        d = request.get_json(force=True)
        if not d.get("consent"):
            return jsonify({"error": "consent required to fetch live"}), 400
        q = (d.get("query") or "").strip()
        if not q:
            return jsonify({"error": "query required"}), 400
        con = get_db(db_path)
        try:
            cards = live_mod.live_search(section, q)
        except Exception as e:
            return jsonify({"error": f"live fetch failed: {e}"}), 502
        # one critical section per request: parallel live searches must not
        # write the same records / norms / policies at the same time
        with dbmod.WRITE_LOCK:
            retention.seed_live_retention_policy(con)
            rows_out = []
            inserted = 0
            new_norms: set = set()
            started = con.execute("SELECT now()").fetchone()[0]
            for c in cards:
                rid = "live-" + section + "-" + hashlib.sha256(
                    (section + "|" + c["record_id"]).encode()
                ).hexdigest()[:20]
                exists = con.execute("SELECT 1 FROM records WHERE record_id = ?", [rid]).fetchone()
                if not exists:
                    con.execute(
                        """
                        INSERT INTO records
                        (record_id, source_id, source_ref, source_url, record_date, capture_date,
                         fetch_method, content_hash, title, amount, currency, keep_flag, extra)
                        VALUES (?,?,?,?,?, now(), 'on_demand', ?, ?, ?, 'CAD', FALSE, ?)
                        """,
                        [
                            rid,
                            section,
                            c["record_id"],
                            c["url"],
                            c["date"],
                            hashlib.sha256((section + "|" + c["record_id"] + "|" + c["title"]).encode()).hexdigest(),
                            c["title"] or "(untitled)",
                            c["amount"],
                            json.dumps(c["fields"]),
                        ],
                    )
                    for norm, raw, role in live_mod.entities_for(section, c):
                        new_norms.add(norm)
                        con.execute(
                            "INSERT INTO entity_mentions (record_id, entity_norm, entity_raw, entity_type, role) VALUES (?,?,?,?,?)",
                            [rid, norm, raw, "org" if role in ("supplier", "institution", "recipient", "program", "corporation") else "person", role],
                        )
                    inserted += 1
                rows_out.append(
                    {
                        "record_id": rid,
                        "source_id": section,
                        "title": c["title"],
                        "record_date": c["date"],
                        "amount": c["amount"],
                        "currency": "CAD",
                        "fetch_method": "on_demand",
                        "source_url": c["url"],
                        "entities": ", ".join(
                            f"{raw} [{role}]" for _, raw, role in live_mod.entities_for(section, c)
                        ),
                    }
                )
            if inserted:
                dbmod.add_entity_norms(con, sorted(new_norms))
                # the section that just grew, not 'ati' (which this once
                # updated no matter which portal the cards came from)
                con.execute(
                    "UPDATE sources SET records_total = (SELECT COUNT(*) FROM records WHERE source_id = ?) WHERE source_id = ?",
                    [section, section],
                )
                bump_data_version()
        watch_res = None
        try:
            watch_res = watch_mod.scan_all(con, since=str(started))
        except Exception as we:
            watch_res = {"error": str(we)}
        return jsonify(
            {
                "fetched": len(cards),
                "cached": inserted,
                "query": q,
                "section": section,
                "rows": rows_out,
                "watch_hits": watch_res.get("new_hits") if isinstance(watch_res, dict) else 0,
            }
        )

    @app.route("/api/update/<source_id>", methods=["POST"])
    def api_update(source_id):
        import pathlib

        from core import updates

        fn = updates.UPDATABLE.get(source_id)
        if not fn:
            return jsonify({"error": f"no update path for {source_id} (updatable: {', '.join(updates.UPDATABLE)})"}), 404
        con = get_db(db_path)
        base = pathlib.Path(db_path).parent / "cache"
        try:
            started = con.execute("SELECT now()").fetchone()[0]
            r = fn(base, con, print=lambda m: print(f"[update] {m}", flush=True))
            # real-time watch detection: any fresh record that hits an active watch
            try:
                wres = watch_mod.scan_all(con, since=str(started))
                if wres.get("new_hits"):
                    r["watch_hits"] = wres
            except Exception as we:
                r["watch_error"] = str(we)
            bump_data_version()
            # no large .wal left behind after an update — best effort: the
            # update is committed either way; if a checkpoint cannot run
            # right now (another write transaction is active in-process),
            # the WAL flushes at the next checkpoint or when the app closes
            try:
                con.execute("CHECKPOINT")
            except duckdb.TransactionException:
                print(f"[update] {source_id}: checkpoint deferred (another write in progress)", flush=True)
            return jsonify(r)
        except Exception as e:
            print(f"[update] {source_id} failed: {type(e).__name__}: {e}", flush=True)
            return jsonify({"error": f"{type(e).__name__}: {e}"}), 502

    @app.route("/api/entity/<path:norm>")
    def api_entity(norm):
        rec_limit = min(max(int(request.args.get("limit", 50)), 1), 500)
        con = get_db(db_path)
        q_norm = _norm(norm)
        norms = resolve_entity(con, q_norm)
        if len(norms) == 1 and not _one(con, "SELECT 1 FROM entity_mentions WHERE entity_norm = ? LIMIT 1", [norms[0]]):
            return jsonify({"error": "unknown entity"}), 404
        ph = ",".join("?" * len(norms))
        # distinct records first: a record that carries two matching mention
        # rows (two merged variants, or a duplicate mention) must count its
        # amount once, not once per row
        stats = _one(
            con,
            f"""
            WITH recs AS (
                SELECT DISTINCT r.record_id, r.source_id, r.amount, r.record_date
                FROM records r
                JOIN entity_mentions em ON em.record_id = r.record_id
                WHERE em.entity_norm IN ({ph})
            )
            SELECT COUNT(*) AS n,
                   COALESCE(SUM(amount), 0) AS amt,
                   MIN(record_date) AS dmin,
                   MAX(record_date) AS dmax,
                   string_agg(DISTINCT source_id, ', ') AS sources
            FROM recs
            """,
            norms,
        )
        variants = _query(
            con,
            f"SELECT entity_norm, MIN(entity_raw) AS entity_raw, COUNT(DISTINCT record_id) AS n FROM entity_mentions WHERE entity_norm IN ({ph}) GROUP BY entity_norm ORDER BY n DESC",
            norms,
        )
        merges = _query(
            con,
            f"SELECT merge_id, source_entity, target_entity, reverted_at FROM merge_events WHERE source_entity IN ({ph}) OR target_entity IN ({ph})",
            norms + norms,
        )
        for m in merges:
            m["reverted_at"] = _ser(m["reverted_at"])
        if stats["n"] <= 5000:
            co = _query(
                con,
                f"""
                SELECT em2.entity_norm, MIN(em2.entity_raw) AS entity_raw, COUNT(DISTINCT em2.record_id) AS n
                FROM entity_mentions em
                JOIN entity_mentions em2 ON em2.record_id = em.record_id
                WHERE em.entity_norm IN ({ph}) AND em2.entity_norm NOT IN ({ph})
                GROUP BY em2.entity_norm
                ORDER BY n DESC
                LIMIT 20
                """,
                norms + norms,
            )
        else:
            co = []
        # EXISTS keeps one row per record — a plain JOIN would list a record
        # once per matching mention (two merged variants, a duplicate)
        top_rows = _query(
            con,
            f"""
            SELECT r.record_id, r.source_id, r.title, r.record_date, r.amount, r.currency,
                   r.capture_date, r.fetch_method, r.source_url,
                    (SELECT string_agg(chip, ', ' ORDER BY chip)
                     FROM (SELECT em2.entity_raw || ' [' || COALESCE(em2.role, '') || ']' AS chip
                           FROM entity_mentions em2
                           WHERE em2.record_id = r.record_id
                           ORDER BY em2.entity_raw
                           LIMIT 8)) AS entities
            FROM records r
            WHERE EXISTS (SELECT 1 FROM entity_mentions em
                          WHERE em.record_id = r.record_id AND em.entity_norm IN ({ph}))
            ORDER BY r.record_date DESC NULLS LAST, r.record_id
            LIMIT ?
            """,
            norms + [rec_limit],
        )
        for row in top_rows:
            row["record_date"] = _ser(row["record_date"])
            row["capture_date"] = _ser(row["capture_date"])
            row["amount"] = float(row["amount"]) if row.get("amount") is not None else None
        return jsonify(
            {
                "name": q_norm,
                "norms": norms,
                "stats": {
                    "records": stats["n"],
                    "amount": float(stats["amt"] or 0),
                    "from": _ser(stats["dmin"]),
                    "to": _ser(stats["dmax"]),
                    "sources": stats["sources"],
                },
                "variants": variants,
                "merges": merges,
                "cooccurring": co,
                "records": top_rows,
            }
        )

    @app.route("/api/export")
    def api_export():
        limit = min(int(request.args.get("limit", 50000)), 200000)
        res = run_search_with_expansion(dsl_from_args(request.args, limit), limit)
        csv_text = search.to_csv(res)
        return Response(
            csv_text,
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=canopener-export.csv"},
        )

    @app.route("/api/policies", methods=["GET"])
    def api_policies():
        con = get_db(db_path)
        rows = _query(
            con,
            "SELECT policy_id, scope, scope_ref, rule, value, armed, created_at FROM policies ORDER BY created_at",
        )
        for r in rows:
            if isinstance(r.get("created_at"), datetime):
                r["created_at"] = r["created_at"].isoformat()
        return jsonify(rows)

    @app.route("/api/policies", methods=["POST"])
    def api_policies_add():
        d = request.get_json(force=True)
        con = get_db(db_path)
        scope = d.get("scope", "global")
        rule = d.get("rule", "keep_all")
        value = d.get("value")
        try:
            pid = retention.add_policy(
                con, scope, rule, value=int(value) if value else None,
                scope_ref=d.get("scope_ref"), armed=bool(d.get("armed", True)),
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"policy_id": pid})

    @app.route("/api/policies/<pid>", methods=["DELETE"])
    def api_policies_delete(pid):
        con = get_db(db_path)
        con.execute("DELETE FROM policies WHERE policy_id = ?", [pid])
        return jsonify({"ok": True})

    @app.route("/api/policies/<pid>/armed", methods=["POST"])
    def api_policies_arm(pid):
        d = request.get_json(force=True)
        con = get_db(db_path)
        con.execute("UPDATE policies SET armed = ? WHERE policy_id = ?", [bool(d.get("armed", True)), pid])
        return jsonify({"ok": True})

    @app.route("/api/retention/preview")
    def api_preview():
        con = get_db(db_path)
        pols = {
            p["policy_id"]: {"policy_id": p["policy_id"], "scope": p["scope"],
                             "scope_ref": p["scope_ref"], "rule": p["rule"], "value": p["value"]}
            for p in _query(con, "SELECT policy_id, scope, scope_ref, rule, value FROM policies WHERE armed = TRUE")
        }
        res = retention.dry_run(con)
        marks = _one(con, "SELECT COUNT(*) AS n FROM purge_marks")["n"]
        for pp in res["per_policy"]:
            pp.update(pols.get(pp["policy_id"]) or {})
        return {**res, "marks": marks}

    @app.route("/api/retention/mark", methods=["POST"])
    def api_mark():
        con = get_db(db_path)
        n = retention.mark(con)
        return {"marked_total": n}

    @app.route("/api/retention/unmark", methods=["POST"])
    def api_unmark():
        d = request.get_json(silent=True) or {}
        con = get_db(db_path)
        n = retention.unmark(con, d.get("policy_id"))
        return {"remaining_marks": n}

    @app.route("/api/retention/purge", methods=["POST"])
    def api_purge():
        d = request.get_json(silent=True) or {}
        grace = int(d.get("grace_seconds", retention.DEFAULT_GRACE_SECONDS))
        con = get_db(db_path)
        n = retention.purge(con, grace)
        bump_data_version()
        return {"remaining_marks": n}

    @app.route("/api/records/<rid>/keep", methods=["POST"])
    def api_keep(rid):
        d = request.get_json(force=True)
        con = get_db(db_path)
        retention.set_keep_flag(con, rid, bool(d.get("keep", True)))
        return {"ok": True}

    @app.route("/api/groups", methods=["GET"])
    def api_groups():
        con = get_db(db_path)
        rows = _query(
            con,
            """
            SELECT g.group_id, g.name, g.definition, g.is_preset, g.created_at,
                   (SELECT COUNT(*) FROM group_members m WHERE m.group_id = g.group_id) AS members
            FROM groups g ORDER BY g.created_at DESC
            """,
        )
        for r in rows:
            r["definition"] = json.loads(r["definition"]) if r.get("definition") else {}
            r["created_at"] = _ser(r["created_at"])
        return jsonify(rows)

    def create_group(name: str, dsl: dict, is_preset: bool) -> dict:
        con = get_db(db_path)
        gid = retention.new_id("grp")
        where_sql, params = search.record_ids(con, dsl)
        n = con.execute(
            f"SELECT COUNT(*) FROM records r WHERE {where_sql}", params
        ).fetchone()[0]
        con.execute(
            "INSERT INTO groups (group_id, name, definition, is_preset) VALUES (?,?,?,?)",
            [gid, name, json.dumps(dsl), is_preset],
        )
        if n:
            con.execute(
                f"INSERT INTO group_members (group_id, record_id) "
                f"SELECT ?, r.record_id FROM records r WHERE {where_sql}",
                [gid] + list(params),
            )
        return {"group_id": gid, "members": n}

    @app.route("/api/groups", methods=["POST"])
    def api_groups_add():
        d = request.get_json(force=True)
        name = (d.get("name") or "Untitled group").strip()
        dsl = d.get("dsl") or {}
        return jsonify(create_group(name, dsl, bool(d.get("is_preset", False))))

    @app.route("/api/groups/<gid>", methods=["DELETE"])
    def api_groups_delete(gid):
        con = get_db(db_path)
        con.execute("DELETE FROM group_members WHERE group_id = ?", [gid])
        con.execute("DELETE FROM groups WHERE group_id = ?", [gid])
        return {"ok": True}

    @app.route("/api/groups/<gid>/search")
    def api_group_search(gid):
        con = get_db(db_path)
        g = _one(con, "SELECT definition FROM groups WHERE group_id = ?", [gid])
        if not g:
            return jsonify({"error": "not found"}), 404
        limit = min(int(request.args.get("limit", 50)), 500)
        dsl = {**(json.loads(g["definition"]) if g["definition"] else {}), "group": gid, "limit": limit}
        res = search.run_search(con, dsl, limit=limit)
        for row in res["rows"]:
            row["record_date"] = _ser(row["record_date"])
            row["amount"] = float(row["amount"]) if row.get("amount") is not None else None
        return jsonify(res)

    @app.route("/api/presets/suggest", methods=["POST"])
    def api_presets():
        d = request.get_json(force=True)
        cur = d.get("dsl") or {}
        ents = d.get("entities") or []
        suggestions = []
        if cur.get("entity"):
            e = cur["entity"]
            suggestions.append({"name": f"{e} — everything, all sources", "dsl": {"entity": e}})
            if ents:
                suggestions.append({"name": f"{e} — only these records", "dsl": cur})
        if cur.get("source") and (cur.get("date_from") or cur.get("date_to")):
            sf, st = cur.get("date_from") or "…", cur.get("date_to") or "…"
            suggestions.append({"name": f"{cur['source']} between {sf} and {st}", "dsl": {k: cur[k] for k in ("source", "date_from", "date_to") if cur.get(k)}})
        if cur.get("min_amount"):
            suggestions.append({"name": f"High value — amount ≥ {cur['min_amount']:,.0f}", "dsl": {k: cur[k] for k in ("min_amount", "source", "q") if cur.get(k)}})
        if not suggestions:
            name = f"Search: {cur.get('q') or cur.get('entity') or 'all records'}"
            suggestions.append({"name": name, "dsl": {k: cur[k] for k in cur if cur.get(k) and k != "limit"}})
        return jsonify(suggestions)

    @app.route("/api/suggestions")
    def api_suggestions():
        # cached until the data version bumps
        return jsonify(cached_route(("suggestions",), lambda: _build_suggestions(db_path)))

    def _build_suggestions(db_path_: str) -> list:
        con = get_db(db_path_)
        out = []
        cross = _query(
            con,
            """
            SELECT em.entity_norm, MIN(em.entity_raw) AS raw,
                   COUNT(DISTINCT r.source_id) AS nsrc, COUNT(DISTINCT r.record_id) AS nrec
            FROM entity_mentions em
            JOIN records r ON r.record_id = em.record_id
            GROUP BY em.entity_norm
            HAVING COUNT(DISTINCT r.source_id) >= 2 AND COUNT(DISTINCT r.record_id) >= 5
            ORDER BY nsrc DESC, nrec DESC
            LIMIT 12
            """,
        )
        for r in cross:
            out.append(
                {
                    "kind": "cross-source",
                    "flag": "FLAG",
                    "label": f"{r['raw']} appears in {r['nsrc']} sources ({r['nrec']:,} records)",
                    "entity": r["entity_norm"],
                    "dsl": {"entity": r["entity_norm"]},
                }
            )
        hv = _query(
            con,
            """
            SELECT COUNT(*) AS n, MIN(record_date) AS dmin, MAX(record_date) AS dmax
            FROM records
            WHERE amount >= 500000 AND record_date >= (CURRENT_DATE - INTERVAL '90 days')
            """,
        )[0]
        if hv["n"]:
            out.append(
                {
                    "kind": "high-value",
                    "flag": "FLAG",
                    "label": f"{hv['n']:,} records ≥ $500k in the last 90 days ({hv['dmin']} → {hv['dmax']})",
                    "dsl": {"min_amount": 500000, "date_from": str(hv["dmin"])},
                }
            )
        sup = _query(
            con,
            """
            SELECT em.entity_norm, MIN(em.entity_raw) AS raw, SUM(r.amount) AS total, COUNT(DISTINCT r.record_id) AS n
            FROM entity_mentions em
            JOIN records r ON r.record_id = em.record_id
            WHERE r.source_id = 'contracts' AND em.role = 'supplier'
              AND r.record_date >= (CURRENT_DATE - INTERVAL '365 days')
            GROUP BY em.entity_norm
            ORDER BY total DESC
            LIMIT 5
            """,
        )
        for r in sup:
            if r["total"]:
                out.append(
                    {
                        "kind": "top-supplier",
                        "flag": "FLAG",
                        "label": f"{r['raw']} — ${r['total']:,.0f} in contracts over 12 months ({r['n']} records)",
                        "entity": r["entity_norm"],
                        "dsl": {"source": "contracts", "entity": r["entity_norm"]},
                    }
                )
        live_n = _one(con, "SELECT COUNT(*) AS n FROM records WHERE fetch_method = 'on_demand'")["n"]
        if live_n:
            out.append(
                {
                    "kind": "live-retention",
                    "flag": "RETENTION",
                    "label": f"{live_n:,} live-fetched records are cached — one-shot retention removes them 30 days after capture unless you flag them Keep",
                    "dsl": None,
                }
            )
        return out

    @app.route("/api/saved_searches", methods=["GET"])
    def api_saved():
        con = get_db(db_path)
        rows = _query(con, "SELECT search_id, name, dsl, schedule, last_run_at, created_at FROM saved_searches ORDER BY created_at DESC")
        for r in rows:
            r["dsl"] = json.loads(r["dsl"]) if r.get("dsl") else {}
            r["created_at"] = _ser(r["created_at"])
            r["last_run_at"] = _ser(r["last_run_at"])
        return jsonify(rows)

    @app.route("/api/saved_searches", methods=["POST"])
    def api_saved_add():
        d = request.get_json(force=True)
        con = get_db(db_path)
        sid = retention.new_id("ss")
        name = (d.get("name") or "Untitled search").strip()
        dsl = d.get("dsl") or {}
        con.execute(
            "INSERT INTO saved_searches (search_id, name, dsl, schedule) VALUES (?,?,?,?)",
            [sid, name, json.dumps({k: v for k, v in dsl.items() if v is not None and k != "limit"}), d.get("schedule", "never") or "never"],
        )
        return {"search_id": sid}

    @app.route("/api/saved_searches/<sid>", methods=["DELETE"])
    def api_saved_delete(sid):
        con = get_db(db_path)
        con.execute("DELETE FROM saved_searches WHERE search_id = ?", [sid])
        return {"ok": True}

    @app.route("/api/watch", methods=["GET"])
    def api_watch():
        con = get_db(db_path)
        return jsonify({"watches": watch_mod.list_watches(con), "hits": watch_mod.recent_hits(con, 100)})

    @app.route("/api/watch", methods=["POST"])
    def api_watch_add():
        d = request.get_json(force=True)
        name = (d.get("name") or "").strip()
        if not name:
            return jsonify({"error": "name required"}), 400
        con = get_db(db_path)
        w = watch_mod.add_watch(con, name, d.get("type", "keyword"), d.get("notes", ""))
        return jsonify(w)

    @app.route("/api/watch/<wid>", methods=["DELETE"])
    def api_watch_delete(wid):
        con = get_db(db_path)
        watch_mod.remove_watch(con, wid)
        return {"ok": True}

    @app.route("/api/watch/<wid>/active", methods=["POST"])
    def api_watch_active(wid):
        d = request.get_json(force=True) or {}
        con = get_db(db_path)
        watch_mod.set_active(con, wid, bool(d.get("active", True)))
        return {"ok": True}

    @app.route("/api/watch/scan", methods=["POST"])
    def api_watch_scan():
        d = request.get_json(silent=True) or {}
        since = d.get("since")  # ISO date; None = full scan
        con = get_db(db_path)
        res = watch_mod.scan_all(con, since=since)
        return jsonify(res)

    @app.route("/api/analysis")
    def api_analysis():
        lim = min(int(request.args.get("limit", 40) or 40), 200)
        try:
            # cached until the data version bumps (keyed by limit)
            payload = cached_route(
                ("analysis", lim),
                lambda: _build_analysis(db_path, lim),
            )
            return jsonify(payload)
        except Exception as e:
            return jsonify({"error": f"{type(e).__name__}: {e}"}), 500

    def _build_analysis(db_path_: str, lim: int) -> dict:
        con = get_db(db_path_)
        return {
            "lobbyist_donor_xref": analysis.lobbyist_donor_xref(con, lim),
            "duplicate_donors": analysis.duplicate_donors(con, lim),
            "name_variant_donors": analysis.name_variant_donors(con, lim),
            "anomalies": analysis.anomalies(con, lim),
        }

    @app.route("/api/entity_candidates")
    def api_candidates():
        q = (request.args.get("q") or "").strip()
        if not q:
            return jsonify([])
        tokens = _norm(q).split()
        last = tokens[-1]
        first = " ".join(tokens[:-1])
        exact = " ".join(tokens)
        con = get_db(db_path)
        # grouped by norm only: one entity can carry several raw spellings,
        # and a per-(norm, raw, type) group would split its record count and
        # source list across rows, of which only the first ever survives
        rows = _query(
            con,
            """
            SELECT em.entity_norm,
                   MIN(em.entity_raw) AS entity_raw,
                   MIN(em.entity_type) AS entity_type,
                   COUNT(DISTINCT em.record_id) AS n,
                   string_agg(DISTINCT r.source_id, ', ') AS sources
            FROM entity_mentions em
            JOIN records r ON r.record_id = em.record_id
            WHERE em.entity_norm = ?
               OR em.entity_norm ILIKE '%' || ?
               OR (? <> '' AND em.entity_norm ILIKE ? || ' %')
            GROUP BY em.entity_norm
            ORDER BY n DESC
            LIMIT 1500
            """,
            [exact, last, first, first],
        )

        def relates(a: str, b: str) -> bool:
            if not a or not b:
                return True
            a, b = a.upper(), b.upper()
            return a.startswith(b) or b.startswith(a)

        cands = []
        seen = set()
        for r in rows:
            if r["entity_norm"] in seen:
                continue
            parts = r["entity_norm"].split()
            c_last = parts[-1]
            c_first = " ".join(parts[:-1])
            rel = None
            if first and c_last == last and c_first == first:
                # must be tested first: the same-name case also satisfies the
                # "same last name" branch below (relates is reflexive)
                rel = "exact match"
            elif c_last == last and relates(c_first, first):
                rel = "same last name" if not first else "first-name match"
            elif first and c_first == first and relates(c_last, last):
                rel = "first-name abbreviation"
            if not rel:
                continue
            r["match"] = rel
            cands.append(r)
            seen.add(r["entity_norm"])
            if len(cands) >= 25:
                break
        if first:
            short = _query(
                con,
                """
                SELECT em.entity_norm,
                       MIN(em.entity_raw) AS entity_raw,
                       MIN(em.entity_type) AS entity_type,
                       COUNT(DISTINCT em.record_id) AS n,
                       string_agg(DISTINCT r.source_id, ', ') AS sources
                FROM entity_mentions em
                JOIN records r ON r.record_id = em.record_id
                WHERE em.entity_norm IN (?, ?)
                GROUP BY em.entity_norm
                """,
                [first + " " + last[0], first + " " + last[:2]],
            )
            for r in short:
                if r["entity_norm"] in seen:
                    continue
                r["match"] = "first-name abbreviation"
                cands.append(r)
                seen.add(r["entity_norm"])
        if cands and exact in {c["entity_norm"] for c in cands}:
            cands.sort(key=lambda c: (c["entity_norm"] != exact, -c["n"]))
        return jsonify(cands)

    @app.route("/api/merges")
    def api_merges():
        con = get_db(db_path)
        rows = _query(
            con,
            """
            SELECT m.*,
                   (SELECT COUNT(*) FROM records r JOIN entity_mentions em ON em.record_id = r.record_id WHERE em.entity_norm = m.source_entity) AS alias_hits,
                   (SELECT COUNT(*) FROM records r JOIN entity_mentions em ON em.record_id = r.record_id WHERE em.entity_norm = m.target_entity) AS target_hits
            FROM merge_events m
            ORDER BY m.created_at DESC
            """,
        )
        for r in rows:
            for k in ("created_at", "reverted_at"):
                r[k] = _ser(r[k])
        return jsonify(rows)

    @app.route("/api/entities/merge", methods=["POST"])
    def api_merge():
        d = request.get_json(force=True)
        src = _norm(d.get("source") or "")
        tgt = _norm(d.get("target") or "")
        if not src or not tgt or src == tgt:
            return jsonify({"error": "source and target must differ"}), 400
        con = get_db(db_path)
        mid = retention.new_id("mg")
        con.execute(
            "INSERT INTO merge_events (merge_id, target_entity, source_entity, reason, evidence) VALUES (?,?,?,?,?)",
            [mid, tgt, src, d.get("reason", "manual"), d.get("evidence", "")],
        )
        return {"merge_id": mid}

    @app.route("/api/entities/unmerge", methods=["POST"])
    def api_unmerge():
        d = request.get_json(force=True) or {}
        con = get_db(db_path)
        con.execute("UPDATE merge_events SET reverted_at = now() WHERE merge_id = ?", [d.get("merge_id")])
        return {"ok": True}


    # ---- Data screen (per-source mode: prebuilt / official / live) ----

    _DATA = {
        "state": "idle", "index": 0, "total": 0, "source": None, "phase": None,
        "percent": 0, "bytes_done": 0, "bytes_total": 0, "message": "",
        "done": [], "failed": [], "skipped": [], "records": 0,
        "started_at": None, "finished_at": None,
        # two-stage progress (0.7): per-stage lines + the bytes+rows bar
        "bytes_total_all": 0, "bytes_done_all": 0,
        "rows_total_all": 0, "rows_done_all": 0,
        "dl_index": 0, "dl_of": 0, "dl_source": None, "dl_rate": 0.0, "dl_eta": None,
        # "downloading" while a piece is transferring; "waiting" while the
        # downloader is blocked on the installer (the line says so instead
        # of going blank), dl_done_n = pieces fully downloaded so far
        "dl_state": None, "dl_done_n": 0,
        "ins_index": 0, "ins_of": 0, "ins_source": None, "ins_rate": 0.0, "ins_eta": None,
        # live row counts inside the current piece (clearing = old rows
        # removed so far; loading = piece rows in so far, of records+mentions)
        "ins_rows_done": 0, "ins_rows_total": 0, "ins_stage": None,
        "last_progress_at": None, "last_progress_source": None,
    }
    _DATA_FORCE = {"force": False}
    _DATA_LOCK = threading.RLock()
    _DATA_THREAD: dict[str, threading.Thread | None] = {"t": None}

    def _data_set(**kw) -> None:
        with _DATA_LOCK:
            _DATA.update(kw)
            if "phase" in kw and kw["phase"] is not None:
                _DATA["state"] = "running"
            t = _DATA["total"] or 1
            if _DATA["state"] == "done":
                frac = 1.0
            elif _DATA["state"] == "running":
                ph = _DATA["phase"]
                if ph == "downloading" and _DATA["bytes_total"]:
                    intra = 0.85 * (_DATA["bytes_done"] / _DATA["bytes_total"])
                elif ph in ("verifying", "ingesting"):
                    intra = 0.9
                elif ph == "fetching":
                    intra = 0.5
                elif ph == "finalizing":
                    # every piece is in; the carry-over / check / switch is
                    # the last stretch
                    intra = 0.97
                else:
                    intra = 0.0
                frac = min(1.0, (_DATA["index"] + intra) / t)
            else:
                frac = 0.0
            _DATA["percent"] = round(frac * 100)

    def _data_status() -> dict:
        with _DATA_LOCK:
            st = json.loads(json.dumps(_DATA))
            if st["state"] == "running" and st["last_progress_at"]:
                idle = time.time() - st["last_progress_at"]
                if st.get("ins_stage") == "rebuilding":
                    # the install line already says what it is doing and the
                    # UI shows how long — no "last update N s ago" for a step
                    # that describes itself
                    st["rebuilding_seconds"] = int(idle)
                elif idle >= 60:
                    # a stalled transfer (or anything that went quiet) runs a
                    # long time between reported events; past 60 s, say so
                    # instead of letting the bar look frozen
                    st["stalled"] = True
                    st["stall_seconds"] = int(idle)
                    st["stall_source"] = st["last_progress_source"]
            else:
                st["stalled"] = False
                st["rebuilding_seconds"] = None
            # the overall bar is half downloaded bytes + half loaded rows,
            # so a run with both stages running never looks idle
            if st.get("bytes_total_all") and st.get("rows_total_all"):
                if st["state"] == "done":
                    st["percent"] = 100  # a finished run is finished, gaps noted per source
                elif st["state"] == "running":
                    bf = min(1.0, st["bytes_done_all"] / st["bytes_total_all"])
                    rf = min(1.0, st["rows_done_all"] / st["rows_total_all"])
                    st["percent"] = round(100 * (0.5 * bf + 0.5 * rf))
        return st

    def _data_reset_progress(n_jobs: int) -> None:
        # caller holds _DATA_LOCK: a new run starts from a clean slate so
        # the previous run's stage lines never leak into this one
        _DATA.update(
            bytes_total_all=0, bytes_done_all=0, rows_total_all=0, rows_done_all=0,
            dl_index=0, dl_of=n_jobs, dl_source=None, dl_rate=0.0, dl_eta=None,
            dl_state=None, dl_done_n=0,
            ins_index=0, ins_of=n_jobs, ins_source=None, ins_rate=0.0, ins_eta=None,
            ins_rows_done=0, ins_rows_total=0, ins_stage=None,
            last_progress_at=time.time(), last_progress_source=None,
        )

    def _piece_progress(sid: str):
        # live progress for one piece's ingest: ingest_piece calls this after
        # every wipe/load batch, so the install line carries real rows, a
        # rate over the recent seconds, and the time left in this piece —
        # instead of a per-piece average that only updates when the piece ends
        samples: list[tuple[float, int]] = []  # (time, rows)
        stage_now = [None]

        def prog(stage, done, total):
            now = time.time()
            # the row counter restarts at each stage (clearing counts old
            # rows removed, loading counts piece rows in), so the window
            # starts fresh when the stage changes
            if stage != stage_now[0]:
                samples.clear()
                stage_now[0] = stage
            # rate over the recent ~5 s: the batches report at uneven
            # intervals, and a window as short as one gap floors at the
            # batch size and under-reports the real speed
            samples.append((now, done))
            while samples and now - samples[0][0] > 5.0:
                samples.pop(0)
            if len(samples) >= 2:
                wt, wb = samples[0]
                win_rate = max(0.0, (done - wb) / max(now - wt, 0.25))
            else:
                win_rate = 0.0
            kw = dict(ins_rows_done=done, ins_rows_total=total or 0,
                      ins_stage=stage, last_progress_at=now, last_progress_source=sid)
            if stage in ("clearing", "loading") and win_rate > 0:
                kw["ins_rate"] = win_rate
                # time left over the piece's remaining rows; the clearing
                # phase (old rows removed) has no known total
                kw["ins_eta"] = ((total - done) / win_rate) if (stage == "loading" and total) else None
            else:
                kw["ins_rate"] = 0.0
                kw["ins_eta"] = None
            _data_set(**kw)

        return prog

    def _data_install_log(line: str) -> None:
        # the packaged exe has no console: mirror every data-install step to
        # the console AND a log file in the data directory, so a run is
        # verifiable afterwards (bytes, URLs, outcomes — not just %)
        import datetime as _dt

        msg = f"[data-install {_dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {line}"
        print(msg, flush=True)
        try:
            with open(pathlib.Path(db_path).parent / "canopener-data-install.log", "a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except OSError:
            pass

    def _prebuilt_unchanged(con, sid: str, n_have: int) -> bool:
        # the installed source already carries exactly this release's piece —
        # same sha256 and the same record count — so reinstalling it would
        # delete and re-insert identical rows. Works even when the source
        # came in via another method, which is what makes a data-release
        # update touch only the pieces that actually changed.
        meta = pieces_mod.PIECES.get(sid)
        if not meta:
            return False
        row = _one(con, "SELECT piece_sha256 FROM sources WHERE source_id = ?", [sid])
        return bool(row and row["piece_sha256"] == meta["sha256"] and n_have == meta["records"])

    def _prebuilt_pipeline(sids: list[str], pieces_cache: pathlib.Path, con,
                           update: dict | None) -> None:
        # The install as two stages at once: one download worker fetches
        # pieces in order (sha256 verified, decompressed) and stays at most
        # two pieces ahead; one install worker loads the verified pieces one
        # at a time on the job connection. A failed download retries that
        # piece and records the failure without blocking the install stage.
        import queue as _queue
        import shutil as _shutil

        # smallest piece first: the small ones are downloaded (and installed)
        # within seconds while the big ones are still transferring, so the
        # install stage starts at once instead of waiting for the first
        # piece — which in source order is often the largest. Each piece is
        # an independent source, so the order changes nothing about the
        # result: per-source wipe/load, the batch-wide index drop/rebuild,
        # and the entity_norms merge are all order-independent.
        def _size_of(sid: str) -> int:
            meta = pieces_mod.PIECES.get(sid) or {}
            if update and sid in update["manifest"]:
                meta = update["manifest"][sid]
            return int(meta.get("size") or 0)

        sids = sorted(sids, key=_size_of)
        q: _queue.Queue = _queue.Queue(maxsize=2)
        db_dir = pathlib.Path(db_path)

        def _download_worker() -> None:
            of = len(sids)
            done_base = 0  # bytes of pieces fully downloaded
            dl_done = 0    # pieces fully downloaded (for the waiting line)
            with _DATA_LOCK:
                tot_bytes = _DATA["bytes_total_all"]
            for i, sid in enumerate(sids):
                url, meta = _piece_source(sid, update)
                m = meta or pieces_mod.PIECES[sid]
                _data_set(dl_index=i + 1, dl_of=of, dl_source=sid, dl_rate=0.0, dl_eta=None,
                          dl_state="downloading",
                          phase="downloading", bytes_done=0, bytes_total=int(m.get("size") or 0),
                          last_progress_at=time.time(), last_progress_source=sid,
                          message=f"Downloading {sid}…")
                # free disk before each download: the compressed piece, the
                # unpacked database, and the main database's growth, with
                # margin — the pieces and the database share this filesystem
                need = m["size"] * 3 + 2 * (1 << 30)
                try:
                    free = _shutil.disk_usage(db_dir).free
                except OSError as e:
                    free = -1
                    _data_install_log(f"{sid}: could not check free disk space ({e})")
                if free < 0 or free < need:
                    why = f"not enough free disk space ({free / 2**30:.1f} GB free, ~{need / 2**30:.1f} GB needed)"
                    with _DATA_LOCK:
                        failed = _DATA["failed"] + [{"id": sid, "error": why}]
                    _data_set(failed=failed, message=f"{sid}: skipped — {why}")
                    _data_install_log(f"{sid}: {why} — not downloading")
                    continue
                t0 = time.time()
                _last = {"t": 0.0}
                _dl_samples: list[tuple[float, int]] = []  # (time, bytes)

                def prog(done, total, msg, _sid=sid):
                    _data_set(bytes_done=done, bytes_total=total, phase="downloading",
                              message=f"Downloading {_sid} — {msg}",
                              bytes_done_all=done_base + done,
                              last_progress_at=time.time(), last_progress_source=_sid)
                    now = time.time()
                    # one console/log line per second of transfer: bytes, not %
                    if now - _last["t"] >= 1.0 or done >= total:
                        _last["t"] = now
                        rate = done / max(now - t0, 0.25)
                        _data_install_log(
                            f"{_sid}: {msg} — {done / 2**20:.1f} MB / {total / 2**20:.1f} MB"
                            f" @ {rate / 2**20:.1f} MB/s"
                        )
                    # rate over the recent ~5 s: progress comes per chunk,
                    # so a window as short as the chunk interval would floor
                    # at the chunk size and under-report the real speed
                    _dl_samples.append((now, done))
                    while _dl_samples and now - _dl_samples[0][0] > 5.0:
                        _dl_samples.pop(0)
                    if len(_dl_samples) >= 2:
                        wt, wb = _dl_samples[0]
                        win_rate = max(0.0, (done - wb) / max(now - wt, 0.25))
                    else:
                        win_rate = 0.0
                    if done >= total:
                        win_rate = done / max(now - t0, 0.25)
                    _data_set(
                        dl_rate=win_rate,
                        dl_eta=((max(0, tot_bytes - done_base - done) / win_rate) if win_rate > 0 else None),
                    )

                raw = None
                last_err: Exception | None = None
                # the inner _download already retries a flaky transfer 3x
                # with backoff; this outer retry re-runs the whole piece
                # (re-hash, re-fetch) once more before giving up on it
                for attempt in (1, 2):
                    try:
                        raw = pieces_mod.fetch_piece_meta(sid, url, m, pieces_cache / sid, progress=prog)
                        last_err = None
                        break
                    except Exception as e:
                        last_err = e
                        _data_install_log(f"{sid}: download attempt {attempt} failed — {type(e).__name__}: {e}")
                        if attempt < 2:
                            time.sleep(2.0 * attempt)
                if raw is None:
                    err = f"{type(last_err).__name__}: {last_err}"
                    with _DATA_LOCK:
                        failed = _DATA["failed"] + [{"id": sid, "error": err}]
                    _data_set(failed=failed, message=f"{sid} failed to download — continuing with the rest")
                    _data_install_log(f"{sid}: FAILED download after {time.time() - t0:.0f} s — {err}")
                    continue
                done_base += int(m.get("size") or 0)
                dl_done += 1
                _data_install_log(f"{sid}: piece ready in {time.time() - t0:.0f} s — queued for install")
                # put() blocks while the install worker is behind — say the
                # download line is waiting instead of keeping the finished
                # piece looking like it is still downloading
                _data_set(dl_state="waiting", dl_done_n=dl_done,
                          last_progress_at=time.time(), last_progress_source=sid)
                q.put((sid, raw, m))
            q.put(None)  # sentinel: every download attempt is finished
            # the download stage is done but the install stage may still be
            # working — the line says how many pieces are in, waiting for
            # install, instead of going blank
            _data_set(dl_state="waiting", dl_done_n=dl_done,
                      last_progress_at=time.time(), last_progress_source=None,
                      bytes_done_all=done_base)

        def _install_worker() -> None:
            of = len(sids)
            rows_done = 0
            n_done = 0
            while True:
                item = q.get()
                if item is None:
                    break
                sid, raw, m = item
                iprog = _piece_progress(sid)
                _data_set(index=n_done, source=sid, phase="ingesting",
                          ins_index=n_done + 1, ins_of=of, ins_source=sid,
                          ins_rate=0.0, ins_eta=None,
                          ins_rows_done=0, ins_rows_total=0, ins_stage=None,
                          rows_done_all=rows_done,
                          last_progress_at=time.time(), last_progress_source=sid,
                          message=f"Installing {sid} into the database…")
                t0 = time.time()
                try:
                    n = pieces_mod.ingest_piece(con, raw, sid, manage_indexes=False, meta=m, progress=iprog)
                    bump_data_version()
                    dt = max(time.time() - t0, 0.25)
                    rows_done += n
                    with _DATA_LOCK:
                        done = _DATA["done"] + [{"id": sid, "records": n}]
                        recs = _DATA["records"] + n
                    _data_set(done=done, records=recs, index=n_done + 1,
                              rows_done_all=rows_done,
                              ins_rate=0.0, ins_eta=None,
                              ins_rows_done=0, ins_rows_total=0, ins_stage=None,
                              last_progress_at=time.time(), last_progress_source=sid,
                              message=f"{sid}: {n:,} records installed")
                    _data_install_log(f"{sid}: done — {n:,} records installed in {dt:.0f} s")
                    n_done += 1
                    if q.qsize() == 0:
                        # nothing is queued yet: the worker is about to block
                        # on the queue, waiting for the download stage — don't
                        # keep showing the piece that just finished as if it
                        # were still being installed
                        _data_set(ins_index=0, ins_source=None, ins_eta=None,
                                  ins_rows_done=0, ins_rows_total=0, ins_stage=None,
                                  ins_rate=0.0)
                except Exception as e:
                    err = f"{type(e).__name__}: {e}"
                    with _DATA_LOCK:
                        failed = _DATA["failed"] + [{"id": sid, "error": err}]
                    _data_set(failed=failed, message=f"{sid} failed to install — continuing with the rest")
                    _data_install_log(f"{sid}: FAILED install after {time.time() - t0:.0f} s — {err}")

        dl = threading.Thread(target=_download_worker, daemon=True)
        ins = threading.Thread(target=_install_worker, daemon=True)
        dl.start()
        ins.start()
        ins.join()  # the install stage is done once the sentinel is consumed
        dl.join()   # the download stage blocks on a full queue until then
        _data_set(index=len(sids), source=None, message="All pieces installed")

    def _piece_source(sid: str, update: dict | None) -> tuple[str, dict | None]:
        # (url, manifest entry) for a prebuilt source — the bundled release's
        # piece, or the newer data release's when an update run is in flight
        if update and sid in update["manifest"]:
            meta = update["manifest"][sid]
            url = (
                f"https://github.com/{pieces_mod.REPO}/releases/download/"
                f"{update['tag']}/{meta['file']}"
            )
            return url, meta
        return pieces_mod.piece_url(sid), None

    # ---- wipe & replace: a reinstall builds a new database file ----
    #
    # Reinstalling over an existing install by deleting and re-inserting in
    # place is the slow path: every source's rows are deleted (deletion
    # vectors) and re-inserted next to the old ones, the file bloats, and the
    # final single-threaded index rebuild + whole-file checkpoint runs for a
    # long time (on Windows: one core, ~5k rows/s, then 75+ minutes of
    # low-CPU disk activity). Instead, a reinstall builds a brand-new file
    # beside the current one with the same bulk path a fresh install uses,
    # carries the user's own things over, checks every piece, and only then
    # swaps the files. Until the swap the old data stays usable; if anything
    # fails, the old file is kept and the new one removed.
    #
    # The user's own things are the tables every user action writes to (the
    # write endpoints in this module + core/watch.py, core/retention.py,
    # core/db.py): saved searches, groups and their members, the watchlist
    # and its hits, keep-forever flags, purge marks, entity merges, and
    # retention policies — plus the per-database migration markers. Records
    # and entity mentions of sources NOT in the prebuilt set (official
    # installs and the live-search cache, fetch_method='on_demand') carry
    # over too; the prebuilt sources' rows come from the pieces themselves.
    # entity_norms is derived, so it is rebuilt from the new file's mentions
    # instead of carried over.

    _REPLACE_CARRY = (
        "saved_searches", "groups", "group_members", "watchlist", "watch_hits",
        "record_keeps", "purge_marks", "merge_events", "policies",
        "schema_migrations",
    )
    _ONE_SHOT_MIGRATIONS = (
        "briefing_rekey", "grants_amendments_fold", "contracts_amendments_fold",
        "ati_dedup", "committee_evidence_stub_fold", "elections_leadership_fold",
    )

    def _replace_finalize(message: str, error: str | None = None) -> None:
        # the run's terminal state, from the replace path (the old path sets
        # its own in _data_job)
        with _DATA_LOCK:
            n_done, n_failed, n_recs = (
                len(_DATA["done"]), len(_DATA["failed"]), _DATA["records"]
            )
        if error is None:
            _data_install_log(f"finished — {n_done} installed, {n_failed} failed, {n_recs:,} records (wipe & replace)")
            _data_set(state="done", phase=None, message=message, finished_at=time.time())
        else:
            _data_install_log(f"finished (failed) — {n_done} installed, {n_failed} failed, {n_recs:,} records (wipe & replace): {error}")
            _data_set(state="error", phase=None, error=error, message=f"Reinstall stopped — {error}", finished_at=time.time())

    def _replace_db_pipeline(sids: list[str], pieces_cache: pathlib.Path,
                             update: dict | None) -> None:
        import shutil as _shutil

        main_path = pathlib.Path(db_path)
        new_path = main_path.with_name(main_path.name + ".new")
        old_bak = main_path.with_name(main_path.name + ".old")

        def _meta_of(sid: str) -> dict:
            if update and sid in update["manifest"]:
                return update["manifest"][sid]
            return pieces_mod.PIECES.get(sid) or {}

        def _abort(message: str) -> None:
            # anything failed: keep the current database, remove the new one
            # (and its WAL)
            try:
                new_path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                new_path.with_name(new_path.name + ".wal").unlink(missing_ok=True)
            except OSError:
                pass
            _replace_finalize("", error=message)

        def _progress(message: str) -> None:
            # each finalizing step says what it is doing, so the line never
            # goes quiet between the last piece and the switch (the pipeline
            # already set the index to the last piece)
            _data_set(phase="finalizing", message=message,
                      last_progress_at=time.time(), last_progress_source=None)
            _data_install_log(f"reinstall: {message}")

        # free disk: the old file stays usable until the switch, the new one
        # grows to about the same size, plus the largest piece compressed and
        # unpacked and margin — everything on this one filesystem
        try:
            old_size = main_path.stat().st_size
            free = _shutil.disk_usage(main_path.parent).free
        except OSError as e:
            _abort(f"could not check free disk space ({e})")
            return
        max_piece = max(int(_meta_of(s).get("size") or 0) for s in sids)
        need = old_size * 2 + max_piece * 3 + 2 * (1 << 30)
        if free < need:
            _abort(
                f"not enough free space to build the new database ({free / 2**30:.1f} GB free, "
                f"about {need / 2**30:.0f} GB needed): the current database "
                f"({old_size / 2**30:.1f} GB) stays usable until the switch, the new one is "
                "about the same size, plus the largest piece and margin. Free up space and try again."
            )
            return

        # a crashed earlier run may have left half-built files behind; this
        # run's naming is ours by convention, so they are safe to clear
        new_path.unlink(missing_ok=True)
        old_bak.unlink(missing_ok=True)

        _data_set(phase="starting",
                  message=f"Building a fresh database beside the current one ({len(sids)} pieces) — your data stays usable until the switch…",
                  last_progress_at=time.time(), last_progress_source=None)
        _data_install_log("reinstall: wiping and replacing — a new database is built beside the current one; the switch happens only when every piece is in and checked")
        con = None
        released_anchor = False
        swapped = False
        try:
            con = dbmod.open_db(str(new_path))
            # create_app adds this column at startup; the new file is opened
            # directly, so it needs it before ingest_piece records shas
            try:
                con.execute("ALTER TABLE sources ADD COLUMN piece_sha256 VARCHAR")
            except Exception:
                pass
            con.execute("DROP INDEX IF EXISTS idx_em_norm")
            con.execute("DROP INDEX IF EXISTS idx_em_record")
            _data_install_log("reinstall: entity_mentions indexes dropped for the run")
            _prebuilt_pipeline(sids, pieces_cache, con, update)
            with _DATA_LOCK:
                bad = [f["id"] for f in _DATA["failed"]]
            if bad:
                raise RuntimeError(f"{', '.join(bad)} did not install cleanly")
            _progress("Rebuilding the entity indexes…")
            _data_set(ins_stage="rebuilding", ins_rows_done=0, ins_rows_total=0,
                      ins_index=len(sids), ins_source=None, ins_rate=0.0, ins_eta=None)
            con.execute("CREATE INDEX IF NOT EXISTS idx_em_norm ON entity_mentions(entity_norm)")
            _data_set(last_progress_at=time.time())
            con.execute("CREATE INDEX IF NOT EXISTS idx_em_record ON entity_mentions(record_id)")
            _data_install_log("reinstall: entity_mentions indexes rebuilt")
            # verified now, while every row in the file is a piece row: the
            # carry below adds the user's rows on top of them
            problems: list[str] = []
            recs = dict(con.execute("SELECT source_id, COUNT(*) FROM records GROUP BY source_id").fetchall())
            men = dict(con.execute(
                "SELECT r.source_id, COUNT(*) FROM entity_mentions em "
                "JOIN records r ON r.record_id = em.record_id GROUP BY r.source_id"
            ).fetchall())
            for sid in sids:
                m = _meta_of(sid)
                if recs.get(sid, 0) != m["records"]:
                    problems.append(f"{sid}: {recs.get(sid, 0):,} records, expected {m['records']:,}")
                if men.get(sid, 0) != m["mentions"]:
                    problems.append(f"{sid}: {men.get(sid, 0):,} mentions, expected {m['mentions']:,}")
            if problems:
                raise RuntimeError("new database does not match the pieces: " + "; ".join(problems[:4]))
            _data_install_log("reinstall: every piece matches the manifest (records + mentions per source)")
            # the carry-over reads the current database while the new file is
            # attached to it, so the new file's own connection must be closed
            # first (an attached file cannot be opened twice in one process)
            con.close()
            con = None
            _progress("Carrying over saved searches, groups, watch lists, flags and non-prebuilt data…")
            con_old = dbmod.open_db(db_path)
            old_counts: dict[str, int | None] = {}
            try:
                for t in _REPLACE_CARRY:
                    try:
                        old_counts[t] = con_old.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    except duckdb.Error:
                        old_counts[t] = None  # the old database predates this table
                con_old.execute("ATTACH ? AS newdb", [str(new_path)])
                # schema_migrations is created on demand by the one-time
                # migrations; make sure the new file has it before the carry
                con_old.execute(
                    "CREATE TABLE IF NOT EXISTS newdb.schema_migrations "
                    "(name VARCHAR PRIMARY KEY, applied_at TIMESTAMP WITH TIME ZONE DEFAULT now())"
                )
                # the new file auto-created its own default global policy
                # (p-global-keep-all); the current database's global policy is
                # the user's actual retention setting and must be the only one.
                # Drop the default so the carry below inserts the old one cleanly
                # (if the old one is the same default it is simply re-inserted).
                con_old.execute("DELETE FROM newdb.policies WHERE scope = 'global'")
                ph = ",".join("?" * len(sids))
                # how many rows the carry will move, and how many of those
                # duplicate a piece row (same record fetched live and shipped
                # in the piece) — counted now, while newdb holds piece rows only
                old_carry = con_old.execute(
                    f"SELECT COUNT(*) FROM records WHERE fetch_method = 'on_demand' OR source_id NOT IN ({ph})",
                    list(sids),
                ).fetchone()[0]
                old_collided = con_old.execute(
                    f"SELECT COUNT(*) FROM records r "
                    f"WHERE (fetch_method = 'on_demand' OR source_id NOT IN ({ph})) "
                    f"AND record_id IN (SELECT record_id FROM newdb.records)",
                    list(sids),
                ).fetchone()[0]
                for t in _REPLACE_CARRY:
                    if old_counts[t] is None:
                        continue
                    # explicit column list: the two files may carry the same
                    # table with columns added at different times
                    new_cols = [r[0] for r in con_old.execute(f'DESCRIBE newdb."{t}"').fetchall()]
                    old_cols = {r[0] for r in con_old.execute(f'DESCRIBE "{t}"').fetchall()}
                    cols = [c for c in new_cols if c in old_cols]
                    lst = ", ".join(f'"{c}"' for c in cols)
                    # where the target table has a primary key or unique
                    # constraint (policies: the new file carries its own
                    # default row), the old database's row wins; group_members
                    # has no constraint — its target is empty either way
                    crows = con_old.execute(
                        "SELECT constraint_column_names FROM duckdb_constraints() "
                        "WHERE database_name = 'newdb' AND table_name = ? "
                        "AND constraint_type IN ('PRIMARY KEY', 'UNIQUE')",
                        [t]).fetchall()
                    if crows:
                        pk_cols = set(crows[0][0])
                        setlist = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c not in pk_cols)
                        conflict = f" ON CONFLICT DO UPDATE SET {setlist}" if setlist else " ON CONFLICT DO NOTHING"
                    else:
                        conflict = ""
                    con_old.execute(
                        f'INSERT INTO newdb."{t}" ({lst}) SELECT {lst} FROM "{t}"{conflict}'
                    )
                # everything that is not from a data piece keeps its rows:
                # official installs and the live-search cache (fetch_method
                # 'on_demand') from any source, plus every row of a source
                # this run does not reinstall
                con_old.execute(
                    f"INSERT INTO newdb.records "
                    f"SELECT * FROM records WHERE fetch_method = 'on_demand' OR source_id NOT IN ({ph}) "
                    f"ON CONFLICT (record_id) DO NOTHING",
                    list(sids),
                )
                con_old.execute(
                    f"CREATE TEMP TABLE _carry AS SELECT record_id FROM records "
                    f"WHERE fetch_method = 'on_demand' OR source_id NOT IN ({ph})",
                    list(sids),
                )
                try:
                    # rows that duplicate a piece row (same record fetched
                    # live and shipped in the piece) already have their
                    # mentions — skip them, the piece's row wins
                    con_old.execute(
                        "INSERT INTO newdb.entity_mentions "
                        "(record_id, entity_norm, entity_raw, entity_type, role) "
                        "SELECT em.record_id, em.entity_norm, em.entity_raw, em.entity_type, em.role "
                        "FROM entity_mentions em JOIN _carry c ON c.record_id = em.record_id "
                        "WHERE em.record_id NOT IN (SELECT record_id FROM newdb.entity_mentions)"
                    )
                    # keep the entity-name index current from the carried rows
                    con_old.execute(
                        "INSERT INTO newdb.entity_norms "
                        "SELECT DISTINCT em.entity_norm "
                        "FROM entity_mentions em JOIN _carry c ON c.record_id = em.record_id "
                        "WHERE em.entity_norm IS NOT NULL "
                        "EXCEPT SELECT entity_norm FROM newdb.entity_norms"
                    )
                finally:
                    con_old.execute("DROP TABLE IF EXISTS _carry")
                new_cols = [r[0] for r in con_old.execute('DESCRIBE newdb."sources"').fetchall()]
                old_cols = {r[0] for r in con_old.execute('DESCRIBE "sources"').fetchall()}
                cols = [c for c in new_cols if c in old_cols]
                lst = ", ".join(f'"{c}"' for c in cols)
                con_old.execute(
                    f'INSERT INTO newdb."sources" ({lst}) SELECT {lst} FROM "sources" '
                    f"WHERE source_id NOT IN ({ph}) ON CONFLICT (source_id) DO NOTHING",
                    list(sids),
                )
                con_old.execute("DETACH newdb")
            finally:
                con_old.close()
            _progress("Checking the carried-over data…")
            con = dbmod.open_db(str(new_path))
            # the whole file: every piece row (verified above) plus exactly
            # the carried rows, minus any carried row that duplicates a piece
            # row (same record, fetched live and from the piece)
            total = con.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            expected_total = (
                sum(int(_meta_of(s).get("records") or 0) for s in sids) + old_carry - old_collided
            )
            if total != expected_total:
                raise RuntimeError(
                    f"new database has {total:,} records, expected {expected_total:,} "
                    f"(pieces + carried rows)"
                )
            # live rows carried into a reinstalled source change its count
            for sid in sids:
                con.execute(
                    "UPDATE sources SET records_total = "
                    "(SELECT COUNT(*) FROM records WHERE source_id = ?) WHERE source_id = ?",
                    [sid, sid],
                )
            for t in _REPLACE_CARRY:
                if old_counts.get(t) is None:
                    continue
                got = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                if got != old_counts[t]:
                    raise RuntimeError(f"{t} did not carry over: {got} rows, expected {old_counts[t]}")
            # the piece data is built with the current connectors, so every
            # one-time migration is already applied in the new file: mark it,
            # the way the first startup of a fresh install would
            for name in _ONE_SHOT_MIGRATIONS:
                dbmod._mark_migrated(con, name)
            con.execute("CHECKPOINT")
            con.close()
            con = None
            _progress("Switching over to the new database…")
            # flush the old file's WAL (so the backup is complete), then
            # release this process's hold on it
            anchor = _ANCHOR["con"]
            for attempt in range(8):
                try:
                    anchor.execute("CHECKPOINT")
                    break
                except duckdb.TransactionException:
                    if attempt == 7:
                        raise RuntimeError("could not flush the current database before the switch (another write is in progress)")
                    time.sleep(1.5)
            _close_anchor()
            released_anchor = True
            # in-flight request connections open and close the file one at a
            # time; on Windows a rename of an open file fails, so retry until
            # no handle is open
            for attempt in range(40):
                try:
                    main_path.rename(old_bak)
                except OSError:
                    if attempt == 39:
                        raise RuntimeError("the current database file is still in use — the switch could not happen")
                    time.sleep(0.25)
                    continue
                try:
                    new_path.rename(main_path)
                    break
                except OSError:
                    old_bak.rename(main_path)
                    raise RuntimeError("the switch failed after moving the current database — it has been put back")
            wal = main_path.with_name(main_path.name + ".wal")
            if wal.exists():
                try:
                    wal.rename(old_bak.with_name(old_bak.name + ".wal"))
                except OSError:
                    pass
            for attempt in range(40):
                try:
                    old_bak.unlink()
                    break
                except OSError:
                    if attempt == 39:
                        _data_install_log("reinstall: the old database file could not be deleted yet (still open) — it will be removed on the next start")
                    else:
                        time.sleep(0.25)
            swapped = True
        except Exception as e:
            if con is not None:
                try:
                    con.close()
                except Exception:
                    pass
            # the anchor was released before the switch failed: hold the
            # (still-current) file again so the app keeps working
            if released_anchor:
                try:
                    _ANCHOR["con"] = dbmod.open_db(db_path)
                except Exception:
                    pass
            _abort(f"{type(e).__name__}: {e}")
            return
        # hold the (new) file again, so the file lock is held and per-request
        # connects stay cheap
        try:
            _ANCHOR["con"] = dbmod.open_db(db_path)
        except Exception as e:
            _data_install_log(f"reinstall: re-opening the anchor failed: {type(e).__name__}: {e}")
        bump_data_version()
        if swapped:
            _data_install_log("reinstall: the new database is in place")
            _replace_finalize("Reinstall finished — the new database is in place")

    def _data_job(jobs: list[tuple[str, str]], update: dict | None = None) -> None:
        # update = {"tag": <newer data release>, "manifest": {sid: meta}} —
        # set when the run installs the newer pieces a data release offers
        official_cache = pathlib.Path(db_path).parent / "cache"
        pieces_cache = official_cache / "pieces"
        con = dbmod.open_db(db_path)
        _data_install_log(f"starting {len(jobs)} source(s): {', '.join(s for s, _ in jobs)}")
        # a multi-source prebuilt replace is a bulk replace: the
        # entity_mentions indexes are dropped once for the whole run and
        # rebuilt once at the end — rebuilding them once per source would
        # pay a full-table build every time
        batch = len(jobs) >= 2 and all(mode == "prebuilt" for _, mode in jobs)
        if batch:
            con.execute("DROP INDEX IF EXISTS idx_em_norm")
            con.execute("DROP INDEX IF EXISTS idx_em_record")
            _data_install_log("batch prebuilt replace: entity_mentions indexes dropped for the run")
        # don't re-download what is already installed: an unchanged piece
        # (same sha256, same count) needs no wipe-and-redo at all, and
        # neither does data installed via this method. Decided up front so
        # the pipeline never queues a piece that would be skipped.
        kept: list[tuple[str, str]] = []
        for sid, mode in jobs:
            row = con.execute("SELECT install_method FROM sources WHERE source_id = ?", [sid]).fetchone()
            n_have = con.execute("SELECT COUNT(*) FROM records WHERE source_id = ?", [sid]).fetchone()[0]
            if (not _DATA_FORCE["force"]) and mode == "prebuilt" and n_have > 0 and _prebuilt_unchanged(con, sid, n_have):
                with _DATA_LOCK:
                    skipped = _DATA["skipped"] + [{"id": sid, "reason": "unchanged — the installed piece is the current one"}]
                _data_set(skipped=skipped, message=f"{sid}: unchanged since install — skipped")
                _data_install_log(f"{sid}: piece unchanged since install ({n_have:,} records) — skipped, no download")
                continue
            if (not _DATA_FORCE["force"]) and n_have > 0 and row and row[0] == mode:
                with _DATA_LOCK:
                    skipped = _DATA["skipped"] + [{"id": sid, "reason": f"already installed via {mode}"}]
                _data_set(skipped=skipped, message=f"{sid}: already installed — skipped")
                _data_install_log(f"{sid}: already installed via {mode} ({n_have:,} records) — skipped, no download")
                continue
            kept.append((sid, mode))
        if not kept:
            _data_install_log("nothing to do — every source is already installed")
        # the progress lines + overall bar need the run's totals up front —
        # the manifest knows every piece's size and row count
        if kept and all(mode == "prebuilt" for _, mode in kept):
            def _meta_of(sid: str) -> dict:
                if update and sid in update["manifest"]:
                    return update["manifest"][sid]
                return pieces_mod.PIECES.get(sid) or {}
            with _DATA_LOCK:
                _DATA["bytes_total_all"] = sum(int(_meta_of(s).get("size") or 0) for s, _m in kept)
                _DATA["rows_total_all"] = sum(int(_meta_of(s).get("records") or 0) for s, _m in kept)
        # a full reinstall of the prebuilt set (forced, every prebuilt source
        # selected, at least one source already has local rows) is a wipe &
        # replace: it builds a new file beside the current one and swaps it
        # in, instead of deleting and re-inserting into the existing data
        # (the slow path). A partial install and a data-release update
        # (update is set) keep the regular in-place path — they only touch
        # their own pieces.
        replace = (
            update is None
            and _DATA_FORCE["force"]
            and kept
            and all(mode == "prebuilt" for _, mode in kept)
            and {sid for sid, _ in kept} == set(pieces_mod.PIECES)
            and any(
                con.execute("SELECT COUNT(*) FROM records WHERE source_id = ?", [sid]).fetchone()[0] > 0
                for sid, _ in kept
            )
        )
        if replace:
            con.close()
            _replace_db_pipeline([sid for sid, _ in kept], pieces_cache, update)
            return
        try:
            if batch and kept:
                _prebuilt_pipeline([sid for sid, _ in kept], pieces_cache, con, update)
            else:
                rows_done = 0
                n_kept = len(kept)
                for i, (sid, mode) in enumerate(kept):
                    _data_set(index=i, source=sid, phase="starting", bytes_done=0, bytes_total=0,
                              message=f"Starting {sid}…")
                    t0 = time.time()
                    _last = {"t": 0.0}
                    _dl_samples: list[tuple[float, int]] = []  # (time, bytes)
                    try:
                        if mode == "prebuilt":
                            url, meta = _piece_source(sid, update)
                            m = meta or pieces_mod.PIECES.get(sid) or {}
                            piece_size = int(m.get("size") or 0)
                            _data_set(dl_index=i + 1, dl_of=n_kept, dl_source=sid, dl_rate=0.0, dl_eta=None,
                                      dl_state="downloading", bytes_done=0, bytes_total=piece_size,
                                      last_progress_at=t0, last_progress_source=sid)

                            def prog(done, total, msg, _sid=sid):
                                _data_set(bytes_done=done, bytes_total=total, phase="downloading", message=msg,
                                          bytes_done_all=done,
                                          last_progress_at=time.time(), last_progress_source=_sid)
                                now = time.time()
                                # one console/log line per second of transfer: bytes, not %
                                if now - _last["t"] >= 1.0 or done >= total:
                                    _last["t"] = now
                                    rate = done / max(now - t0, 0.25)
                                    _data_install_log(
                                        f"{_sid}: {msg} — {done / 2**20:.1f} MB / {total / 2**20:.1f} MB"
                                        f" @ {rate / 2**20:.1f} MB/s"
                                    )
                                # rate over the recent ~5 s: progress comes
                                # per chunk, so a window as short as the
                                # chunk interval would floor at the chunk
                                # size and under-report the real speed
                                _dl_samples.append((now, done))
                                while _dl_samples and now - _dl_samples[0][0] > 5.0:
                                    _dl_samples.pop(0)
                                if len(_dl_samples) >= 2:
                                    wt, wb = _dl_samples[0]
                                    win_rate = max(0.0, (done - wb) / max(now - wt, 0.25))
                                else:
                                    win_rate = 0.0
                                if done >= total:
                                    win_rate = done / max(now - t0, 0.25)
                                _data_set(
                                    dl_rate=win_rate,
                                    dl_eta=((max(0, piece_size - done) / win_rate) if win_rate > 0 else None),
                                )

                            _data_install_log(f"{sid}: piece url {url}")
                            raw = (
                                pieces_mod.fetch_piece_meta(sid, url, meta, pieces_cache / sid, progress=prog)
                                if meta is not None
                                else pieces_mod.fetch_piece(sid, pieces_cache / sid, progress=prog)
                            )
                            # this piece is in hand: the download line reports
                            # it as waiting while the install of it runs
                            _data_set(dl_state="waiting", dl_done_n=i + 1,
                                      last_progress_at=time.time(), last_progress_source=sid)
                            siprog = _piece_progress(sid)
                            _data_set(phase="ingesting", message=f"Installing {sid} into the database…",
                                      ins_index=i + 1, ins_of=n_kept, ins_source=sid,
                                      ins_rate=0.0, ins_eta=None,
                                      ins_rows_done=0, ins_rows_total=0, ins_stage=None,
                                      rows_done_all=rows_done,
                                      last_progress_at=time.time(), last_progress_source=sid)
                            _data_install_log(f"{sid}: piece ready — installing into the database")
                            n = pieces_mod.ingest_piece(con, raw, sid, manage_indexes=True, meta=meta, progress=siprog)
                            rows_done += n
                            _data_set(rows_done_all=rows_done,
                                      ins_rate=0.0, ins_eta=None,
                                      ins_rows_done=0, ins_rows_total=0, ins_stage=None)
                        else:  # official
                            m = setup_mod.MANIFEST[sid]

                            def fprint(msg, _sid=sid):
                                _data_set(phase="fetching", message=str(msg),
                                          last_progress_at=time.time(), last_progress_source=_sid)
                                _data_install_log(f"{_sid}: {msg}")

                            dest = m["fetch"](official_cache / sid, print=fprint)
                            _data_set(phase="ingesting", message=f"Installing {sid} into the database…",
                                      last_progress_at=time.time(), last_progress_source=sid)
                            connector = registry.REGISTRY[sid](str(dest))
                            n = connector.ingest(con)["records_ingested"]
                            rows_done += n
                            # connector.ingest already synced this source's
                            # norms into entity_norms — no full re-scan
                            con.execute("UPDATE sources SET install_method = 'official' WHERE source_id = ?", [sid])
                            try:
                                con.execute("CHECKPOINT")  # prebuilt ingests flush their own
                            except duckdb.TransactionException:
                                _data_install_log(f"{sid}: checkpoint deferred (another write in progress)")
                        bump_data_version()
                        with _DATA_LOCK:
                            done = _DATA["done"] + [{"id": sid, "records": n}]
                            recs = _DATA["records"] + n
                        dt = time.time() - t0
                        _data_set(done=done, records=recs, message=f"{sid}: {n:,} records installed")
                        _data_install_log(f"{sid}: done — {n:,} records installed in {dt:.0f} s")
                    except Exception as e:
                        with _DATA_LOCK:
                            failed = _DATA["failed"] + [{"id": sid, "error": f"{type(e).__name__}: {e}"}]
                        _data_set(failed=failed, message=f"{sid} failed — continuing with the rest")
                        _data_install_log(f"{sid}: FAILED after {time.time() - t0:.0f} s — {type(e).__name__}: {e}")
        finally:
            if batch:
                # always restore, even if a source failed mid-run. The build
                # is the last long step of the run — say so, so the line does
                # not go quiet (the full-table build takes a minute or more)
                _data_set(ins_stage="rebuilding", ins_rows_done=0, ins_rows_total=0,
                          ins_index=len(jobs), ins_source=None, ins_rate=0.0, ins_eta=None,
                          last_progress_at=time.time(), last_progress_source=None,
                          message="Rebuilding the entity indexes…")
                _data_install_log("batch prebuilt replace: rebuilding the entity indexes")
                con.execute("CREATE INDEX IF NOT EXISTS idx_em_norm ON entity_mentions(entity_norm)")
                _data_set(last_progress_at=time.time())
                con.execute("CREATE INDEX IF NOT EXISTS idx_em_record ON entity_mentions(record_id)")
                _data_install_log("batch prebuilt replace: entity_mentions indexes rebuilt")
            # flush the run so no large .wal is left behind — best effort,
            # with a short retry while other in-process writes (a concurrent
            # live fetch) finish; the data is committed either way and the
            # WAL flushes at the next checkpoint or when the app closes
            for _attempt in range(6):
                try:
                    con.execute("CHECKPOINT")
                    break
                except duckdb.TransactionException:
                    if _attempt == 2:
                        # this connection may be carrying the stale state of
                        # its own blocked attempts: try one fresh connection
                        con.close()
                        con = dbmod.open_db(db_path)
                    if _attempt == 5:
                        _data_install_log("final checkpoint deferred (another write in progress) — the WAL will flush when the app closes")
                    time.sleep(3)
            con.close()
        with _DATA_LOCK:
            n_done, n_failed, n_skipped, n_recs = (
                len(_DATA["done"]), len(_DATA["failed"]), len(_DATA["skipped"]), _DATA["records"]
            )
        _data_install_log(f"finished — {n_done} installed, {n_failed} failed, {n_skipped} skipped, {n_recs:,} records")
        _data_set(state="done", phase=None, message="Data install finished", finished_at=time.time())

    @app.route("/api/data")
    def api_data():
        # cached until the data version bumps
        payload = cached_route(("data",), lambda: _build_data_payload(db_path))
        return jsonify(payload)

    def _build_data_payload(db_path_: str) -> dict:
        con = get_db(db_path_)
        # one scan of records: per-source totals, the total, and the
        # live-fetched count folded in with FILTER (was three separate scans)
        counts = _query(con, "SELECT source_id, COUNT(*) AS n, COUNT(*) FILTER (WHERE fetch_method = 'on_demand') AS live FROM records GROUP BY source_id")
        local_counts = {r["source_id"]: r["n"] for r in counts}
        live_counts = {r["source_id"]: r["live"] for r in counts}
        total = sum(r["n"] for r in counts)
        install_methods = {r["source_id"]: r["install_method"] for r in _query(con, "SELECT source_id, install_method FROM sources")}
        known = {s.SPEC.source_id: s.SPEC for s in registry.REGISTRY.values()}
        corp_name = "Federal corporate registry — Corporations Canada (live search)"
        ordered = [s for s in setup_mod.DATA_SOURCE_ORDER if s in pieces_mod.PIECES]
        ordered += [s for s in pieces_mod.PIECES if s not in ordered]  # safety: any new piece
        # which pieces a newer data release replaces (last update check)
        upd_by_sid = {
            u["source_id"]: u for u in (updates_mod.state(db_path).get("updates") or [])
        }
        sources = []
        for sid in ordered:
            spec = known.get(sid)
            m = setup_mod.MANIFEST.get(sid)
            meta = pieces_mod.piece_meta(sid)
            sources.append(
                {
                    "id": sid,
                    "name": spec.display_name if spec else (corp_name if sid == "corp" else sid),
                    "note": m["note"] if m else "Prebuilt set only",
                    "prebuilt": {"records": meta["records"], "size": meta["size"]},
                    "official": bool(m and m["fetch"] and not m.get("needs_key")),
                    "long": bool(m.get("long")) if m else False,
                    "live": sid in LIVE_SECTIONS,
                    "local_records": local_counts.get(sid, 0),
                    "install_method": install_methods.get(sid),
                    "live_records": live_counts.get(sid, 0),
                    # a newer data release's piece for this source, when the
                    # last check found one — the Data screen offers it
                    "update": upd_by_sid.get(sid),
                }
            )
        return {"records": total, "sources": sources, "presets": setup_mod.DATA_PRESETS}

    def _prebuilt_reachable(url: str) -> tuple[bool, str]:
        # one quick HEAD before committing to N downloads: a private / dead
        # release answers 404 and the per-source loop would otherwise burn
        # minutes "progressing" through twenty-five identical failures.
        import urllib.error
        import urllib.request

        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "CanOpener (reachability check)"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return True, f"HTTP {r.status}"
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                return False, (
                    f"the prebuilt sets cannot be downloaded (HTTP {e.code} for {url}). Open "
                    "that URL in a browser to see why (release missing, asset not uploaded, "
                    "or repo private to you). The Official route (public government sources) "
                    "works without the data release."
                )
            return False, f"prebuilt data release check failed (HTTP {e.code} for {url})"
        except Exception as e:
            return False, f"prebuilt data release check failed ({type(e).__name__}: {e})"

    def _install_in_flight() -> bool:
        with _DATA_LOCK:
            return _DATA_THREAD["t"] is not None and _DATA_THREAD["t"].is_alive()

    @app.route("/api/data/install", methods=["POST"])
    def api_data_install():
        d = request.get_json(silent=True) or {}
        # reject a concurrent request before touching any install state
        if _install_in_flight():
            return jsonify(_data_status()), 409
        modes = d.get("modes") or {}
        jobs = []
        for sid, mode in modes.items():
            if mode == "prebuilt" and sid in pieces_mod.PIECES:
                jobs.append((sid, "prebuilt"))
            elif mode == "official" and sid in setup_mod.MANIFEST:
                jobs.append((sid, "official"))
        # "live" (and anything unknown) needs no download — nothing to do.
        if not jobs:
            return jsonify({"ok": True, "jobs": 0})
        force = bool(d.get("force"))
        # smart default: don't re-download a source that is already installed
        # via the selected method (the UI shows what is already there; force
        # is how you reinstall anyway)
        kept, skipped_pre = [], []
        con0 = get_db(db_path)
        for sid, mode in jobs:
            row = _one(con0, "SELECT install_method FROM sources WHERE source_id = ?", [sid])
            n_have = _one(con0, "SELECT COUNT(*) AS n FROM records WHERE source_id = ?", [sid])["n"]
            if (not force) and mode == "prebuilt" and n_have > 0 and _prebuilt_unchanged(con0, sid, n_have):
                skipped_pre.append({"id": sid, "reason": "unchanged — the installed piece is the current one"})
            elif (not force) and n_have > 0 and row and row.get("install_method") == mode:
                skipped_pre.append({"id": sid, "reason": f"already installed via {mode}"})
            else:
                kept.append((sid, mode))
        if not kept:
            _data_install_log(f"nothing to do — {len(skipped_pre)} source(s) already installed (force not set)")
            return jsonify({"ok": True, "jobs": 0, "skipped": skipped_pre})
        jobs = kept
        # the pre-flight probe can take up to its timeout; it must not write
        # install state, or it could mark an in-flight run as an error
        prebuilt = [sid for sid, mode in jobs if mode == "prebuilt"]
        probe_error = None
        if prebuilt:
            url = pieces_mod.piece_url(prebuilt[0])
            if url.startswith("http"):  # a local CANOPENER_PIECES_DIR needs no probe
                ok, why = _prebuilt_reachable(url)
                if not ok:
                    probe_error = why
        with _DATA_LOCK:
            # re-check under the same lock that starts the thread — a run
            # may have begun while the probe was in flight
            if _DATA_THREAD["t"] is not None and _DATA_THREAD["t"].is_alive():
                return jsonify(_data_status()), 409
            if probe_error is not None:
                _data_install_log(f"pre-flight probe failed: {probe_error}")
                _DATA.update(state="error", error=probe_error, percent=0, index=0,
                             total=len(jobs), source=None, phase=None,
                             message=probe_error, done=[], failed=[], records=0,
                             started_at=time.time(), finished_at=None)
                return jsonify(_data_status())
            # state is written only here, once it is certain the run will start
            _DATA_FORCE["force"] = force
            _DATA["skipped"] = [dict(s) for s in skipped_pre]
            _data_reset_progress(len(jobs))
            _DATA.update(
                state="running", index=0, total=len(jobs), source=None, phase="starting",
                percent=0, bytes_done=0, bytes_total=0, message=f"Starting {len(jobs)} source(s)…",
                done=[], failed=[], records=0, started_at=time.time(), finished_at=None,
            )
            _DATA_THREAD["t"] = threading.Thread(target=_data_job, args=(jobs,), daemon=True)
            _DATA_THREAD["t"].start()
        return jsonify(_data_status())

    @app.route("/api/data/status")
    def api_data_status():
        return jsonify(_data_status())

    # ---- update check -----------------------------------------------------
    # one request to GitHub for the latest app-*/data-* releases; nothing the
    # user typed or searched ever leaves the machine
    _UPDATE_CHECKING = {"on": False}
    _UPDATE_CHECK_LOCK = threading.Lock()

    def _run_update_check() -> bool:
        with _UPDATE_CHECK_LOCK:
            if _UPDATE_CHECKING["on"]:
                return False
            _UPDATE_CHECKING["on"] = True
        try:
            updates_mod.check(db_path)
        except Exception:
            # check() catches network errors itself; a disk error writing the
            # state must not take the app down
            pass
        finally:
            with _UPDATE_CHECK_LOCK:
                _UPDATE_CHECKING["on"] = False
        return True

    @app.route("/api/updates")
    def api_updates():
        st = updates_mod.state(db_path)
        if st.get("latest_app_tag"):
            st["app_release_url"] = f"https://github.com/{pieces_mod.REPO}/releases/tag/{st['latest_app_tag']}"
        if st.get("latest_data_tag"):
            st["data_release_url"] = f"https://github.com/{pieces_mod.REPO}/releases/tag/{st['latest_data_tag']}"
        with _UPDATE_CHECK_LOCK:
            st["checking"] = _UPDATE_CHECKING["on"]
        return jsonify(st)

    @app.route("/api/updates/check", methods=["POST"])
    def api_updates_check():
        started = _run_update_check()
        return jsonify({"ok": True, "checking": started})

    @app.route("/api/updates/setting")
    def api_updates_setting():
        return jsonify({"check_at_startup": updates_mod.get_setting(db_path)})

    @app.route("/api/updates/setting", methods=["POST"])
    def api_updates_setting_set():
        d = request.get_json(silent=True) or {}
        return jsonify(updates_mod.set_setting(db_path, bool(d.get("check_at_startup"))))

    @app.route("/api/updates/apply", methods=["POST"])
    def api_updates_apply():
        # install only the pieces a newer data release offers — through the
        # regular install job, so progress, logging and checkpoints all
        # behave exactly like a normal prebuilt install
        d = request.get_json(silent=True) or {}
        if _install_in_flight():
            return jsonify(_data_status()), 409
        changes = updates_mod.state(db_path).get("updates") or []
        want = d.get("source_ids")
        if want is not None:
            changes = [c for c in changes if c["source_id"] in set(want)]
        if not changes:
            return jsonify({"ok": False, "error": "no updates are available right now — run the check again"}), 400
        tags = {c.get("new_tag") for c in changes}
        if len(tags) != 1 or None in tags or any(not c.get("new_file") for c in changes):
            return jsonify({"ok": False, "error": "the update information is incomplete — run the check again"}), 400
        tag = tags.pop()
        jobs = [(c["source_id"], "prebuilt") for c in changes]
        update = {
            "tag": tag,
            "manifest": {
                c["source_id"]: {
                    "file": c["new_file"], "size": c["new_size"],
                    "sha256": c["new_sha"], "records": c["new_records"],
                }
                for c in changes
            },
        }
        # the pre-flight probe can take up to its timeout; it must not write
        # install state, or it could mark an in-flight run as an error
        probe_error = None
        url = f"https://github.com/{pieces_mod.REPO}/releases/download/{tag}/{changes[0]['new_file']}"
        if url.startswith("http"):
            ok, why = _prebuilt_reachable(url)
            if not ok:
                probe_error = why
        with _DATA_LOCK:
            # re-check under the same lock that starts the thread — a run
            # may have begun while the probe was in flight
            if _DATA_THREAD["t"] is not None and _DATA_THREAD["t"].is_alive():
                return jsonify(_data_status()), 409
            if probe_error is not None:
                _data_install_log(f"pre-flight probe failed (update): {probe_error}")
                _DATA.update(state="error", error=probe_error, percent=0, index=0,
                             total=len(jobs), source=None, phase=None,
                             message=probe_error, done=[], failed=[], records=0,
                             started_at=time.time(), finished_at=None)
                return jsonify(_data_status())
            # force: the run exists to replace the installed pieces
            _DATA_FORCE["force"] = True
            _DATA["skipped"] = []
            _data_reset_progress(len(jobs))
            _DATA.update(
                state="running", index=0, total=len(jobs), source=None, phase="starting",
                percent=0, bytes_done=0, bytes_total=0,
                message=f"Starting {len(jobs)} update(s)…",
                done=[], failed=[], records=0, started_at=time.time(), finished_at=None,
            )
            _DATA_THREAD["t"] = threading.Thread(target=_data_job, args=(jobs, update), daemon=True)
            _DATA_THREAD["t"].start()
        return jsonify(_data_status())

    return app
