from __future__ import annotations

import argparse
import json
import pathlib
import sys

from core import db as dbmod
from core import retention, search
from connectors import registry


def cmd_init(args):
    con = dbmod.open_db(args.db)
    con.close()
    print(f"initialized: {dbmod.db_path(args.db)}")


def cmd_sources(args):
    con = dbmod.open_db(args.db, create=False)
    for row in dbmod.sources_summary(con):
        sid, name, cls, total, last, dmin, dmax = row
        print(f"{sid:28s} {cls:4s} {total:>10} rec  {str(dmin)[:10]}..{str(dmax)[:10]}  ingested {str(last)[:19] if last else '-'}")
    con.close()


def cmd_ingest(args):
    con = dbmod.open_db(args.db)
    kwargs = {"dir": args.dir}
    if getattr(args, "mirror_url", None):
        kwargs["mirror_url"] = args.mirror_url
    if getattr(args, "snapshot_at", None):
        kwargs["snapshot_at"] = args.snapshot_at
    if getattr(args, "fetch_method", None):
        kwargs["fetch_method"] = args.fetch_method
    if getattr(args, "file", None):
        kwargs["file"] = args.file
    connector = registry.get_connector(args.source, **kwargs)
    stats = connector.ingest(con)
    print(json.dumps(stats, default=str, indent=2))
    con.close()


def cmd_search(args):
    con = dbmod.open_db(args.db, create=False)
    dsl = {
        "q": args.query,
        "entity": args.entity,
        "source": args.source,
        "date_from": args.date_from,
        "date_to": args.date_to,
        "min_amount": args.min_amount,
        "max_amount": args.max_amount,
        "group": args.group,
        "limit": args.limit,
    }
    res = search.run_search(con, dsl)
    t = res["totals"]
    print(f"TOTALS: {t['records']} records | amount {t['amount']:.2f}")
    for r in res["rows"]:
        amt = f"{r['amount']:,.2f} {r['currency'] or ''}".strip() if r["amount"] is not None else ""
        print(f"{str(r['record_date'])[:10]}  {r['source_id']:28s} {amt:18s} {r['title'][:70]}")
        if r["entities"]:
            print(f"           entities: {r['entities']}")
    if args.csv:
        with open(args.csv, "w", encoding="utf-8") as f:
            f.write(search.to_csv(res))
        print(f"csv written: {args.csv}")
    con.close()


def cmd_policy(args):
    con = dbmod.open_db(args.db)
    if args.policy_action == "list":
        for row in retention.list_policies(con):
            print(f"{row[0]:24s} scope={row[1]:8s} ref={row[2]:20s} rule={row[3]:20s} value={row[4]:>6} armed={row[5]}")
    elif args.policy_action == "add":
        pid = retention.add_policy(con, args.scope, args.rule, args.value, args.scope_ref, args.armed)
        print(f"added {pid}")
    elif args.policy_action == "preview":
        print(json.dumps(retention.dry_run(con), default=str, indent=2))
    elif args.policy_action == "mark":
        print(f"marked; total marks = {retention.mark(con)}")
    elif args.policy_action == "unmark":
        print(f"remaining marks = {retention.unmark(con, args.policy_id)}")
    elif args.policy_action == "delete":
        if not args.policy_id:
            raise SystemExit("policy delete requires --policy-id")
        con.execute("DELETE FROM policies WHERE policy_id = ?", [args.policy_id])
        print(f"deleted {args.policy_id}")
    con.close()


def cmd_purge(args):
    con = dbmod.open_db(args.db)
    remaining = retention.purge(con, grace_seconds=args.grace_seconds)
    print(f"purge complete; remaining marks (still in grace) = {remaining}")
    con.close()


