"""Refresh a source from the latest official file.

The interactive portals are bot-walled from many machines, but the official
files behind them are published (and periodically archived). So "current"
data can still be pulled: fetch the newest official file, and merge only the
rows that are new — existing records are untouched, nothing is re-ingested.

Freshness is bounded by how often the archive crawls the file (typically a
few days). Provenance of each new record reflects exactly where it came
from (bulk_live if the live host answered, bulk_archived otherwise).
"""
import datetime
import re
import zipfile

from . import setup as _s

REG_ZIP = "https://lobbycanada.gc.ca/media/zwcjycef/registrations_enregistrements_ocl_cal.zip"
MCR_SEARCH = "Lobbying Communications and Meeting Reports"


def latest_wayback_200(url: str) -> str | None:
    """URL of the most recent archived copy of `url` that returned 200."""
    import urllib.parse

    q = (
        "http://web.archive.org/cdx/search/cdx?url=" + urllib.parse.quote(url, safe="")
        + "&fl=timestamp&filter=statuscode:200&limit=-10"
    )
    try:
        lines = _s._get(q, timeout=60).decode("utf-8", "ignore").splitlines()
    except Exception:
        return None
    best = None
    for line in lines:
        ts = line.split(" ")[0]
        if re.fullmatch(r"\d{14}", ts):
            best = ts  # rows are time-ordered; keep the newest
    return f"http://web.archive.org/web/{best}id_/{url}" if best else None


def _snap_from_wb(wb: str) -> str:
    m = re.search(r"/web/(\d{14})id_/", wb)
    ts = m.group(1)
    return f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}T{ts[8:10]}:{ts[10:12]}:{ts[12:14]}"


def _fetch_latest(url: str, print=print):
    """Download `url` from the live host, falling back to the archive.

    Returns (bytes, snapshot_at_iso, fetch_method).
    """
    try:
        data = _s._get(url, timeout=1800)
        print(f"  fetched live from {url[:80]}")
        return data, datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "bulk_live"
    except Exception as e:
        print(f"  live host blocked ({type(e).__name__}); using the latest archived copy")
    wb = latest_wayback_200(url)
    if not wb:
        raise RuntimeError(f"live host blocked and no archived copy of {url}")
    data = _s._get(wb, timeout=3600)
    return data, _snap_from_wb(wb), "bulk_archived"


def _mcr_zip_url(print=print) -> str:
    """Official MC&R export (zip) via the open-data catalog, as in setup."""
    import json
    import urllib.parse

    d = json.loads(_s._get(
        "https://open.canada.ca/data/api/3/action/package_search?q="
        + urllib.parse.quote(MCR_SEARCH) + "&rows=5", timeout=30))
    for pkg in d["result"]["results"]:
        show = json.loads(_s._get(f"https://open.canada.ca/data/api/3/action/package_show?id={pkg['id']}", timeout=30))
        for r in show["result"]["resources"]:
            name = (r.get("name") or "").lower()
            if "dictionary" in name:
                continue
            fmt = (r.get("format") or "").lower()
            url = (r.get("url") or "").lower()
            if fmt == "csv" or url.endswith(".csv") or url.endswith(".zip"):
                print(f"  MC&R dataset: {show['result']['title']}")
                return r["url"]
    raise RuntimeError("MC&R dataset resource not found")


def _touch_source(con, source_id: str, total: int) -> None:
    con.execute(
        "UPDATE sources SET records_total = ?, last_ingest_at = now() WHERE source_id = ?",
        [total, source_id],
    )


def load_only_new(con, connector) -> None:
    """Run an only_new load as one transaction, the way
    ConnectorBase.ingest does. A failure mid-load rolls back the whole
    thing — records never arrive without their mentions, and the
    next update's only_new filter never skips them for good. After the
    commit, the source's fresh norms land in entity_norms (B5)."""
    con.execute("BEGIN TRANSACTION")
    try:
        connector.load(con)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    from core import db as dbmod

    dbmod.sync_entity_norms_for_source(con, connector.SPEC.source_id)


def update_lobbying_mcr(base_dir, con, print=print) -> dict:
    import pathlib

    url = _mcr_zip_url(print)
    print(f"  lobbying_mcr: {url}")
    data, snap, fm = _fetch_latest(url, print=print)
    dest = pathlib.Path(base_dir) / "update_lobbying_mcr"
    dest.mkdir(parents=True, exist_ok=True)
    zpath = dest / "mcr.zip"
    zpath.write_bytes(data)
    with zipfile.ZipFile(zpath) as z:
        z.extractall(dest)
    from connectors.lobbying import LobbyingMcrConnector

    before = con.execute("SELECT COUNT(*) FROM records WHERE source_id='lobbying_mcr'").fetchall()[0][0]
    load_only_new(con, LobbyingMcrConnector(str(dest), mirror_url=url, snapshot_at=snap, fetch_method=fm, only_new=True))
    after = con.execute("SELECT COUNT(*) FROM records WHERE source_id='lobbying_mcr'").fetchall()[0][0]
    _touch_source(con, "lobbying_mcr", after)
    return {"source": "lobbying_mcr", "new_records": after - before,
            "snapshot_at": snap, "via": "live" if fm == "bulk_live" else "archived"}


def update_lobbying_reg(base_dir, con, print=print) -> dict:
    import pathlib

    print(f"  lobbying_reg: {REG_ZIP}")
    data, snap, fm = _fetch_latest(REG_ZIP, print=print)
    dest = pathlib.Path(base_dir) / "update_lobbying_reg"
    dest.mkdir(parents=True, exist_ok=True)
    zpath = dest / "registrations.zip"
    zpath.write_bytes(data)
    with zipfile.ZipFile(zpath) as z:
        z.extractall(dest)
    from connectors.lobbying_reg import LobbyingRegConnector

    before = con.execute("SELECT COUNT(*) FROM records WHERE source_id='lobbying_reg'").fetchall()[0][0]
    load_only_new(con, LobbyingRegConnector(str(dest), mirror_url=REG_ZIP, snapshot_at=snap, fetch_method=fm, only_new=True))
    after = con.execute("SELECT COUNT(*) FROM records WHERE source_id='lobbying_reg'").fetchall()[0][0]
    _touch_source(con, "lobbying_reg", after)
    return {"source": "lobbying_reg", "new_records": after - before,
            "snapshot_at": snap, "via": "live" if fm == "bulk_live" else "archived"}


UPDATABLE = {
    "lobbying_mcr": update_lobbying_mcr,
    "lobbying_reg": update_lobbying_reg,
}
