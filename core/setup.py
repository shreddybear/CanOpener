from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import time
import urllib.parse
import urllib.request

import duckdb


def _get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (CanOpener setup)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _get_to_file(url: str, path: pathlib.Path, timeout: int, expect_zip: bool = False) -> int:
    """Stream url straight to disk — the full body never sits in RAM.

    The download lands in a .part sibling and is renamed into place only
    once it is complete, so a crashed or truncated download can never leave
    a partial file at the final name (which the cache check would trust).
    A stale .part from an earlier crash is simply overwritten. Returns the
    byte count written.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (CanOpener setup)"})
    n = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
            # A host that drops the connection mid-body does not raise —
            # urllib just stops yielding. The declared length is the only
            # way to notice a silent truncation.
            declared = r.headers.get("Content-Length")
            declared = int(declared) if declared else None
            head = r.read(4)
            if expect_zip and head not in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
                raise RuntimeError(f"not a zip (head {head!r} — likely a bot-wall page)")
            f.write(head)
            n += len(head)
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                n += len(chunk)
            if declared is not None and n < declared:
                raise ConnectionError(f"truncated download: {n:,} of {declared:,} bytes")
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    os.replace(part, path)
    return n


def _wayback(url: str) -> str | None:
    try:
        d = json.loads(_get("http://archive.org/wayback/available?url=" + urllib.parse.quote(url, safe=""), timeout=30))
        s = d.get("archived_snapshots", {}).get("closest")
        return s["url"] if s else None
    except Exception:
        return None


def _save(data: bytes, path: pathlib.Path) -> None:
    # .part + rename: a crash mid-write never leaves a partial file at the
    # final name, which the cache check would otherwise trust.
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.replace(part, path)


def _ckan_resource(dataset_id: str, prefer_name: str) -> str | None:
    """Find a dataset's main file. Tries an exact display-name match, then a
    URL-suffix match (display names get reworded; the file name usually
    doesn't), then the first bulk resource — skipping 'Nothing to Report'
    style supplements, which have a different schema."""
    d = json.loads(_get(f"https://open.canada.ca/data/api/3/action/package_show?id={dataset_id}", timeout=30))
    res = d["result"]["resources"]
    for r in res:
        if (r.get("name") or "").lower() == prefer_name.lower():
            return r["url"]
    for r in res:
        if (r.get("url") or "").split("/")[-1].lower() == prefer_name.lower():
            return r["url"]
    cands = [
        r for r in res
        if (r.get("format") or "").upper() in ("CSV", "ZIP")
        and "nothing to report" not in (r.get("name") or "").lower()
    ]
    if cands:
        return cands[0]["url"]
    return None


def _retry(fn, attempts: int = 3, pause: float = 5.0):
    """Run fn() with retries — archive.org and gov hosts flap under load."""
    last = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:
            last = e
            if i < attempts - 1:
                time.sleep(pause * (i + 1))
    raise last


def _estimates_archive_listing() -> dict[str, dict[str, str]]:
    """Archived estimates CSVs, per fiscal year, in ONE parent-prefix query.

    The government has deleted several years' CSVs from canada.ca while the
    catalogue pages keep advertising them, so deleted files come back from the
    Internet Archive. Per-fiscal-year prefix scans of this deep canada.ca path
    are broken on the archive's side (server-side timeouts / empty responses),
    but the parent prefix (all years at once) works and is small. Returns
    {fy: {filename: snapshot_url}}; transient IA outages get retried.
    """
    import urllib.parse as _up

    url = ("http://web.archive.org/cdx/search/cdx?" + _up.urlencode({
        "url": "www.canada.ca/content/dam/tbs-sct/documents/planned-government-spending/main-estimates/",
        "matchType": "prefix",
        "fl": "timestamp,original",
        "filter": "statuscode:200",
        "collapse": "urlkey",
        "limit": "2000",
    }))
    def _fetch_listing() -> str:
        # The archive's outage page is served with HTTP 200 — detect it by
        # content and retry, instead of treating it as an empty listing.
        # Empty responses under load are the same failure mode.
        raw = _get(url, timeout=180).decode("utf-8", "ignore")
        if not raw.strip() or "Temporarily Offline" in raw or raw.lstrip().startswith("<"):
            raise RuntimeError("wayback empty/offline response")
        lines = [l for l in raw.strip().splitlines() if l.strip()]
        if len(lines) < 20:
            raise RuntimeError(f"wayback listing too small ({len(lines)} lines)")
        return raw

    raw = _retry(_fetch_listing, attempts=5, pause=10.0)
    out: dict[str, dict[str, str]] = {}
    for line in raw.strip().splitlines():
        parts = line.split(" ", 1)
        if len(parts) != 2:
            continue
        ts, orig = parts
        if not orig.lower().endswith(".csv"):
            continue
        rest = orig.split("/main-estimates/")[-1]
        if "/" not in rest:
            continue
        fy, fname = rest.split("/", 1)
        if not re.fullmatch(r"\d{4}-\d{2}", fy):
            continue
        # latest snapshot wins (CDX is time-ascending; later lines overwrite)
        out.setdefault(fy, {})[fname] = f"http://web.archive.org/web/{ts}id_/{orig}"
    return out


def _maybe_gunzip(data: bytes) -> bytes:
    """Wayback sometimes serves captures gzip-compressed; the header check
    decompresses in memory, so save must too — or the raw gzip bytes get
    cached as if they were CSV."""
    import gzip

    if data[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(data)
        except OSError:
            pass
    return data


def _looks_csv(data: bytes) -> bool:
    """True if data is a real CSV, not an HTML interstitial (Wayback's
    'snapshot unavailable' page arrives with HTTP 200) or gzip-wrapped junk.
    Tolerates CRLF line endings and cp1252 high bytes (en-dashes) — gov
    files ship in both shapes."""
    import gzip

    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except OSError:
            return False
    head = data[:400].lower()
    if b"<html" in head or b"<!doctype" in head or b"wayback machine" in head:
        return False
    first = data.split(b"\n", 1)[0]
    if b"," not in first:
        return False
    # reject binary/control-char junk (tab, LF, CR are fine; nothing else below 32)
    bad = sum(1 for b in first[:100] if b < 9 or (13 < b < 32) or b == 127)
    return bad <= len(first[:100]) // 10


def _estimates_captures(path_url: str) -> list[str]:
    """Every archived snapshot of one estimates file (newest first)."""
    import urllib.parse as _up

    u = ("http://web.archive.org/cdx/search/cdx?" + _up.urlencode({
        "url": path_url,
        "fl": "timestamp,original",
        "filter": "statuscode:200",
        "limit": "20",
    }))
    raw = _retry(lambda: _get(u, timeout=60).decode("utf-8", "ignore"), attempts=3, pause=5.0)
    snaps: list[str] = []
    for line in raw.strip().splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2:
            snaps.append(parts[0])
    snaps.sort(reverse=True)
    return snaps


def fetch_estimates(dest: pathlib.Path, print=print) -> pathlib.Path:
    """Main & transfer estimates + detail files, 2021-22 to present.

    The live files on canada.ca time out from most networks, and per-year
    prefix scans of this deep path are broken on the archive's side — so the
    corpus comes from ONE parent-prefix listing (all years, short-form
    directories like 2021-22/), then per-file snapshot fetches with a
    newest-first fallback across captures when one snapshot is flaky.
    """
    dest.mkdir(parents=True, exist_ok=True)
    year = time.localtime().tm_year
    cur_fy = f"{year}-{year + 1}" if time.localtime().tm_mon >= 4 else f"{year - 1}-{year}"
    all_kinds = (
        ("org", ["organization-summary.csv", "main-estimates.csv"]),
        ("transfer", ["transfer-payments.csv"]),
        ("so", ["budgetary-expenditures-standard-object.csv"]),
        ("statutory", ["statutory-forecasts.csv"]),
        ("purpose", ["expenditures-purpose.csv"]),
    )
    try:
        listing = _estimates_archive_listing()
    except Exception as e:
        raise RuntimeError(f"estimates: archive listing failed: {e}") from e
    cur_short = f"{cur_fy[:4]}-{cur_fy[5:7]}"
    fys = [fy for fy in sorted(listing) if "2021-22" <= fy <= cur_short]
    if not fys:
        raise RuntimeError("estimates: archive listing has no usable fiscal years")
    for fy in fys:  # fy = short form (2021-22); archive dirs use it
        fy_long = f"{fy[:4]}-{int(fy[5:7]) + 1970}"  # 2021-2022 — live site dir form
        files = listing[fy]
        base = f"https://www.canada.ca/content/dam/tbs-sct/documents/planned-government-spending/main-estimates/{fy_long}"
        kinds = all_kinds if fy >= "2022-23" else all_kinds[:2]
        live_dead = False
        for kind, names in kinds:
            out = dest / f"{kind}-{fy}.csv"
            if out.exists() and out.stat().st_size > 1000:
                print(f"  estimates {fy} {kind}: cached")
                continue
            got = False
            if not live_dead:
                for nm in names:
                    try:
                        data = _get(base + "/" + nm, timeout=15)
                    except Exception:
                        live_dead = True
                        break
                    if _looks_csv(data):
                        _save(_maybe_gunzip(data), out)
                        got = True
                        break
            if not got:
                # archived names: 2021-22 uses a fiscal-year prefix in the
                # filename; later years don't. Snapshot picks: per-file point
                # query (newest first) — collapse=urlkey's single pick can be
                # an old capture that serves an interstitial.
                cands = []
                for nm in names:
                    cands += [nm, f"{fy}-{nm}"]
                for nm in [nm for nm in cands if nm in files]:
                    if got:
                        break
                    aurl = f"https://www.canada.ca/content/dam/tbs-sct/documents/planned-government-spending/main-estimates/{fy}/{nm}"
                    try:
                        snaps = [f"http://web.archive.org/web/{ts}id_/{aurl}"
                                 for ts in _estimates_captures(aurl)[:4]]
                    except Exception:
                        snaps = []
                    snaps = snaps or [files[nm]]
                    for snap in snaps:
                        try:
                            data = _retry(lambda s=snap: _get(s, timeout=120), attempts=2, pause=5.0)
                            if _looks_csv(data):
                                _save(_maybe_gunzip(data), out)
                                got = True
                                break
                        except Exception:
                            continue
            print(f"  estimates {fy} {kind}: {'ok' if got else 'FAILED (will be skipped)'}")
    return dest


def _cached(file: pathlib.Path, min_bytes: int, what: str, print=print) -> bool:
    if file.exists() and file.stat().st_size >= min_bytes:
        print(f"  {what}: using cached {file.name} ({file.stat().st_size / 1e6:,.0f} MB)")
        return True
    return False


def fetch_grants(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    if _cached(dest / "grants.csv", 500_000_000, "grants", print):
        return dest
    url = _ckan_resource("432527ab-7aac-45b5-81d6-7597107a7013", "grants.csv") or \
        _ckan_resource("432527ab-7aac-45b5-81d6-7597107a7013", "CSV")
    if not url:
        raise RuntimeError("grants resource not found on CKAN")
    print(f"  grants: downloading {url} (~2.5 GB, a while)")
    _get_to_file(url, dest / "grants.csv", timeout=3600)
    return dest


def fetch_travel(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    if _cached(dest / "travelq.csv", 10_000_000, "travel", print):
        return dest
    url = _ckan_resource("009f9a49-c2d9-4d29-a6d4-1a228da335ce", "travelq.csv")
    if not url:
        raise RuntimeError("travel resource not found on CKAN")
    print(f"  travel: downloading {url}")
    _get_to_file(url, dest / "travelq.csv", timeout=1800)
    return dest


def fetch_contracts(dest: pathlib.Path, print=print) -> pathlib.Path:
    """CanadaBuys contract history. The single cbcomplete.csv was retired; the
    history is now two files: 2023-06-01 onwards (the 'complete' file) plus the
    legacy 2009-01 to 2023-05 (pre-CanadaBuys) file. Same schema, same host."""
    dest.mkdir(parents=True, exist_ok=True)
    files = [
        ("contractHistory_cbcomplete.csv", "contractHistoryComplete-contratsOctroyesComplet.csv", 1_000_000),
        ("contractHistory_legacy_2009_2023.csv", "2009-2023-contractHistoryHistorical-contratsOctroyesHistorique.csv", 100_000_000),
    ]
    for out_name, remote_name, min_bytes in files:
        if _cached(dest / out_name, min_bytes, f"contracts {out_name}", print):
            continue
        url = f"https://canadabuys.canada.ca/opendata/pub/{remote_name}"
        print(f"  contracts: downloading {remote_name}")
        _get_to_file(url, dest / out_name, timeout=3600)
    return dest


def fetch_contracts_pd(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    if _cached(dest / "contracts.csv", 10_000_000, "contracts_pd", print):
        return dest
    url = _ckan_resource("d8f85d91-7dec-4fd1-8055-483b77225d8b", "contracts.csv") or \
        _ckan_resource("d8f85d91-7dec-4fd1-8055-483b77225d8b", "Contracts over $10,000")
    if not url:
        raise RuntimeError("proactive-disclosure contracts resource not found on CKAN")
    print(f"  contracts_pd: downloading {url}")
    _get_to_file(url, dest / "contracts.csv", timeout=3600)
    return dest


def fetch_ogc_catalog(dest: pathlib.Path, print=print) -> pathlib.Path:
    """Enumerate every dataset in the Open Government Catalogue (CKAN)."""
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / "ogc-packages.json"
    if out.exists() and out.stat().st_size > 100000:
        print("  ogc_catalog: using cached catalogue")
        return dest
    packages = []
    start = 0
    page = 1
    total = None
    while True:
        url = f"https://open.canada.ca/data/api/3/action/package_search?rows=1000&start={start}"
        d = json.loads(_get(url, timeout=180))
        results = d["result"]["results"]
        total = d["result"]["count"]
        if not results:
            break
        packages.extend(results)
        print(f"  ogc_catalog: page {page} ({len(packages)}/{total})")
        if total is not None and len(packages) >= total:
            break
        start += len(results)
        page += 1
        time.sleep(0.4)
    slim = []
    for p in packages:
        lic = p.get("license_title")
        if not lic and isinstance(p.get("license"), dict):
            lic = p.get("license", {}).get("title")
        slim.append(
            {
                "id": p.get("id"),
                "title": p.get("title"),
                "notes": (p.get("notes") or "")[:600],
                "organization": (p.get("organization") or {}).get("title"),
                "modified": p.get("metadata_modified"),
                "created": p.get("metadata_created"),
                "tags": [t.get("display_name") for t in p.get("tags", [])][:12],
                "n_resources": len(p.get("resources", [])),
                "license": lic,
            }
        )
    _save(json.dumps(slim).encode("utf-8"), out)
    print(f"  ogc_catalog: {len(slim)} datasets")
    return dest


def fetch_statscan(dest: pathlib.Path, print=print) -> pathlib.Path:
    """Every Statistics Canada dataset.

    The Stats Can site itself is WAF-walled, so the catalogue is built from the
    authoritative open CKAN mirror: the Stats Can organization's datasets are a
    clean subset of the Open Government Catalogue. We filter the OGC catalogue
    (already enumerated by fetch_ogc_catalog) to the Statistics Canada org.
    """
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / "statscan-packages.json"
    if out.exists() and out.stat().st_size > 100000:
        print("  statscan: using cached catalogue")
        return dest
    ogc_file = dest.parent / "ogc_catalog" / "ogc-packages.json"
    if not ogc_file.exists():
        print("  statscan: no OGC cache — enumerating the Open Government Catalogue first")
        fetch_ogc_catalog(dest.parent / "ogc_catalog", print=print)
    all_pkgs = json.loads(ogc_file.read_bytes().decode("utf-8", "ignore"))
    slim = []
    for p in all_pkgs:
        org = (p.get("organization") or "")
        if "statistics canada" not in org.lower():
            continue
        slim.append(
            {
                "id": p.get("id"),
                "title": p.get("title"),
                "notes": (p.get("notes") or "")[:600],
                "organization": org or "Statistics Canada",
                "modified": p.get("modified"),
                "created": p.get("created"),
                "subject": "",
                "tags": (p.get("tags") or [])[:16],
                "n_resources": p.get("n_resources") or 0,
                "license": p.get("license"),
            }
        )
    _save(json.dumps(slim).encode("utf-8"), out)
    print(f"  statscan: {len(slim)} datasets (filtered from {len(all_pkgs)} OGC datasets)")
    return dest


def fetch_briefing_notes(dest: pathlib.Path, print=print) -> pathlib.Path:
    """Proactive Disclosure — Briefing Note Titles and Numbers (central list).

    Find the dataset on the open CKAN portal, grab the briefingt.csv resource
    (the /download/ URL redirects to a signed blob), and save it."""
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / "briefing_notes.csv"
    if out.exists() and out.stat().st_size > 1000000:
        print("  briefing_notes: using cached central list")
        return dest
    d = json.loads(_get("https://open.canada.ca/data/api/3/action/package_search?q=Briefing%20Note%20Titles%20and%20Numbers&rows=5", timeout=60))
    url = None
    for p in d["result"]["results"]:
        for r in p.get("resources", []):
            name = (r.get("name") or "").lower()
            if (r.get("format") or "").upper() == "CSV" and ("briefingt" in name or "briefing" in name):
                url = r.get("url")
                break
        if url:
            break
    if not url:
        raise SystemExit("briefing_notes: could not find the central briefing-notes CSV on the open portal")
    data = _get(url, timeout=180)
    # If we got an HTML redirect page instead of the CSV, follow it.
    if data[:15].lstrip().lower().startswith(b"<!doctype") or b"Redirecting" in data[:2000]:
        m = re.search(rb'<a href="([^"]+)"', data)
        if m:
            import urllib.parse as _up
            blob = _up.unquote(m.group(1).decode())
            data = _get(blob, timeout=180)
    _save(data, out)
    print(f"  briefing_notes: {len(data)} bytes ({data.count(chr(10).encode())} lines)")
    return dest


def fetch_news(dest: pathlib.Path, print=print) -> pathlib.Path:
    """Pull the current-affairs RSS feeds into news.json (one pass, replace)."""
    from connectors.news import FEEDS as NEWS_FEEDS, _feed_items

    dest.mkdir(parents=True, exist_ok=True)
    arts: list[dict] = []
    for outlet, url in NEWS_FEEDS:
        try:
            data = _get(url, timeout=60)
            items = _feed_items(data, limit=40)
            for it in items:
                it["outlet"] = outlet
                arts.append(it)
            print(f"  news: {outlet} -> {len(items)} items")
        except Exception as e:
            print(f"  news: {outlet} FAILED ({str(e)[:50]})")
        time.sleep(0.4)
    _save(json.dumps(arts).encode("utf-8"), dest / "news.json")
    return dest


def fetch_ati(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    if _cached(dest / "ati-all.csv", 1_000_000, "ati", print):
        return dest
    url = _ckan_resource("0797e893-751e-4695-8229-a5066e4fe43c", "ati-all.csv") or \
        _ckan_resource("0797e893-751e-4695-8229-a5066e4fe43c", "CSV")
    if not url:
        raise RuntimeError("ATIP completed-summaries resource not found on CKAN")
    print(f"  ati: downloading {url}")
    _get_to_file(url, dest / "ati-all.csv", timeout=1800)
    return dest


def fetch_elections(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    if _cached(dest / "PoliticalFinance" / "od_cntrbtn_audt_e.csv", 10_000_000, "elections", print) or \
            any(f.stat().st_size > 10_000_000 for f in dest.glob("**/od_cntrbtn_audt_e.csv")):
        return dest
    url = "https://www.elections.ca/Results/FinancialDisclosures/ElectionAudits/OddfIn/od_cntrbtn_audt_e.zip"
    print(f"  elections: downloading {url}")
    _get_to_file(url, dest / "od_cntrbtn_audt_e.zip", timeout=1800, expect_zip=True)
    import zipfile

    with zipfile.ZipFile(dest / "od_cntrbtn_audt_e.zip") as z:
        z.extractall(dest)
    return dest


def fetch_lobbying(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    from connectors.lobbying import FILES as MC_FILES

    if all((dest / nm).exists() and (dest / nm).stat().st_size > 1000 for nm in MC_FILES.values()):
        print(f"  lobbying: using cached extracted CSVs ({len(MC_FILES)} files)")
        return dest
    d = json.loads(_get("https://open.canada.ca/data/api/3/action/package_search?q=" +
                        urllib.parse.quote("Lobbying Communications and Meeting Reports") + "&rows=5", timeout=30))
    url = None
    for pkg in d["result"]["results"]:
        show = json.loads(_get(f"https://open.canada.ca/data/api/3/action/package_show?id={pkg['id']}", timeout=30))
        for r in show["result"]["resources"]:
            name = (r.get("name") or "").lower()
            if "dictionary" in name:
                continue
            fmt = (r.get("format") or "").lower()
            u = (r.get("url") or "").lower()
            if fmt == "csv" or u.endswith(".csv") or u.endswith(".zip"):
                url = r["url"]
                break
        if url:
            break
    if not url:
        raise RuntimeError("lobbying MC&R resource not found")

    def attempt(u: str) -> None:
        _get_to_file(u, dest / "mcr.zip", timeout=3600, expect_zip=True)
        import zipfile

        with zipfile.ZipFile(dest / "mcr.zip") as z:
            z.extractall(dest)

    print(f"  lobbying: downloading ({url[:70]}…)")
    try:
        attempt(url)
        return dest
    except Exception as e:
        # the archived copy is a fallback — looking it up before the live
        # attempt is a wasted round trip when the live host answers
        if "lobbycanada.gc.ca" not in url:
            raise
        wb = _wayback(url)
        if not wb:
            raise
        print(f"  lobbying: live host failed ({type(e).__name__}); using the latest archived copy")
        attempt(wb)
        return dest


def fetch_lobbying_reg(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    if _cached(dest / "Registration_PrimaryExport.csv", 1_000_000, "lobbying_reg", print):
        return dest
    url = "https://lobbycanada.gc.ca/media/zwcjycef/registrations_enregistrements_ocl_cal.zip"

    def attempt(u: str) -> None:
        _get_to_file(u, dest / "registrations.zip", timeout=1800, expect_zip=True)
        import zipfile

        with zipfile.ZipFile(dest / "registrations.zip") as z:
            z.extractall(dest)

    print(f"  lobbying_reg: downloading ({url[:70]}…)")
    try:
        attempt(url)
        return dest
    except Exception as e:
        # the archived copy is a fallback — only asked for when the live
        # host actually fails
        wb = _wayback(url)
        if not wb:
            raise
        print(f"  lobbying_reg: live host failed ({type(e).__name__}); using the latest archived copy")
        attempt(wb)
        return dest


def _ckan_resource_url(dataset_id: str, name_prefix: str) -> str | None:
    """The resource's download URL by display-name prefix (names survive CKAN
    re-publishes; resource ids and '/download/x' paths do not)."""
    d = json.loads(_get(f"https://open.canada.ca/data/api/3/action/package_show?id={dataset_id}", timeout=30))
    for r in d["result"]["resources"]:
        if (r.get("name") or "").startswith(name_prefix):
            return r["url"]
    return None


def fetch_elections_results(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    # 43rd/44th: Elections Canada datasets 'Official Voting Results' —
    # Table 11 (results by district) + Table 12 (candidates by district).
    tables = {
        "44": "065439a9-c194-4259-9c95-245a852be4a1",
        "43": "199e5070-2fd5-49d3-aa21-aece08964d18",
    }
    for n, did in tables.items():
        for fname, prefix in (
            (f"results-{n}th.csv", "Table 11:"),
            (f"candidates-{n}th.csv", "Table 12:"),
        ):
            if _cached(dest / fname, 1000, f"elections_results {fname}", print):
                continue
            url = _ckan_resource_url(did, prefix)
            if not url:
                print(f"  elections_results {fname}: resource not found — skipped")
                continue
            print(f"  elections_results: {fname}")
            _get_to_file(url, dest / fname, timeout=600)
    base42 = "https://www.elections.ca/res/rep/off/ovr2015app/41/data_donnees/"
    if not _cached(dest / "results-42th.csv", 1000, "elections_results results-42th", print):
        _get_to_file(base42 + "table_tableau11.csv", dest / "results-42th.csv", timeout=600)
    if not _cached(dest / "candidates-42th.csv", 1000, "elections_results candidates-42th", print):
        _get_to_file(base42 + "table_tableau12.csv", dest / "candidates-42th.csv", timeout=600)
    print("  elections_results: done (42th from elections.ca)")
    return dest


def fetch_spend(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    if not _cached(dest / "ad.csv", 1000, "spend ad", print):
        print("  spend: advertising by institution (live tpsgc host)")
        _get_to_file("https://donnees-data.tpsgc-pwgsc.gc.ca/bi1/depenseorganisation-expenditureinstitution/depenseorganisation-expenditureinstitution.csv", dest / "ad.csv", timeout=600)
    if not (dest / "depenses-tous-spend-all.csv").exists() and \
            not _cached(dest / "spend-all.zip", 1_000_000, "spend spend-all", print):
        print("  spend: all government spending FY2010-2014 (~8 MB zip)")
        _get_to_file("https://donnees-data.tpsgc-pwgsc.gc.ca/ba2/depense-spend/depenses-tous-spend-all.zip", dest / "spend-all.zip", timeout=1800, expect_zip=True)
    return dest


BILL_SESSIONS = [
    "37-1", "37-2", "37-3",
    "38-1", "38-2",
    "39-1", "39-2",
    "40-1", "40-2", "40-3",
    "41-1", "41-2", "41-3",
    "42-1", "42-2", "42-3",
    "43-1",
    "44-1", "44-2", "44-3",
    "45-1",
]


def fetch_bills(dest: pathlib.Path, print=print) -> pathlib.Path:
    """LegisInfo bills feed — one JSON per parliament-session, 2001 to present."""
    dest.mkdir(parents=True, exist_ok=True)
    got = 0
    for ps in BILL_SESSIONS:
        out = dest / f"{ps}.json"
        if out.exists() and out.stat().st_size > 1000:
            got += 1
            continue
        try:
            data = _get(f"https://www.parl.ca/legisinfo/en/bills/json?parlsession={ps}", timeout=120)
            if data.lstrip().startswith(b"["):
                _save(data, out)
                got += 1
                print(f"  bills {ps}: ok")
            else:
                print(f"  bills {ps}: unexpected payload")
        except Exception as e:
            print(f"  bills {ps}: FAILED ({str(e)[:60]})")
        time.sleep(1)
    if got == 0:
        raise RuntimeError("bills: no session fetched")
    return dest


BA1 = "https://donnees-data.tpsgc-pwgsc.gc.ca/ba1"


def fetch_intl_loans(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / "loans.csv"
    data = _get(BA1 + "/pretplaceavance-loaninvestadvance/pretplaceavance-loaninvestadvance.csv", timeout=300)
    _save(data, out)
    print(f"  intl_loans: {len(data):,} bytes")
    return dest


def fetch_intl_obligations(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / "obligations.csv"
    data = _get(BA1 + "/obligationscontractint-Intcontractobligations/obligationscontractint-Intcontractobligations.csv", timeout=120)
    _save(data, out)
    print(f"  intl_obligations: {len(data):,} bytes")
    return dest


def fetch_debt_charges(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / "debt-charges.csv"
    data = _get(BA1 + "/fraisdettepublique-publicdebtcharges/fraisdettepublique-publicdebtcharges.csv", timeout=300)
    _save(data, out)
    print(f"  debt_charges: {len(data):,} bytes")
    return dest


ODA_STACKED = [
    ("2000", "Country-Data-Stacked-2000-2001.csv"),
    ("2001", "Country-Data-Stacked-2001-2002.csv"),
    ("2002", "Country-Data-Stacked-2002-2003.csv"),
    ("2003", "Country-Data-Stacked-2003-2004.csv"),
    ("2004", "Country-Data-Stacked-2004-2005.csv"),
    ("2005", "Country-Data-Stacked-2005-2006.csv"),
    ("2006", "Country-Data-Stacked-2006-2007.csv"),
    ("2007", "Country-Data-Stacked-2007-2008.csv"),
    ("2008", "Country-Data-Stacked-2008-2009.csv"),
    ("2009", "Country-Data-Stacked-2009-2010.csv"),
    ("2010", "Country-Data-Stacked-2010-2011.csv"),
    ("2011", "Country-Data-Stacked-2011-2012.csv"),
    ("2012", "Country-Data-Stacked-2012-2013.csv"),
    ("2013", "country-stats-2013-2014A.csv"),
    ("2014", "country-opendata-2014-2015A.csv"),
    ("2015", "country-opendata-2015-2016A.csv"),
    ("2016", "country-opendata-2016-2017A.csv"),
]


def _oda_canon(cell: str) -> str:
    cl = cell.strip().lower()
    if "year" in cl or "anne" in cl:
        return "Year"
    if "recipient" in cl or "receveur" in cl:
        return "Recipient_Code"
    if "source" in cl:
        return "Source_Code"
    if "disbursement" in cl or "dbours" in cl:
        return "Disbursement"
    return cell.strip()


def _normalize_oda_header(data: bytes) -> bytes:
    """Re-map the several historical ODA stacked-file header eras to the
    canonical `Year,Source_Code,Recipient_Code,Disbursement` the connector
    expects, dropping trailing empty columns (and their data cells)."""
    if not data:
        return data
    text = data.decode("utf-8", "ignore")
    if "\n" not in text and "\r" not in text:
        return data
    if "\r\n" in text:
        nl = "\r\n"
    elif "\r" in text:
        nl = "\r"
    else:
        nl = "\n"
    header, _, rest = text.partition(nl)
    cells = [c.strip() for c in header.split(",")]
    while cells and cells[-1] == "":
        cells.pop()
    drop = len([c for c in header.split(",")]) - len(cells)
    new_cells = [_oda_canon(c) for c in cells]
    if len(new_cells) < 4:
        return data
    new_header = ",".join(new_cells)
    if drop > 0 and rest:
        body = []
        for row in rest.split(nl):
            if row == "":
                body.append(row)
                continue
            parts = row.split(",")
            if len(parts) > len(new_cells):
                row = ",".join(parts[: len(new_cells)])
            body.append(row)
        rest = nl.join(body)
    return (new_header + nl + rest).encode("utf-8")


def fetch_intl_assistance(dest: pathlib.Path, print=print) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    base = "https://www.international.gc.ca/department-ministere/assets/office_docs"
    for name, out in (("sources.csv", "sources.csv"), ("recipient.csv", "recipient.csv")):
        if not (dest / out).exists():
            _get_to_file(base + "/" + name, dest / out, timeout=120)
    got = 0
    for year, fname in ODA_STACKED:
        out = dest / f"stacked-{year}.csv"
        if out.exists() and out.stat().st_size > 500:
            got += 1
            continue
        try:
            data = _get(base + "/" + fname, timeout=120)
            data = _normalize_oda_header(data)
            if data and b"Recipient_Code" in data[:400]:
                _save(data, out)
                got += 1
            else:
                print(f"  intl_assistance {year}: bad header, skipped")
        except Exception as e:
            print(f"  intl_assistance {year}: FAILED ({str(e)[:60]})")
        time.sleep(0.5)
    if got == 0:
        raise RuntimeError("intl_assistance: no stacked file fetched")
    return dest


def fetch_committee_meetings(dest: pathlib.Path, print=print) -> pathlib.Path:
    """House of Commons committee meetings, current session (daily feed)."""
    import datetime as dt

    dest.mkdir(parents=True, exist_ok=True)
    start = dt.date(2025, 11, 1)
    end = dt.date.today()
    got = cached = empty = failed = 0
    d = start
    while d <= end:
        iso = d.isoformat()
        out = dest / (iso + ".html")
        if out.exists():
            if out.stat().st_size > 200:
                cached += 1
                d += dt.timedelta(days=1)
                continue
            if out.stat().st_size == 0:
                # zero-byte marker: a day confirmed empty by an earlier run
                empty += 1
                d += dt.timedelta(days=1)
                continue
            # smaller than a real page: leftover of a failed fetch, refetch
        try:
            data = _get(f"https://www.ourcommons.ca/Committees/en/FilteredMeetings?meetingDate={iso}", timeout=60)
            if b"no-meetings" not in data[:500]:
                _save(data, out)
                got += 1
            else:
                # zero-byte marker: reruns skip empty days instead of
                # refetching them
                _save(b"", out)
                empty += 1
        except Exception as e:
            if getattr(e, "code", None) in (403, 429):
                time.sleep(45)
                failed += 1
            else:
                time.sleep(3)
                failed += 1
        if (got + cached + empty + failed) % 25 == 0:
            print(f"  committee_meetings: {d} (got={got} cached={cached} empty={empty} fail={failed})")
        time.sleep(0.75)
        d += dt.timedelta(days=1)
    if got + cached + empty == 0:
        raise RuntimeError("committee_meetings: nothing fetched")
    print(f"  committee_meetings: got={got} cached={cached} empty={empty} fail={failed}")
    return dest


HANSARD_SESSIONS = ["401", "402", "403", "411", "412", "413", "421", "431", "441", "442", "443", "451"]


def _hansard_fetch_session(sess: str, dest: pathlib.Path, print=print) -> int:
    import urllib.parse as _up

    try:
        cdx = _get(
            "http://web.archive.org/cdx/search/cdx?" + _up.urlencode({
                "url": f"www.ourcommons.ca/Content/House/{sess}/Debates/",
                "matchType": "prefix",
                "fl": "timestamp,original",
                "filter": "statuscode:200",
                "collapse": "urlkey",
                "limit": "10000",
            }),
            timeout=180,
        ).decode("utf-8", "ignore")
    except Exception as e:
        # Wayback is down — if we already have the local sittings, use them
        # instead of failing the whole source.
        local = [f for f in dest.glob(f"{sess}_HAN*-E.XML") if f.stat().st_size > 1000]
        if local:
            print(f"  hansard {sess}: Wayback unavailable ({str(e)[:30]}) — using {len(local)} local sittings")
            return len(local)
        raise
    sittings: dict[int, str] = {}
    for line in cdx.strip().splitlines():
        parts = line.split(" ")
        if len(parts) < 2:
            continue
        ts, orig = parts[0], parts[1]
        mm = re.search(r"HAN(\d+)-E\.XML$", orig)
        if mm and "/Debates/" in orig:
            sittings[int(mm.group(1))] = ts
    def have(n: int) -> bool:
        p = dest / f"{sess}_HAN{n}-E.XML"
        return p.exists() and p.stat().st_size > 1000

    cached = sum(1 for n in sittings if have(n))
    missing = [n for n in sorted(sittings) if not have(n)]

    def grab(n: int) -> bool:
        path = dest / f"{sess}_HAN{n}-E.XML"
        url = f"http://web.archive.org/web/{sittings[n]}id_/www.ourcommons.ca/Content/House/{sess}/Debates/HAN{n}-E.XML"
        for i in range(3):
            try:
                data = _get(url, timeout=300)
                if b"<?xml" in data[:64]:
                    _save(data, path)
                    return True
                return False  # not XML: a retry cannot change that
            except Exception as e:
                # the archive rate-limits under load — back off hard on a
                # 429, moderately on everything else
                time.sleep(30 * (i + 1) if getattr(e, "code", None) == 429 else 6 * (i + 1))
        print(f"  hansard {sess} sitting {n}: failed, skipped")
        return False

    from concurrent.futures import ThreadPoolExecutor

    got = 0
    for i, ok in enumerate(ThreadPoolExecutor(max_workers=4).map(grab, missing), 1):
        got += 1 if ok else 0
        if i % 50 == 0 or i == len(missing):
            print(f"  hansard {sess}: {cached + got}/{len(sittings)} sittings")
    return cached + got


def fetch_hansard_all(dest: pathlib.Path, print=print) -> pathlib.Path:
    """House of Commons Hansard, 2004 (41st Parliament) to present.

    Per-sitting official XML via the Wayback Machine (the live site is
    WAF-walled against bulk pulls; the archive holds the same official
    bytes). Sessions 44-1/44-2 are not archived and are skipped.
    """
    dest.mkdir(parents=True, exist_ok=True)
    total = 0
    for sess in HANSARD_SESSIONS:
        try:
            n = _hansard_fetch_session(sess, dest, print=print)
        except Exception as e:
            print(f"  hansard {sess}: CDX failed ({str(e)[:60]})")
            continue
        print(f"  hansard {sess}: {n} sittings")
        total += n
    if total == 0:
        raise RuntimeError("hansard: no sittings fetched")
    return dest


def fetch_committee_evidence(dest: pathlib.Path, print=print) -> pathlib.Path:
    """Committee evidence documents, 1993 (36th) to 2019 (42nd) — Wayback.

    Enumerates the archived /Content/Committee/*/Evidence/* documents and
    downloads them (XML transcripts + older PDF/HTML editions). This is a
    long job (~20k files); reruns resume where they left off.
    """
    import urllib.parse as _up

    dest.mkdir(parents=True, exist_ok=True)
    try:
        cdx = _get(
            "http://web.archive.org/cdx/search/cdx?" + _up.urlencode({
                "url": "www.ourcommons.ca/Content/Committee/",
                "matchType": "prefix",
                "fl": "timestamp,original",
                # no statuscode filter, unlike the other CDX queries: the
                # archive holds these evidence pages as redirects (the 300
                # most recent captures are 301/302/none, zero 200s), so a
                # 200-only filter would enumerate nothing
                "filter": "original:.*Evidence.*",
                "collapse": "urlkey",
                "limit": "300000",
            }),
            timeout=300,
        ).decode("utf-8", "ignore")
    except Exception as e:
        # Wayback is down — if the local corpus is already there, skip the
        # enumeration and let the connector ingest what we have.
        local = [f for f in dest.glob("*") if f.stat().st_size > 500]
        if local:
            print(f"  committee_evidence: Wayback unavailable ({str(e)[:30]}) — using local corpus ({len(local)} files)")
            return dest
        raise
    pairs = []
    for line in cdx.strip().splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2:
            pairs.append((parts[0], parts[1]))
    if not pairs:
        raise RuntimeError("committee_evidence: no archived documents found")
    skipped = 0
    todo: list[tuple[str, pathlib.Path]] = []
    for ts, orig in pairs:
        m = re.search(r"/Content/Committee/(\d{3})/([A-Z0-9]+)/Evidence/(EV\d+)/([^/]+)$", orig)
        if not m:
            skipped += 1
            continue
        sess, abbr, ev, base = m.groups()
        path = dest / f"{sess}_{abbr}_{ev}_{base}"
        if path.exists() and path.stat().st_size > 500:
            skipped += 1
            continue
        todo.append((f"http://web.archive.org/web/{ts}id_/{orig}", path))

    def grab(item: tuple[str, pathlib.Path]) -> bool:
        url, path = item
        for i in range(3):
            try:
                data = _get(url, timeout=300)
                if len(data) > 500:
                    _save(data, path)
                    return True
                return False  # too small: a retry cannot change that
            except Exception as e:
                # the archive rate-limits under load — back off hard on a
                # 429, moderately on everything else
                time.sleep(30 * (i + 1) if getattr(e, "code", None) == 429 else 6 * (i + 1))
        print(f"  committee_evidence {url}: failed")
        return False

    from concurrent.futures import ThreadPoolExecutor

    got = failed = 0
    t0 = time.time()
    for i, ok in enumerate(ThreadPoolExecutor(max_workers=4).map(grab, todo), 1):
        if ok:
            got += 1
        else:
            failed += 1
        if i % 100 == 0:
            print(f"  committee_evidence: {i}/{len(todo)} got={got} skip={skipped} fail={failed} ({time.time()-t0:.0f}s)")
    if got + skipped == 0:
        raise RuntimeError("committee_evidence: nothing fetched")
    print(f"  committee_evidence: got={got} skip={skipped} fail={failed}")
    return dest


def fetch_hansard(dest: pathlib.Path, count: int = 250, print=print) -> pathlib.Path:
    """Official House of Commons Hansard XML, newest sittings first.

    The per-sitting XML on ourcommons.ca is WAF-protected against bulk
    pulls, but the Library of Parliament's open data is archived on the
    Wayback Machine, so we enumerate the archived sittings (CDX) and
    download them from there — same official bytes, no bot-wall.
    """
    import urllib.parse as _up

    dest.mkdir(parents=True, exist_ok=True)
    # current session (one page request)
    page = _get("https://www.ourcommons.ca/DocumentViewer/en/house/latest-sitting", timeout=60).decode("utf-8", "ignore")
    m = re.search(r"/documentviewer/en/(\d{2})-(\d)/house/sitting-(\d+)/", page, re.I)
    if not m:
        raise RuntimeError("hansard: could not determine the current session/sitting")
    sess = m.group(1) + m.group(2)
    latest = int(m.group(3))
    print(f"  hansard: session {sess}, latest sitting {latest} — enumerating archived sittings")

    cdx = _get(
        "http://web.archive.org/cdx/search/cdx?" + _up.urlencode({
            "url": f"www.ourcommons.ca/Content/House/{sess}/Debates/",
            "matchType": "prefix",
            "fl": "timestamp,original",
            "filter": "statuscode:200",
            "collapse": "urlkey",
            "limit": "10000",
        }),
        timeout=180,
    ).decode("utf-8", "ignore")
    sittings: dict[int, tuple[str, str]] = {}
    for line in cdx.strip().splitlines():
        parts = line.split(" ")
        if len(parts) < 2:
            continue
        ts, orig = parts[0], parts[1]
        mm = re.search(r"HAN(\d+)-E\.XML$", orig)
        if mm and "/Debates/" in orig:
            sittings[int(mm.group(1))] = (ts, orig)
    if not sittings:
        raise RuntimeError("hansard: no archived sittings found on Wayback")
    newest = sorted(sittings, reverse=True)[:count]
    print(f"  hansard: {len(sittings)} sittings archived, fetching newest {len(newest)}")
    got = 0
    for n in newest:
        path = dest / f"HAN{n}-E.XML"
        if path.exists() and path.stat().st_size > 1000:
            got += 1
            continue
        ts, orig = sittings[n]
        url = f"http://web.archive.org/web/{ts}id_/{orig}"
        try:
            data = _get(url, timeout=300)
        except Exception:
            time.sleep(5)
            try:
                data = _get(url, timeout=300)
            except Exception as e:
                print(f"  hansard: sitting {n} download failed ({str(e)[:60]}) — skipping")
                continue
        if b"<?xml" in data[:64]:
            _save(data, path)
            got += 1
            if got % 25 == 0:
                print(f"  hansard: {got}/{len(newest)} sittings")
    if got == 0:
        raise RuntimeError("hansard: no sittings fetched")
    return dest


def fetch_crtc(dest: pathlib.Path, print=print) -> pathlib.Path:
    """CRTC decisions, notices & orders + hearing transcripts — Wayback.

    The live CRTC site (crtc.gc.ca) sits behind a Cloudflare managed
    challenge that blocks automated access, so the corpus comes from the
    Internet Archive: one CDX prefix query per prefix lists every archived
    page (decisions/notices/orders under /eng/archive/, hearing transcripts
    under /eng/transcripts/), then each page's latest snapshot is pulled
    (id_ = exact archived bytes). ~9.5k pages; parallel download, per-file
    cache, reruns resume where they left off.
    """
    from concurrent.futures import ThreadPoolExecutor

    import urllib.parse as _up

    dest.mkdir(parents=True, exist_ok=True)
    pages = dest / "pages"
    pages.mkdir(exist_ok=True)
    manifest_path = dest / "manifest.tsv"

    def cdx_listing(url: str, limit: str, min_lines: int) -> list[tuple[str, str]]:
        u = "http://web.archive.org/cdx/search/cdx?" + _up.urlencode({
            "url": url,
            "matchType": "prefix",
            "fl": "timestamp,original",
            "filter": "statuscode:200",
            # one row per unique URL: the raw capture volume (index pages,
            # decades of re-crawls) would burn the row limit before the
            # document pages are reached. Static pages — any capture is fine.
            "collapse": "urlkey",
            "limit": limit,
        })
        def _fetch() -> list[tuple[str, str]]:
            raw = _get(u, timeout=300).decode("utf-8", "ignore")
            # The archive's outage page is served with HTTP 200; so are empty
            # and truncated responses under load. Detect all three shapes and
            # retry — a silently short listing would shrink the corpus.
            if not raw.strip() or "Temporarily Offline" in raw or raw.lstrip().startswith("<"):
                raise RuntimeError("wayback empty/offline response")
            out = []
            for line in raw.strip().splitlines():
                parts = line.split(" ", 1)
                if len(parts) == 2:
                    out.append((parts[0], parts[1]))
            if len(out) < min_lines:
                raise RuntimeError(f"wayback listing too small ({len(out)} lines) — truncated")
            return out
        return _retry(_fetch, attempts=6, pause=15.0)

    # Two filename eras: pre-2003 pages are <prefix><YY>-<NN>.htm
    # (dt82-13.htm), 2003 onward are <YYYY>-<NNN>.htm (2011-379.htm).
    doc_re = re.compile(r"/eng/archive/(\d{4})/((?:dt|tb|tt)\d{2}-\d+|\d{4}-\d+)\.htm$")
    tr_re = re.compile(r"/eng/transcripts/(\d{4})/([a-z]{2}\d{4}\.htm)$")
    latest: dict[str, str] = {}  # relpath -> snapshot url (one capture per urlkey)

    # The archive's CDX backend is load-balanced and serves different
    # (partial) subsets on different calls — enumerate several times and
    # union the results until a pass adds nothing new.
    def enumerate_all(prefix: str, limit: str, min_lines: int, rx: re.Pattern, kind: str, passes: int = 3):
        for i in range(passes):
            before = len(latest)
            try:
                rows = cdx_listing(prefix, limit, min_lines)
            except Exception:
                continue
            for ts, orig in rows:
                m = rx.search(orig)
                if m:
                    # transcripts: group(2) already ends in .htm; docs: no ext
                    fname = m.group(2) if kind == "transcripts" else m.group(2) + ".html"
                    latest[f"{kind}/{m.group(1)}/{fname}"] = f"http://web.archive.org/web/{ts}id_/{orig}"
            gained = len(latest) - before
            print(f"  crtc {kind}: pass {i + 1} +{gained} ({len(latest)} total)", flush=True)
            if gained == 0 and i > 0:
                break

    enumerate_all("crtc.gc.ca/eng/archive/", "300000", 5000, doc_re, "docs")
    enumerate_all("crtc.gc.ca/eng/transcripts/", "100000", 500, tr_re, "transcripts")
    if not latest:
        local = [f for f in pages.rglob("*") if f.stat().st_size > 2000]
        if local:
            print(f"  crtc: Wayback enumeration failed — using local corpus ({len(local)} pages)")
            return dest
        raise RuntimeError("crtc: no archived pages found")
    manifest_path.write_text("\n".join(f"{k}\t{v}" for k, v in sorted(latest.items())) + "\n")
    print(f"  crtc: {len(latest)} archived pages enumerated "
          f"({sum(1 for k in latest if k.startswith('docs/'))} documents, "
          f"{sum(1 for k in latest if k.startswith('transcripts/'))} transcripts)", flush=True)

    missing = [k for k in sorted(latest)
               if not (pages / k).exists() or (pages / k).stat().st_size < 2000]
    print(f"  crtc: {len(missing)} pages to fetch ({len(latest) - len(missing)} cached)", flush=True)
    got = failed = 0
    t0 = time.time()

    def grab(rel: str) -> bool:
        path = pages / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        for i in range(4):
            try:
                data = _get(latest[rel], timeout=120)
                if len(data) >= 2000 and (b"<html" in data[:4000].lower() or b"<!doctype" in data[:4000].lower()):
                    _save(data, path)
                    return True
                raise RuntimeError("not an html page")
            except Exception:
                time.sleep(5 * (i + 1))
        return False

    for i, ok in enumerate(ThreadPoolExecutor(max_workers=16).map(grab, missing), 1):
        if ok:
            got += 1
        else:
            failed += 1
        if i % 500 == 0:
            print(f"  crtc: {i}/{len(missing)} fetched (fail={failed}) ({time.time()-t0:.0f}s)", flush=True)
    have = [f for f in pages.rglob("*") if f.stat().st_size >= 2000]
    if not have:
        raise RuntimeError("crtc: nothing fetched")
    if failed:
        print(f"  crtc: {failed} pages failed — re-run `canopy.py setup crtc` to retry", flush=True)
    print(f"  crtc: got={got} fail={failed} ({time.time()-t0:.0f}s)", flush=True)
    return dest


def fetch_youtube(dest: pathlib.Path, print=print) -> pathlib.Path:
    """YouTube channel catalogue + transcripts.

    Built on demand by `canopy.py youtube --handle @channel` (needs a YouTube
    Data API v3 key). setup just ingests whatever cache is present; it is not
    part of the default auto-download build.
    """
    dest.mkdir(parents=True, exist_ok=True)
    f = dest / "youtube.json"
    if not (f.exists() and f.stat().st_size > 1000):
        raise RuntimeError(
            "no youtube cache — build it first: "
            "canopy.py youtube --handle @channel --limit N --ingest (needs YOUTUBE_API_KEY)"
        )
    print(f"  youtube: using cached catalogue ({f.stat().st_size:,} bytes)")
    return dest


STARTER_PACKS: list[dict] = [
    {
        "id": "quick",
        "name": "Quick start",
        "desc": "The small sources — a few minutes of downloading",
        "sources": ["estimates", "elections_results", "spend", "travel", "news"],
    },
    {
        "id": "minimum",
        "name": "Bare minimum",
        "desc": "The smallest set that gives real cross-source connections: the two lobbying registries + election finance (~250 MB, a few minutes). Add grants (~2.5 GB) for the money-flow side.",
        "sources": ["lobbying_reg", "lobbying_mcr", "elections", "elections_results"],
    },
    {
        "id": "money",
        "name": "Money & deals",
        "desc": "Grants, contracts, spending, budgets and election finance",
        "sources": ["grants", "contracts", "contracts_pd", "spend", "estimates",
                    "debt_charges", "elections", "elections_results"],
    },
    {
        "id": "parliament",
        "name": "Parliament",
        "desc": "Debate, committees, bills and briefing notes (Hansard and committee evidence are big — allow hours)",
        "sources": ["hansard", "committee_meetings", "committee_evidence", "bills", "briefing_notes"],
    },
]


# The Data screen's group presets — disjoint, so toggling one on (its sources
# become local) or off (they return to Live) never fights another. "All" is the
# master control (set every source to a mode), not a preset here.
DATA_PRESETS: list[dict] = [
    {"id": "money", "name": "Money & deals",
     "sources": ["grants", "contracts", "contracts_pd", "spend", "estimates", "debt_charges"]},
    {"id": "intl", "name": "Money abroad",
     "sources": ["intl_loans", "intl_obligations", "intl_assistance"]},
    {"id": "parliament", "name": "Parliament",
     "sources": ["hansard", "committee_meetings", "committee_evidence", "bills"]},
    {"id": "ministers", "name": "Ministers",
     "sources": ["travel", "briefing_notes"]},
    {"id": "regs", "name": "Regulators & transparency",
     "sources": ["crtc", "ati"]},
    {"id": "ref", "name": "Reference & news",
     "sources": ["ogc_catalog", "statscan", "news"]},
    {"id": "eml", "name": "Election Money & Lobbying", "star": True,
     "sources": ["lobbying_reg", "lobbying_mcr", "elections", "elections_results"]},
]

# Display order on the Data screen — grouped by the preset themes above.
DATA_SOURCE_ORDER = [
    "grants", "contracts", "contracts_pd", "spend", "estimates", "debt_charges",
    "intl_loans", "intl_obligations", "intl_assistance",
    "hansard", "committee_meetings", "committee_evidence", "bills",
    "travel", "briefing_notes",
    "crtc", "ati",
    "ogc_catalog", "statscan", "news",
    "lobbying_reg", "lobbying_mcr", "elections", "elections_results",
    "corp",
]


MANIFEST: dict[str, dict] = {
    "estimates": {"note": "Main & transfer estimates + standard-object/statutory/purpose detail, 2021 to present (~small)", "fetch": fetch_estimates},
    "bills": {"note": "Federal bills, 2001 to present (LegisInfo open data, ~20 session feeds)", "fetch": fetch_bills},
    "intl_loans": {"note": "Overseas loans & investments by country, 2011 to present (Public Accounts)", "fetch": fetch_intl_loans},
    "intl_obligations": {"note": "International contractual obligations, 2013 to present (Public Accounts)", "fetch": fetch_intl_obligations},
    "debt_charges": {"note": "Public debt charges by instrument, 2015 to present (Public Accounts)", "fetch": fetch_debt_charges},
    "intl_assistance": {"note": "International assistance by country, 2000-2017 (Statistical Report, ~18 CSVs)", "fetch": fetch_intl_assistance},
    "committee_meetings": {"note": "Committee meetings, current session (daily feed, ~100 days)", "fetch": fetch_committee_meetings},
    "committee_evidence": {"note": "Committee evidence & testimonies, 1993 to 2019 (Wayback archive, ~20k files — long job)", "fetch": fetch_committee_evidence, "long": True},
    "grants": {"note": "Grants & contributions, full history (~2.5 GB)", "fetch": fetch_grants},
    "travel": {"note": "Ministerial travel, full history (~75 MB)", "fetch": fetch_travel},
    "contracts": {"note": "CanadaBuys contract history (~65 MB)", "fetch": fetch_contracts},
    "contracts_pd": {"note": "Proactive Disclosure — contracts over $10,000, all departments (~bulk CSV)", "fetch": fetch_contracts_pd},
    "ati": {"note": "Access to Information — completed request summaries (bulk; replaces on-demand cache)", "fetch": fetch_ati},
    "ogc_catalog": {"note": "Open Government Catalogue — every federal open dataset (~48k metadata records)", "fetch": fetch_ogc_catalog},
    "statscan": {"note": "Statistics Canada — dataset catalogue, time series back to the 1970s (~10k datasets)", "fetch": fetch_statscan},
    "briefing_notes": {"note": "Briefing notes for ministers & the PM — proactive disclosure central list (~171k notes)", "fetch": fetch_briefing_notes},
    "news": {"note": "Current affairs — Canadian, US and international news (RSS, refreshed on demand)", "fetch": fetch_news},
    "youtube": {"note": "YouTube — channel catalogue + full transcripts, indexed for keyword search (built via canopy.py youtube, needs YOUTUBE_API_KEY)", "fetch": fetch_youtube, "needs_key": True},
    "elections": {"note": "Election candidate audits, 2000→ (~120 MB zip)", "fetch": fetch_elections},
    "elections_results": {"note": "General election returns, 42nd–44th parliaments (~1.2 MB)", "fetch": fetch_elections_results},
    "lobbying_mcr": {"note": "Lobbying communications & meeting reports (~50 MB; via Wayback if live host is walled)", "fetch": fetch_lobbying},
    "lobbying_reg": {"note": "Lobbying registrations registry, 1996→ (~85 MB zip; via Wayback)", "fetch": fetch_lobbying_reg},
    "spend": {"note": "Spend Canada — advertising + all expenditures FY2010-2014 (~8 MB)", "fetch": fetch_spend},
    "hansard": {"note": "House of Commons Hansard — 2004 to present, all archived sessions via Wayback (~1 GB; long job, resumes on rerun)", "fetch": fetch_hansard_all, "long": True},
    "crtc": {"note": "CRTC decisions, notices & orders + hearing transcripts, 2003→2026 (~9.5k pages via Wayback — long job, resumes on rerun; live site is WAF-walled)", "fetch": fetch_crtc, "long": True},
}


def run_setup(sources: list[str], cache_root: pathlib.Path, db: str) -> None:
    """Fetch + ingest the chosen sources into the local database.

    One source failing (dead link, walled host, archive blip) must not abort
    the rest of the build: failures are logged, the build continues, and a
    summary at the end says exactly what to re-run. Re-running is safe —
    every fetcher skips files it already has.
    """
    from core import db as dbmod
    from connectors import registry

    con = dbmod.open_db(db)
    ok: list[str] = []
    failed: dict[str, str] = {}
    try:
        for s in sources:
            cls = registry.REGISTRY.get(s)
            m = MANIFEST.get(s)
            if not cls or not m:
                print(f"skip {s}: unknown")
                continue
            if m["fetch"] is None:
                print(f"skip {s}: user-supplied only — {m['note']}")
                continue
            print(f"== {s}: {m['note']}", flush=True)
            try:
                dest = m["fetch"](cache_root / s, print=print)
                connector = cls(str(dest))
                stats = connector.ingest(con)
                print(f"   ingested {stats['records_ingested']:,} records "
                      f"({stats['date_range'][0]} → {stats['date_range'][1]})", flush=True)
                ok.append(s)
            except Exception as e:
                failed[s] = f"{type(e).__name__}: {e}"
                print(f"   FAILED {s}: {type(e).__name__}: {e} — continuing", flush=True)
    finally:
        con.close()
    print()
    print(f"setup done: {len(ok)} ok" + (f", {len(failed)} failed" if failed else ""))
    for s, why in failed.items():
        print(f"  re-run later: canopy.py setup {s}  ({why})")


def list_setup() -> None:
    for s, m in MANIFEST.items():
        auto = "auto-download" if m["fetch"] else "user-supplied"
        note = m["note"] + ("  (needs API key — not in 'all')" if m.get("needs_key") else "")
        print(f"{s:16s} {auto:14s} {note}")