def main(argv: list[str] | None = None):
    p = argparse.ArgumentParser(prog="canopy")
    p.add_argument("--db", default=None, help="path to the local database file")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init").set_defaults(fn=cmd_init)
    sub.add_parser("sources").set_defaults(fn=cmd_sources)

    pi = sub.add_parser("ingest")
    pi.add_argument("source")
    pi.add_argument("--dir", required=True, help="directory containing the source's bulk files")
    pi.add_argument("--mirror-url", dest="mirror_url", help="mirror URL used for the download, if any")
    pi.add_argument("--snapshot-at", dest="snapshot_at", help="UTC timestamp of the snapshot used (ISO format)")
    pi.add_argument("--fetch-method", dest="fetch_method", choices=["bulk_live", "bulk_archived", "on_demand", "user_supplied"])
    pi.add_argument("--file", help="specific CSV file within --dir (source-specific)")
    pi.set_defaults(fn=cmd_ingest)

    ps = sub.add_parser("search")
    ps.add_argument("query", nargs="?", default=None)
    ps.add_argument("--entity")
    ps.add_argument("--source")
    ps.add_argument("--date-from", dest="date_from")
    ps.add_argument("--date-to", dest="date_to")
    ps.add_argument("--min-amount", dest="min_amount", type=float)
    ps.add_argument("--max-amount", dest="max_amount", type=float)
    ps.add_argument("--group")
    ps.add_argument("--limit", type=int)
    ps.add_argument("--csv", help="write results to this CSV file")
    ps.set_defaults(fn=cmd_search)

    pp = sub.add_parser("policy")
    pp.add_argument("policy_action", choices=["list", "add", "preview", "mark", "unmark", "delete"])
    pp.add_argument("--scope", default="global")
    pp.add_argument("--rule", default="keep_all")
    pp.add_argument("--value", type=int)
    pp.add_argument("--scope-ref", dest="scope_ref")
    pp.add_argument("--armed", action="store_true", default=True)
    pp.add_argument("--policy-id", dest="policy_id")
    pp.set_defaults(fn=cmd_policy)

    pu = sub.add_parser("purge")
    pu.add_argument("--grace-seconds", type=int, default=retention.DEFAULT_GRACE_SECONDS)
    pu.set_defaults(fn=cmd_purge)

    psu = sub.add_parser("setup", help="choose which sources to download locally, then ingest")
    psu.add_argument("sources", nargs="*", help="source ids (default: interactive choice)")
    psu.add_argument("--cache-dir", default="data/sources", help="where downloaded bulk files are kept")
    psu.add_argument("--list", action="store_true", help="list available sources and exit")
    psu.set_defaults(fn=cmd_setup)

    pu = sub.add_parser("update", help="refresh a source from the latest official file (appends new records only)")
    pu.add_argument("sources", nargs="*", help="source ids (default: all updatable)")
    pu.add_argument("--cache-dir", default="data/sources", help="where downloaded bulk files are kept")
    pu.set_defaults(fn=cmd_update)

    pyt = sub.add_parser("youtube", help="build a YouTube channel catalogue + transcript cache (needs YOUTUBE_API_KEY)")
    pyt.add_argument("--handle", required=True, help="channel @handle or UC... id")
    pyt.add_argument("--limit", type=int, default=500, help="most recent N videos (default 500)")
    pyt.add_argument("--cache-dir", default="data/sources", help="where the catalogue cache is kept")
    pyt.add_argument("--ingest", action="store_true", help="also ingest the cache into the index")
    pyt.set_defaults(fn=cmd_youtube)

    pb = sub.add_parser("bundle", help="export a prebuilt, dataset-only database bundle (for sharing as a release asset)")
    pb.add_argument("--out", default=None, help="output path (default data/bundle/canopener-data-<date>.duckdb)")
    pb.set_defaults(fn=cmd_bundle)

    pp2 = sub.add_parser("pieces", help="split the database into one compressed .duckdb per source (the release pieces)")
    pp2.add_argument("--out", default=None, help="output directory (default data/pieces)")
    pp2.add_argument("--tag", default=None, help="release tag/date embedded in the file names (default today)")
    pp2.add_argument("--force", action="store_true", help="rebuild pieces that already exist")
    pp2.set_defaults(fn=cmd_pieces)

    args = p.parse_args(argv)
    args.fn(args)


def cmd_setup(args):
    from core import setup

    if args.list:
        setup.list_setup()
        return
    all_auto = [s for s in setup.MANIFEST if setup.MANIFEST[s]["fetch"] and not setup.MANIFEST[s].get("needs_key")]
    if args.sources:
        if "all" in args.sources:
            chosen = all_auto
        else:
            chosen = args.sources
    else:
        print("Available sources (type numbers or names, 'a' = all, 'n' = none):")
        setup.list_setup()
        raw = input("> ").strip().lower()
        if raw in ("a", "all"):
            chosen = all_auto
        elif raw in ("n", ""):
            print("nothing selected")
            return
        else:
            chosen = [x.strip() for x in raw.replace(";", ",").split(",") if x.strip()]
    import pathlib

    setup.run_setup(chosen, pathlib.Path(args.cache_dir), args.db)


def cmd_update(args):
    from core import db as dbmod
    from core import updates

    srcs = args.sources or list(updates.UPDATABLE)
    con = dbmod.open_db(args.db)
    try:
        for s in srcs:
            fn = updates.UPDATABLE.get(s)
            if not fn:
                print(f"skip {s}: no update path (updatable: {', '.join(updates.UPDATABLE)})")
                continue
            print(f"== {s}: refresh from the latest official file")
            r = fn(args.cache_dir, con, print=print)
            print(f"   +{r['new_records']:,} new records (snapshot {r['snapshot_at']}, via {r['via']})")
    finally:
        con.close()


def cmd_youtube(args):
    """Build a YouTube channel catalogue + full transcripts, then index it."""
    from connectors.youtube import YoutubeConnector
    from core import youtube_fetch

    out = pathlib.Path(args.cache_dir) / "youtube"
    res = youtube_fetch.build_catalog(args.handle, limit=args.limit, out=out / "youtube.json")
    print(f"   {res['channel']}: {res['videos']} videos, {res['with_transcripts']} with transcripts -> {res['out']}")
    if args.ingest:
        con = dbmod.open_db(args.db)
        try:
            stats = YoutubeConnector(str(out)).ingest(con)
            print(f"   ingested {stats['records_ingested']} video records into the index")
        finally:
            con.close()
    else:
        print("   (cache only — to index it: canopy.py setup youtube)")


def cmd_bundle(args):
    import datetime
    import pathlib
    import subprocess

    import duckdb

    db = args.db or "data/canopener.duckdb"
    if not args.out:
        stamp = datetime.date.today().isoformat()
        out = pathlib.Path(f"data/bundle/canopener-data-{stamp}.duckdb")
    else:
        out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()

    # dataset tables only — groups, saved searches, policies, marks and entity
    # merges are user state and stay out of a public bundle
    con = duckdb.connect(str(out))
    try:
        con.execute("ATTACH ? AS src", [db])
        schema = (pathlib.Path(__file__).parent / "schema.sql").read_text()
        for stmt in (s.strip() for s in schema.split(";")):
            if stmt:
                con.execute(stmt)
        for t in ("sources", "records", "entity_mentions"):
            con.execute(f'INSERT INTO "{t}" SELECT * FROM src."{t}"')
            count = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchall()[0][0]
            print(f"  {t}: {count:,}")
        con.close()
    finally:
        con.close()

    zst = out.with_suffix(".duckdb.zst")
    print(f"compressing -> {zst} (a while)")
    r = subprocess.run(["zstd", "-9", "-T0", "--rm", str(out), "-o", str(zst)], capture_output=True, text=True)
    if r.returncode != 0:
        print("zstd failed (install it, e.g. 'sudo apt install zstd'):")
        print(r.stderr)
        return
    print(f"bundle ready: {zst}  ({zst.stat().st_size / 1e9:.2f} GB)")
    print()
    print("upload it to a GitHub Release; users then run:")
    print(f"    zstd -d {zst.name} -o data/canopener.duckdb")


def _sha256_file(p: pathlib.Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_pieces(args):
    """Split the database into one compressed .duckdb per source — the release
    pieces the Data screen downloads — plus the manifests that record each
    piece's file, size, sha256 and record counts."""
    import datetime
    import subprocess

    import duckdb

    db = args.db or "data/canopener.duckdb"
    tag = args.tag or datetime.date.today().isoformat()
    outdir = pathlib.Path(args.out) if args.out else pathlib.Path("data/pieces")
    outdir.mkdir(parents=True, exist_ok=True)

    schema = (pathlib.Path(__file__).parent / "schema.sql").read_text()
    idx_pos = schema.index("CREATE INDEX")
    tables_sql, indexes_sql = schema[:idx_pos], schema[idx_pos:]

    def exec_script(c, sql):
        for stmt in sql.split(";"):
            if stmt.strip():
                c.execute(stmt)

    ref = duckdb.connect(db, read_only=True)
    sources = [r[0] for r in ref.execute("SELECT source_id FROM sources ORDER BY source_id").fetchall()]
    withrec = dict(ref.execute("SELECT source_id, COUNT(*) FROM records GROUP BY source_id").fetchall())
    ref_men = dict(ref.execute(
        "SELECT r.source_id, COUNT(*) FROM entity_mentions em "
        "JOIN records r ON r.record_id = em.record_id GROUP BY r.source_id"
    ).fetchall())
    ref.close()

    pieces = []
    for i, sid in enumerate(sources, 1):
        if sid not in withrec:
            continue
        zst = outdir / f"canopener-{tag}-{sid}.duckdb.zst"
        if zst.exists() and not args.force:
            print(f"[{i:2}/{len(sources)}] {sid:20} SKIP (exists — use --force to rebuild)")
        else:
            raw = zst.with_name(zst.name[:-len(".zst")])
            con = duckdb.connect(str(raw))
            try:
                con.execute(f"ATTACH '{db}' AS src (READ_ONLY)")
                exec_script(con, tables_sql)
                con.execute(f"INSERT INTO records SELECT * FROM src.records WHERE source_id = '{sid}'")
                con.execute(f"CREATE TEMP TABLE rec_ids AS SELECT record_id FROM src.records WHERE source_id = '{sid}'")
                con.execute(
                    "INSERT INTO entity_mentions SELECT em.* FROM src.entity_mentions em "
                    "WHERE em.record_id IN (SELECT record_id FROM rec_ids)"
                )
                con.execute(f"INSERT INTO sources SELECT * FROM src.sources WHERE source_id = '{sid}'")
                exec_script(con, indexes_sql)
                nrec = con.execute("SELECT COUNT(*) FROM records").fetchone()[0]
                nmen = con.execute("SELECT COUNT(*) FROM entity_mentions").fetchone()[0]
                con.execute("DETACH src")
            finally:
                con.close()
            r = subprocess.run(["zstd", "-9", "-T0", "--rm", str(raw), "-o", str(zst)], capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(f"zstd failed for {sid}: {r.stderr}")
            print(f"[{i:2}/{len(sources)}] {sid:20} {nrec:>10,} rec  {nmen:>12,} men  {zst.stat().st_size/1e6:8.1f} MB zst")
        pieces.append({
            "source_id": sid, "file": zst.name, "sha256": _sha256_file(zst),
            "size": zst.stat().st_size, "records": withrec[sid], "mentions": ref_men.get(sid, 0),
        })

    pieces.sort(key=lambda x: x["source_id"])
    (outdir / "manifest.json").write_text(
        json.dumps({"date": tag, "pieces": pieces}, indent=2) + "\n"
    )
    core_manifest = {
        "tag": tag, "repo": "shreddybear/CanOpener",
        "pieces": {p["source_id"]: {k: p[k] for k in ("file", "size", "sha256", "records", "mentions")} for p in pieces},
    }
    (pathlib.Path(__file__).parent / "pieces.json").write_text(json.dumps(core_manifest, indent=2) + "\n")

    tot_rec = sum(p["records"] for p in pieces)
    tot_men = sum(p["mentions"] for p in pieces)
    tot_zst = sum(p["size"] for p in pieces)
    print(f"\n{len(pieces)} pieces -> {outdir}  ({tot_rec:,} records, {tot_men:,} mentions, {tot_zst/1e9:.2f} GB compressed)")
    print(f"manifests: {outdir / 'manifest.json'} and core/pieces.json")
    print("upload every .duckdb.zst to the GitHub release; the app downloads them per source.")


if __name__ == "__main__":
    main(sys.argv[1:])
