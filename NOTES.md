# NOTES

Running log for build sessions. Newest entry at the bottom.

---

## Night 1 (2026-12-21)

### Completed — Step 1 (Core) exit check MET

The `lobbying_mcr` connector works end-to-end: **fetch → provenance → search → policy purge**.

- Ingested the full federal lobbying registry (Monthly Communication Reports):
  **395,467 records, 2008-07-02 → 2026-12-11**, ~2.2M entity mentions
  (client orgs, registrants/lobbyists, public office holders, institutions).
- Retention engine verified: source-scoped `years_from_record` policy →
  dry-run preview (21,937 records) → mark → purge (grace 0) → verified;
  `policy delete` added; global default is `keep_all`.
- Search verified: keyword + entity (exact / prefix / Levenshtein ≤ 2) +
  date range + amount threshold; sum totals; CSV export with source URLs.
- Verified samples:
  - "Telesat" → 1,277 records (incl. Telesat Corporation lobbying PMO, PCO,
    ISED, Canadian Space Agency in Oct 2026; registrant Goldberg Daniel)
  - entity "Barton" → 80 records (Catherine Barton / HealthCareCAN — the only Barton in dataset)

### Decisions made (owner may override in review)

- Engine: **DuckDB 2.0.1** (validated on real data: aggregates, date filters,
  Levenshtein fuzzy names work; single-file, aarch64 wheels available)
- Language: Python 3.12 + pandas for bulk loading
- Load path: SQL-based (register CSVs, join + entity expansion in DuckDB).
  Row-by-row `executemany` was ~100x too slow; SQL path ingests 395k records in ~12 s.
- Entity model v1: name-keyed `entity_mentions` + versioned `merge_events`
  (merge/ungroup UI lands in Step 2)
- `groups` / `group_members` / `saved_searches` tables in place; presets + UI in Step 3
- `one_shot` retention semantics: fetch_method in (on_demand, user_supplied)
  and capture older than 1 day

### Retrieval provenance note (important)

- Live host `lobbycanada.gc.ca` is behind a Cloudflare bot challenge —
  unreachable from this machine (GET + IPv4 both 403; even the Wayback crawler
  got 403s in Nov/Dec 2026).
- Used the **2026-12-18 Wayback capture** (latest successful, 3 days old) of the
  same public file. Every record carries `fetch_method = bulk_archived`,
  mirror URL, and snapshot timestamp. The live URL stays the primary spec;
  the first connector ingested via a live (non-archived) fetch should land in Step 2.

### Blockers

- None.

### Next step

Step 2 (all federal connectors): source census via the Open Government Portal
CKAN API; second Class A source (ministry travel or grants & contributions);
verify a live, non-archived fetch path on a reachable host.

---

## Night 2 (2026-12-21, continued session — morning)

### Completed — functional product (web app + 5 sources)

Owner re-scoped the bar: "finished product to work from... stop when there is a
functional product ready to once over." Delivered:

- **5 sources ingested (8,562,678 records total):**
  - lobbying_mcr 395,467 (2008-2026, bulk_archived — live host bot-walled)
  - grants 1,383,317 (1989-2028, bulk_live from open.canada.ca, 2.46 GB CSV)
  - elections 6,600,283 (2000-2029, bulk_live from elections.ca)
  - travel 158,979 (1999-2026, bulk_live from open.canada.ca)
  - contracts 24,632 (2023-06-2026, bulk_live from canadabuys.canada.ca, complete history file)
- **Web app** (Flask + vanilla JS, zero build step, offline): `python app.py`
  → http://127.0.0.1:8321. Tabs: Search (keyword/entity/source/dates/amounts/
  group, live totals, record card drawer with parsed details + provenance +
  keep-flag), Sources (coverage + provenance detail), Retention (policies
  add/arm/delete, dry-run preview, mark → grace → purge, marks counter),
  Groups (create from search, preset suggestions, search-inside, delete),
  Entities (variant finder incl. abbreviation variants, merge, ungroup),
  Saved searches.
- **Entity merge engine live end-to-end:** merge events versioned, alias
  resolution in search (BARTON C → BARTON CATHERINE verified), ungroup
  verified.
- All endpoints exercised via scripted test pass (sources, search, record
  card, retention cycle, groups, presets, saved, candidates, merge, unmerge,
  CSV export).

### Bugs found & fixed this session

- f-string vs plain-string `{{ }}` confusion in connectors (recurring — rule:
  connector SQL is plain strings, use single braces)
- DuckDB `GROUP BY` with `SELECT s.*` (needs ANY_VALUE)
- Flask serializes `datetime.date` as HTTP date string — added `_ser()`
- `--file` flag missing from ingest CLI; added
- Travel ref_number is a per-year sequence — key now includes dept+date+name+total
- Elections/grants source files contain duplicate rows — dedupe + vectorized
  unique row keys (pandas groupby cumcount) before keying
- Garbage dates in source (years 0025/4002/0206) — regex-gated DATE parsing
  (1950-2026 window)
- Grants bilingual `A|B` recipient names — split on first `|` for entities/title
- pkill -f pattern matching own shell (killed the session mid-command) — use
  port-based kill via `ss -ltnp`
- create_group member insert: placeholder/params mismatch; empty-result IN()
  guard
- Entity candidates missed low-count exact names (top-N cutoff) + abbreviation
  variants ("BARTON C") — added exact/first-word passes + targeted short-form lookup

### Decisions

- App = Flask + static UI (not Tauri yet): same codebase packages later;
  fastest path to a real clickable product today. Tauri wrap = later step.
- Contracts ingested from "complete" history file (2023-06→); fiscal-year
  incrementals are the refresh mechanism.
- Server holds the DB exclusively (single process, locked connection) —
  no other process may open data/canopener.duckdb while the app runs.

### Next step (after owner review)

1. Owner review pass (open the app, poke around, tell me what's off)
2. Hansard connector (parl.ca annual CSVs — size survey first)
3. Estimates via Wayback (tbs-spc.gc.ca bot-walled live)
4. Class B on-demand connectors (portal search with consent gate)
5. Packaging: installer script for fresh machines (venv + ingests + launch)

## Night 3 (2026-12-21, continued — owner feedback round)

Owner reviewed the running app and set a **new standing rule**: no phased
delivery. Build until the roadmap is complete, then bugcheck, then test,
cycle until done. Live search moved from "queued" to **in scope now**:
every source the government makes available must appear as a source, and
where there's no local data, a search runs live against the official portal
(consent-gated) — that is exactly where retention (one-shot) applies. Owner
chooses at setup how much bulk data to start with; all searches exist from
day one.

### Built this round
- **Live-search engine** (`core/live.py`): the official portal
  `search.open.canada.ca` has four live sections, all reachable from this
  host: `/grants`, `/travelq` (travel), `/contracts` (>$10k), `/ati`
  (completed Access-to-Information requests). GET search works with no CSRF;
  result cards are label/value blocks. Parsers are per-section (titles,
  amounts, dates, entities). `/ati` is a **new source** (class B, live-only).
  `grants`/`travel`/`contracts` upgraded to class **A+B** (local + live).
- **Live flow in the app**: *Search live portal* button → consent modal
  (which portal, query, one-shot notice) → fetch up to ~30 → cache as
  records flagged `LIVE` → merged into results. Server: `POST /api/live/<section>`.
- **Retention wired to live**: one-shot rule now respects its value (default
  30 d); a global armed one-shot policy is seeded idempotently on the first
  live fetch. `core/retention.py` `seed_live_retention_policy()`.
- **Entity dossier cards** (`GET /api/entity/<norm>`): the "key part".
  Click any entity anywhere → wide drawer with all records across sources,
  totals, date range, name variants, merge history, "appears with" (co-
  occurring entities), and one-click *Search this entity* / *Suggest group*.
  Entities are now clickable in search rows, record cards, and candidates.
- **Search direction**: `?` button opens a plain-language guide — keyword =
  "mentions", entity = "involves", plus examples and a better empty-state.
- **Sources flyout + saved sets**: source filter is now a multi-select
  flyout (All/None/Save-this-set). Saved sets are saved searches that carry
  only a `source` list; re-run restores the selection.
- **Group-discovery automation** (`GET /api/suggestions`): flags
  group-worthy patterns — entities across ≥2 sources, records ≥$500k in the
  last 90 d, top suppliers over 12 mo, pending live-fetch cleanup. "Discovered
  for you" panel on the Groups tab with one-click *Create group*. Rows now
  carry `LIVE` and `HIGH VALUE` (≥$1M) flags.
- **Estimates connector** (`connectors/estimates.py`): Treasury Board main
  estimates, org summaries + transfer payments, all fiscal years on the live
  host (2021-22 → 2026-27). Live host dropped 2021-22 → pulled from Wayback.
  ~7,856 records ingested.
- **Hansard connector** (`connectors/hansard.py`): user-supplied bulk
  (parl.ca not reachable from every host). Accepts parl.ca CSVs, one record
  per speaking turn, speaker as person entity. Verified with a synthetic file.
- **`canopy.py setup`** (`core/setup.py`): coverage choice at install.
  Manifest of official bulk URLs (estimates multi-year with Wayback fallback,
  grants, travel, contracts, elections, lobbying via Wayback). Interactive
  pick or named; downloads to `data/cache/<source>/`, ingests immediately.

### Bugs found & fixed this round
- `core/retention.py`: `winning_policy` compared `best[3]` on a dict →
  KeyError once two global policies existed. Fixed to `best["rule"]`.
- `core/live.py`: `re.split` with one group returns a flat list (not dict);
  month regex `[a-z]{2}` missed "April" (needs `{2,8}`); `MONTHS` only had
  3-letter forms; grants title grabbed the amount column; travel/ati anchor
  text left the `<a` in the previous chunk. All fixed with per-section
  extractors + `_fetch` retry + index guards.
- `app/static/app.js`: duplicate top-level `let QUEUED` (script-wide
  SyntaxError); two stale `$("f-source")` refs after the flyout replaced the
  `<select>` (the change-listener one would have thrown on load). Removed/
  rewired to `SEL_SOURCES`.
- `connectors/estimates.py`: filename year regex needed bare-year + header
  fallback; amount column picked the wrong fiscal year; transfer files
  skipped (no "Main Estimates" header); cp1252 BOM/nbsp decode error (now
  tries utf-8-sig → cp1252 → latin-1); duplicate keys → whole-row key;
  column names need quoting inside `to_json(...)`.

### Verified
- Full 22-point API test pass green (sources, keyword/entity/multi-source/
  amount search, record card, live ATI + consent gate, one-shot seeded,
  retention preview, group create/search/delete, saved source set, entity
  candidates, dossier + co-occurrence, suggestions, merge/unmerge alias
  resolution). Server restarts clean; all static assets serve; no stale
  `f-source` refs; no duplicate top-level JS decls; braces balanced.

### State
- 7 local sources + 4 live sections. ~8.57M records
  (estimates +7,856; a few live ATI/grants cached as `on_demand`).
- Server running at `0.0.0.0:8321` (log `/tmp/opencode/server.log`).
- README.md rewritten for the complete product; this entry added.

### Next step
1. Commit + push this checkpoint.
2. Owner: re-review the app — live search, entity dossiers, the `?` guide,
   the sources flyout, and "Discovered for you". Tell me what's off.
3. Roadmap still open: lobbying_registrations (archived), elections returns
   (bulk), Spend Canada (host not resolvable here), lobbying live lookup
   (host bot-walled here), installer/packaging, scheduled searches.

## Night 4 (2026-12-21, continued — "finish the roadmap" round)

Owner re-confirmed the standing rule and added the rest of the roadmap to
this pass: a **console** (closable, easy to reopen, shows search progress),
the **"I need it, I don't have it"** logic (auto live-search for all missing
data, no prompting the user to download), and every roadmap item — with a
valid reason required for anything genuinely unreachable from this machine.
Installer was declared the one flex item.

### Built this round
- **Console** (app/static): closable bottom panel + header button + floating
  `▣` when closed. `clog(msg, level)` ring buffer (300 lines), timestamps,
  levels (info/ok/warn/err). Logs: boot, every local search (with ms), every
  auto-live + manual live fetch (portal, fetched/cached counts), group
  creates, retention mark/purge, entity merges, scheduled-search saves.
- **Integrated auto-live search** (the "I don't have it" logic): `doSearch()`
  runs local first, then for any selected source with `live_count == 0` and
  a live section it fetches live from the official portal and merges into the
  same result set — the user only waits, no download prompt. `auto-live`
  checkbox (on by default) gates it; explicit *Search live portal* still
  available for forcing a live fetch on a source that has local data.
- **Lobbying Registrations** (new source `lobbying_reg`, class A): full
  registry exports from the Commissioner of Lobbyist CSV (180,354 records,
  1996 → 2026). Registrant / firm / client / representative / beneficiary /
  in-house + consultant lobbyists all become entities; fetched via a Wayback
  capture (live host is bot-walled from this machine).
- **Elections Canada returns** (new source `elections_results`, class A):
  official voting results for the 42nd–44th General Elections (6,962 records,
  2015 → 2021). Table 12 = every candidate (votes, residence, occupation,
  party); Table 11 = district summaries (electors, turnout, elected).
- **Spend Canada** (new source `spend`, class A): advertising expenditures by
  institution (all years) + all government expenditures by department &
  commodity FY2010-2014 (17,037 records aggregated). Fetched live from the
  official PSPC `donnees-data.tpsgc-pwgsc.gc.ca` host.
- **Scheduled background searches**: `saved_searches.schedule`
  (never/hourly/daily/weekly) + `last_run_at`. A daemon thread in the server
  (own DuckDB connection, 15-min tick) re-runs due searches and captures each
  run as a group named “<name> — scheduled <date>” in the Groups tab. UI:
  schedule picker on save; Saved tab shows schedule + last run.
- **Installer** (the flex item): `install.sh` (Linux/macOS) + `install.bat`
  (Windows), one command — venv, pip (duckdb/flask/pandas), `canopy.py init`,
  then guided next steps; `--full` also downloads every auto-downloadable
  source. `requirements.txt` pinned.
- **Setup manifest** extended with the three new fetchers
  (`lobbying_reg`, `elections_results`, `spend`), so `canopy.py setup`
  downloads them like the rest.

### Valid reasons for what is NOT local
- **Lobbying live lookup** — lobbycanada.gc.ca returns HTTP 403 (bot wall)
  from this machine; bulk registry (1996→) + MC&R (2008→) cover it locally.

### Hansard — "no access" was wrong (owner was right)
Owner pushed back: we have the same access the user has. Investigation:
- `hansard.parl.ca` no longer exists (no A record in public DNS) — Hansard
  moved to the Parliament of Canada site, `www.ourcommons.ca` (reachable).
- The Library of Parliament publishes **official per-sitting Hansard XML**
  as open data: `ourcommons.ca/Content/House/{sess}/{n}/HAN{n}-E.XML`
  (pattern found on the DocumentViewer page itself; doc's old URL format
  404s — session code is `451`, not `45-1`).
- Bulk pulls from ourcommons.ca are WAF-flagged within a handful of
  requests (soft-404 then 403 on the IP), but the same official XML is
  **archived on the Wayback Machine** — 181 of 182 sittings of the current
  session (45-1) are archived. `canopy.py setup hansard` now enumerates
  them via CDX and downloads from Wayback (resumable).
- New connector `connectors/hansard.py`: one record per speaking turn —
  speaker (honorific-stripped, so names join across sources), subject,
  type, full text; 171 sittings ingested = **57,461 records**,
  2025-05-28 → 2026-12-09. Cross-source verified: Poilievre dossier now
  shows travel + hansard + elections_results.

### State
- 10 sources total, all with local data except the live sections
  (ati is live-only; grants/travel/contracts are A+B). ~8.83M records
  (Hansard +57,461).
- Server running via `python app.py --server`: LAN-only bind
  (LAN + loopback; log kept in a temp dir).

## Night 5 (2026-12-21, continued — desktop window, server mode, logo)

### Built this round
- **Desktop window (default mode)**: `python app.py` (or `--window`)
  opens a native "CanOpener" window (pywebview; Qt WebEngine backend on
  Linux, WKWebView on macOS, WebView2 on Windows). Starts the app
  in-process on 127.0.0.1:8321, or attaches to an already-running server.
  Verified live via window-manager inspection (window present, IsViewable).
- **Qt WebEngine on the build machine**: `libminizip.so.1` is absent on it
  distro (QtWebEngineCore fails to import) — found it in the GNOME snap
  and vendored it at `runtime/libminizip/`; `app.py` preloads it via
  ctypes (`RTLD_GLOBAL`) **and** exports `LD_LIBRARY_PATH` so the
  QtWebEngineProcess helper child finds it too.
- **Window deps are platform-aware**: macOS/Windows need only
  `pywebview` (system web view); Linux needs `requirements-window.txt`
  (pywebview, qtpy, PyQt6, PyQt6-WebEngine). `install.sh` is
  `uname`-aware; `install.bat` installs the Windows set. `--no-window`
  available.
- **`--server` mode**: binds only the auto-detected default-route LAN IP
  (`_lan_ip()` via UDP-connect probe) + a loopback side-listener so the
  desktop window / local browsers still work. Verified: Wi-Fi
  (the Wi-Fi interface) and the docker bridge unreachable; LAN reachable.
  Explicit `--host 0.0.0.0` still available.
- **Generic README**: no machine-specific content; per-OS Python setup
  (macOS python.org/brew, Windows PATH note, Linux venv), install →
  run → data (optional) → search; macOS/Windows launch notes; first-run
  minute-by-minute; "Remaining" = live sections only.
- **Logo** (owner-supplied: Canadian-flag soda-can badge):
  `assets/make_icons.py` (Pillow) square-crops the source and emits the
  full scale ladder — `favicon.ico` (16/32/48), `logo-48.png` (header,
  34px circle), `logo-256.png` (window icon via `webview.start(icon=)`),
  `logo-512.png` (apple-touch), full-res `assets/logo.png` (README
  banner). Scale check: readable down to 16px. Verified all four assets
  serve 200 from the running server and the window launches with the
  icon.

### State
- Server running via `python app.py --server` (LAN + loopback).
- Icons generated and committed to `app/static/img/`.
- All prior functionality unchanged; window mode verified on this box.

### Next step
1. Owner review: open the window, check the header logo + tab favicon,
   try `--server` from a phone/laptop on the LAN.
2. Optional polish if wanted: flat simplified favicon variant, .app
   bundling (PyInstaller) for a real macOS/Windows dock icon.

## Night 6 (2026-12-21, continued — "no terminal" launchers)

Owner feedback: the README led users to Python and then left them
holding the terminal; the missing step was a double-click-to-run
path. Built the launcher layer so startup needs no commands at all:

- **`CanOpener.command`** (macOS), **`CanOpener.bat`** (Windows),
  **`CanOpener.sh`** (Linux): each finds a Python 3.10+ interpreter
  (macOS/Linux: python3/python; Windows: python then the `py`
  launcher), runs the installer once if `.venv` is missing, then opens
  the window (`exec` so the terminal closes with the app on macOS;
  `pythonw` + `start` so no console window lingers on Windows).
  Missing-Python case prints a plain-English "get python.org, tick
  Add to PATH, try again" message.
- **install.sh / install.bat** now honor `PYTHON_BIN` (launchers pass
  the interpreter they found), version-check 3.10+, and gained
  `--desktop` (Linux: writes `~/.local/share/applications/CanOpener.desktop`
  with correct absolute paths + logo icon → app-menu entry).
- **README quick start** rewritten: Step 1 get Python (per-OS, one
  line each), Step 2 double-click the launcher (with the macOS
  right-click→Open Gatekeeper note and Windows SmartScreen expectation),
  Step 3 search, Step 4 optional data download. Terminal-first flow
  demoted to a "Prefer the terminal?" section.
- Launcher tested live on this box: skipped setup (venv existed),
  attached to the running server, window verified on the X display via
  xprop. (Lesson: `pkill -f "bin/python app.py"` matched its own
  shell — use a pattern that can't self-match, or kill by PID.)

### State
- Three launchers committed, executable bits set, syntax-checked.
- Server running via `python app.py --server` (LAN + loopback).

### Next step
1. Owner: test the double-click flow on a real Mac/Windows machine
   (the one place I can't verify is Gatekeeper/SmartScreen first-run
   prompts).
2. If wanted: PyInstaller .app/.exe bundling so even Python isn't
   needed (larger scope — separate decision).

## Night 7 (2026-12-21, continued — public-release prep, license)

Owner decision: "zero responsibility, people free to do whatever, and it
must stay that way. Open source made by AI."

- **LICENSE: MIT** — matches the decision exactly: users free to use/
  modify/redistribute/sell/closed-source-fork (perpetual, irrevocable,
  worldwide, royalty-free — a released version can never be clawed back),
  and the author's full warranty disclaimer + liability waiver
  ("zero responsibility"). CC0 was the alternative (waives even the
  copyright notice line) — MIT chosen as the ecosystem-standard zero-
  obligation form; a one-line swap if owner prefers absolute zero strings.
- **CONTRIBUTING.md**: no-CLA rule (PR = auto-licensed under MIT,
  perpetual/irrevocable — "it must stay that way" extended to
  contributions), good-PR criteria, the two load-bearing boundaries
  (provenance fields are sacred; the app never uploads user data),
  honest "no test suite yet" note, where-to-start list.
- **README**: "How this was made (yes, really)" — AI agent (OpenCode) on
  a local machine, human directs/reviews/merges, everything auditable
  (repo + NOTES.md build log incl. dead ends; per-record provenance in DB
  and UI; data only from official federal open-data endpoints). New
  "License" section stating the perpetual/irrevocable/zero-liability
  guarantees in plain words.
- Repo gap-check for going public: .gitignore already excludes
  data/ (3.4 GB DB never enters the repo), no secrets, README
  public-ready. Remaining for public: the flip to public is the owner's
  click (Settings → General → Danger Zone); branch protection + issue/
  PR templates + CODE_OF_CONDUCT to be added after (or on request now).

### State
- LICENSE + CONTRIBUTING.md committed; README has provenance + license
  sections. Server running via `python app.py --server`.

### Next step
1. Owner: decide remaining public-release kit (branch protection,
   templates, CoC, name-collision check on GitHub/PyPI) and make the
   repo public.
2. On contributor PRs: I vet the technical side (diff review, sandbox
   run, provenance/boundary checks), owner merges.

## Night 8 (2026-12-21, continued — lobbying "hit on it", data options, public scrub)

Owner: attack the lobbying 403 the way Hansard was solved; give users
the choice of prebuilt data vs building their own; strip every trace of
the local network + hardware from all repo files.

### Lobbying — solved the honest way
- Direct portal access: dead end, verified hard. Full browser headers →
  403 `cf-mitigated: challenge` (Cloudflare JS challenge on the whole
  host, IP-reputation based). Even a real browser engine (hidden
  QtWebEngine page on the X display, 45s) never cleared it.
- But the portal only searches official files, and the archive keeps
  landing fresh copies (latest 200 snapshot of the registry zip: 4 days
  old). So "live lookup" becomes "always-current official data":
  - `core/updates.py` — `latest_wayback_200()` (CDX, newest 200 only),
    live-host-first download with archived fallback, and append-only
    merges: `only_new` on both lobbying connectors (new rows by
    record key; entities only for new records; existing rows untouched).
  - `canopy.py update [lobbying_mcr lobbying_reg]` CLI +
    `POST /api/update/<source>` + an **Update** button on the Sources
    tab (server-side, second in-process connection, console logging).
  - Bug caught in testing: my first CDX reader took the *oldest* of the
    last 10 snapshots (a 2023 file → 533 stale rows inserted); identified
    by the wrong snapshot_at, deleted by capture_date window, selector
    fixed. Both updates then verified idempotent: 0 new records,
    correct latest snapshots (registry 2026-12-18, MC&R 2026-12-18).
  - Latent bug found & fixed in passing: `fetch_lobbying` saved the MC&R
    zip as `mcr.csv` without extracting it (the original ingest was
    done by hand) — `canopy.py setup lobbying_mcr` would have failed.
    Both setup and updates now download + extract properly; the CKAN
    resource matcher now keys on format/URL, not just the file name.
  - `QUEUED_SOURCES` is now empty; README "Remaining" replaced with an
    honest "what not-local means and how it stays closed" section.

### Data: two options (prebuilt vs build-your-own)
- `canopy.py bundle` — dataset-only export (sources, records,
  entity_mentions; no user state) → zstd -9 → **1.34 GB** from 3.4 GB.
  Verified: de-compressed bundle opens, 8,832,444 records / 11 sources /
  25.7M mentions, Poilievre 78,550 mentions, zero groups/saved/merges.
  Ready for a GitHub Release (under the 2 GB asset limit).
- README: "Getting the data: two options" — Option A prebuilt
  (`zstd -d … -o data/canopener.duckdb`), Option B `canopy.py setup`.
  First bundle built: data/bundle/canopener-data-2026-12-21.duckdb.zst.

### Public scrub (local network + hardware details)
- Stripped from README, CONTRIBUTING, NOTES, docs/: LAN IPs, Wi-Fi/docker
  interface details, /home/bear paths, "DGX Spark"/GB10 hardware specifics
  → generic ("the build machine", "your LAN address", "a local machine").
  Kept: app behavior notes (LAN-only bind, 0.0.0.0 flag) and the
  /snap/gnome libminizip fallback (generic on any machine with that snap).
- Final repo-wide grep: clean. (Old commits still contain the earlier
  drafts — a history rewrite is available on request before going
  public; not done unilaterally since the commit log is part of the
  provenance story.)

### State
- Lobbying: 2 sources updatable (button + CLI + API), idempotent,
  provenance-per-row (bulk_live vs bulk_archived + snapshot).
- Bundle file ready at data/bundle/ (gitignored); needs a GitHub
  Release upload (owner's token).
- Server running via `python app.py --server` (LAN + loopback).

### Next step
1. Owner: upload data/bundle/canopener-data-2026-12-21.duckdb.zst as a
   GitHub Release asset (name it canopener-data-2026-12-21.duckdb.zst),
   test `python canopy.py update` from a terminal, click Update in the
   app. Say the word about the history rewrite.
2. Public release kit (branch protection, templates, CoC) when the
   repo goes public.

## Night 9 (2026-12-21, continued — the record card, "pump it out")

Owner found the reference: DeepSearchX's card ("pump out a card… highlight
that card… copy that card… this is steroids" — Oct 4 stream, 00:38:25,
transcripts at dsx-research/). Screenshots of three of his cards
(lobbying MC&R, travel, grants) defined the spec. Built it and beat it:

- **`app/static/card.js`** (new, no libraries) — canvas-rendered card:
  - per-source layout builders: lobbying_mcr (Monthly Communication),
    travel (Travel Record: total/airfare/duration, itinerary, cost
    breakdown), grants (Grant/Contribution), contracts (Government
    Contract), generic fallback for the other six sources;
  - header band (GOVERNMENT OF CANADA RECORD / type / title / subtitle /
    date / REF) with our can logo; stat boxes; white sections with corner
    accents; footer band with reference + CanOpener mark;
  - **highlight tools**: rectangle/circle, color picker, undo, clear —
    drawn over the card, survive re-layout;
  - **layout modes**: Balanced / Who / Money / Evidence — Evidence moves
    the provenance section up and expands it (dataset, record ref, fetch
    method in words, captured, snapshot, source URL, mirror, local id);
  - **zoom** 30–300%; **Copy image** (clipboard), **Copy as text**
    (structured plain text — ours, he doesn't have it), **Export PNG**;
  - entry point: **Pump out the card** button in the record drawer.
- Verification (headless QtWebEngine, real page + real API): rendered
  balanced + evidence captures to PNG and inspected visually; smoke test
  opened a card for **all 10 sources** — every one rendered.
- Bugs caught: (1) `wrap()` added "…" to any line count equal to
  maxLines even when nothing overflowed — every field got a fake
  ellipsis; fixed with an explicit overflow flag. (2) PyQt6
  `runJavaScript` returns plain `str` (no QJSValue) and requires a real
  callable — test harness fixed accordingly.
- The DSX transcript line is "this is steroids", not "final boss" — the
  over-the-top movie/game references the owner remembered landed there;
  the card feature set is exactly what the screenshots show.

### State
- Card feature live in the running app (static files, no restart needed).
- Server running via `python app.py --server` (LAN + loopback).

### Next step
1. Owner: open any record in the app → Pump out the card → try highlight,
   Evidence layout, Copy as text, Export PNG. Tell me what to sharpen.
2. Optional later: card for entity dossiers (multi-record), AI summary
   row (local model), share to a file/URL.

## Night 10 (2026-12-21, continued — rename card→report, gap scan, two quick wins)

- **Naming raised** (owner): "card" → **report**. Renamed across the app:
  file card.js → report.js, window.Card → window.Report, modal
  "Government record report", button **Produce the report**, toasts,
  export filename canopener-report-*.png, README + help panel. Internal
  DOM ids report-modal/report-canvas etc. Re-verified render end-to-end
  after rename. (Historical docs keep "card" when quoting the reference
  system.)
- **Gap scan of the reference system** (transcripts re-read at
  dsx-research/ + intel docs). We are at or past parity on: one-button
  cross-DB search, filters + totals, report w/ highlight+copy+export,
  field parsing, deep links, exact/loose + dates + amounts, CSV with
  links, favorites/saves, local resilience, elections. Where he's ahead:
  see the gap list delivered to the owner (LLM layer = his signature;
  bills tracker + committee evidence + pre-2015 Hansard + public
  accounts/sovereign lending/finance debt + deeper estimates detail =
  data scope; watchlist push flags + amendment clumping + name
  skip-through = workflow; YouTube/news = out of scope for a records
  app).
- **Quick wins closed this round:**
  - **Sort** — newest/oldest/largest/smallest (DSL `order`, UI select,
    verified: contracts amount_desc 13B→4B→3.7B; amount_asc negatives
    first).
  - **Reference-number search** — DSL `ref` matches `source_ref`
    (ILIKE, partial OK; "you only need a reference number"), UI field +
    help entry, verified (ref 707577 → the exact Williams Lake filing).
- Server restarted for the server-side changes (LAN + loopback).

### Next step
1. Owner picks from the gap list — suggested order: (a) LLM layer with a
   local model (report summary + NL→filters, fully offline), (b) bills
   tracker (LoP open data), (c) watchlist push flags, (d) amendment
   clumping.
2. Hansard party filter needs one re-ingest of the local XML
   (affiliation was in the XML, dropped at ingest) — trivial if wanted.

## Night 11 (2026-12-22 — program-state repair: wipe-and-redo, first-time installer, live proof)

- **The incident, explained.** The "remove DB and test" step left the live DB
  damaged (canadae + committee_evidence wiped, intl_obligations partial).
  Two causes: (1) `connectors/base.py ingest()` deleted a source's records
  *before* loading, outside any transaction — a failed re-ingest wipes the
  source; (2) two orphan processes from the previous session (a
  `restore_evidence.py` running 94 min against the old production DB, and an
  abandoned full `setup` run, 1 h 01 min) were still alive when the incident
  happened — the incomplete restore was one of them. Both killed; neither
  should exist: re-runs are now idempotent, so there's no reason to hand-roll
  restore scripts.
- **Atomic ingest (the root fix).** `ingest()` now wraps delete + load +
  sources-upsert in one transaction; any failure rolls the delete back.
  Proven: corrupted a source CSV, re-ingested → ingest fails, and every
  prior record + entity mention is intact (previously: wiped).
- **First-time installer = full dataset.** `install.sh --full`,
  `install.bat --full` and `canopy.py setup all` now build **all 23**
  auto-downloadable sources (previously 9 — a fresh install could never have
  had a complete DB). `all` excludes YouTube (`needs_key` marker: it needs
  YOUTUBE_API_KEY and is built via `canopy.py youtube`).
- **Re-runnable fetchers.** Every bulk fetcher now skips files it already
  has (grants 2.5 GB, travel, contracts, contracts_pd, ati, elections,
  elections_results, spend, lobbying_mcr/reg). A crashed install re-runs
  without re-downloading — "re-running is safe" is finally true.
- **The government moved/deleted official files** (the same "deleted
  records" pattern DSX documented), caught live during the rebuild:
  - **grants** — CKAN display names were reworded; the old name-match fell
    back to the "Nothing to Report" supplement (different schema →
    KeyError 'ref_number'). Fix: exact name → URL-suffix → filtered fallback
    (nil/supplements excluded).
  - **CanadaBuys** — `cbcomplete.csv` deleted ("blob does not exist").
    Replaced by two files: 2023-06→present (65 MB) + legacy 2009-2023
    (834 MB), same schema. Fetcher pulls both; the connector now ingests
    every `*contractHistory*.csv` in the dir (full 2009→ history).
  - **Elections Canada** — the contribution zip (`od_cntrbtn_audt_e.zip`)
    404'd within the hour after we pulled it (deleted-again). Cached the
    already-downloaded 2.3 GB CSV; fetcher now validates zip magic before
    saving (bot-wall pages return HTTP 200 HTML — previously stored as
    .zip → BadZipFile; applies to elections + both lobbying fetches).
  - **elections_results** — CKAN `/download/x` paths dead; resource URLs
    now resolved by stable display-name prefix (survive re-publishes).
  - **intl_obligations** — the live file is now 258 rows (FY2013→2025): the
    pre-2013 fiscal years were deleted from the official host and the
    Wayback snapshots are too small to restore the 7,299-row original.
    Documented coverage ceiling, honestly.
- **canadae resolved — it was never needed as a source.** No code, files or
  trace of the ad-hoc `canadae` (1,543 rows) survived anywhere. It was an
  Elections Canada contribution/leadership slice; that data ships in full in
  the `elections` source (6.6M contribution records, donor + recipient).
  Added the missing `Leadership contestant` column → extra field + entity
  (role `leadership_contestant`), so the DSX "search Carney's leadership
  contributions" dig works out of the box. canadae dropped as a separate
  source: not reproducible, not required.
- **Wipe-and-redo proof (the point of the exercise).** Production DB
  deleted and the full pipeline re-run from an empty schema: first pass
  ingested 16 sources (2.5M records, incl. full 502,360 Hansard + 1.34M
  proactive-disclosure contracts from the local corpus); 7 failed on
  external causes (Internet Archive 503 outage + the file moves above) —
  exactly the case `run_setup`'s continue-on-failure + "re-run later" list
  is designed for. All 7 re-ran with the fixed code (local-corpus ingests
  done: elections 6,600,283 + elections_results 6,962; committee evidence /
  lobbying / grants / contracts / estimates following).
- **IA-outage resilience.** committee_evidence + hansard fetchers fall back
  to the local corpus when CDX is down (a first-time installer with no
  local files still fails clearly, as it should). Estimates: one short live
  probe per fiscal year (canada.ca times out from this box), then archive
  listing — no more 8-minute-per-file dead-tries.
- **Live-search proof rewritten (item 1, done properly).**
  `tools/verify_live.py` now runs the true per-DB-missing test: a scratch
  copy of the DB; for each live section, delete the source, run the actual
  app against it, /api/sources must report 0 local records (missing state
  confirmed), then /api/live (consent granted) must return the same records
  the full bulk index holds (ref+amount / ref+title / ref / amount+month+
  title; ATIP title+date). `--quick` keeps the live-vs-bulk-only mode.
- **Verification.** app.js syntax OK (esprima, ES2020 syntax neutralized —
  the old "Line 4 ILLEGAL" was the parser, not the code); server smoke on a
  scratch DB: /api/health, /api/sources, /api/search, /api/watch all 200;
  watch add (POST) 200; live consent gate correct.

- **Estimates fixed end-to-end (last broken source).** Five compounding
  faults: (1) the header sniff was an off-by-one that always failed
  (`data[:12]` vs a 13-byte check); (2) per-FY CDX prefix scans of the deep
  canada.ca path are broken server-side (504/empty) — only the *parent*
  prefix works; (3) archived dirs use short FY form (`2021-22/`) while the
  live site uses long (`2021-2022/`), and 2021-22 file names carry an FY
  prefix while later years don't; (4) some snapshots are served gzip-encoded
  (the raw bytes were being saved as "CSV"); (5) connector cells: NaN →
  "nan" strings, per-FY header-row positions vary, and purpose-format tables
  have no recognizable header. New `fetch_estimates` (one parent-prefix
  listing + per-file capture queries, multi-capture rotation,
  `_looks_csv` + `_maybe_gunzip`) and a header-scanning `_load_detail` with
  file-level skip. **22,187 records** in (org + transfer + standard objects +
  statutory + purpose detail, 2021-22 → 2025-26; 2025-26 has no statutory
  file, 2026-27 not yet archived — both picked up automatically on the next
  run).
- **CRTC decisions, notices & orders + hearing transcripts (new source).**
  The live site is Cloudflare-walled from this machine, so the corpus is
  built from the Internet Archive: every archived page under
  `crtc.gc.ca/eng/archive/` (two filename eras: `dt82-13.htm` pre-2003,
  `2011-379.htm` after — back to 1984) plus `eng/transcripts/` (1998→).
  The archive's CDX backend is load-balanced and serves different partial
  subsets per call, so enumeration runs multi-pass until a pass adds nothing
  (collapsed urlkeys; unccollapsed scans burn the row limit on capture
  volume). Each page = one record: Dublin Core metadata (title, issued,
  type, subject keywords — pre-~2011 pages use `dc.*` names, newer
  `dcterms.*`, both handled; malformed dates like `2009-28-28` dropped) +
  full text in `extra.content` so search covers the body. `source_url` is
  the live official page, `mirror_url` the archive snapshot. **9,597
  records** (decisions 39% / transcripts 22% / orders 19% / notices 16% /
  policies 4% / bulletins 2% / undated docs; 1984-04-27 → 2026-07-24).
  Recent years are sparsely archived (2023: 218, 2024: 188, 2025: 182) —
  the ceiling is the archive's, honestly documented in the source's
  tos_notes.
- **Corporate ownership (item 8, v1).** Owner confirmed the DSX source =
  Corporations Canada (the federal registry). `corporations.canada.ca` does
  not exist (NXDOMAIN); the real one is
  `ised-isde.canada.ca/cc/lgcy/fdrlCrpSrch.html?lang=eng` — a form POST
  (name / corporation number / business number) with server-rendered results,
  20 per page. Wired as a new live section `corp` (POST fetch + card
  parsing + `rel="next"` pagination, 5 pages max), seeded in
  `_seed_sources` (class B), EN+FR names indexed as `corporation` org
  mentions. Verified end-to-end: "Brookfield" → 31 cards with status +
  numbers, cached locally as on-demand fetches. The detail pages are
  JS-session shells (directors not scrapeable) — v1 scope is search results,
  documented.
- **Cache dir standardized on `data/sources`.** The 11G of source caches
  lived there; `data/cache` was 737M of stale leftovers. All `--cache-dir`
  CLI defaults (setup/update/youtube) now point at `data/sources`; nothing
  else hardcodes a path.
- **Watchlist restored + re-scanned.** The 4 pre-wipe watches (Telesat,
  Dominic Barton, Accenture, Brookfield) are back and re-scanned against the
  full 13.08M record DB: **5,232 hits** (Brookfield 2,216 / Telesat 2,039 /
  Accenture 929 / Barton 48 — up from 3,817, the new CRTC + estimates
  records added 1,415).

### State
- Production DB complete: **25 sources, 13,082,715 records** (incl.
  estimates 22,187 + crtc 9,597; 34.9M entity mentions). All 20 bulk
  auto-sources + 5 live-class rows (grants/travel/contracts/ati A+B, corp B —
  now seeded into the production `sources` table via the app's own
  `_seed_sources`, which a prior server run had only done for the scratch DB).
  Prebuilt bundle: `data/bundle/canopener-data-2026-12-23.duckdb.zst`
  (2.34 GB, rebuilt to carry the corp source row).
- **Per-DB-missing live proof: PASS.** `tools/verify_live.py` (scratch copy,
  each source deleted, the real app run against it): grants PROVEN 87/87 in
  bulk; travel PROVEN* 68/71; contracts PROVEN* 90/94 (the 4 misses are empty
  portal rows — no title/amount/date to match); ATIP PROVEN 89/89. In every
  case the missing local DB was confirmed and the live portal returned the
  same records the bulk index holds. Three latent harness bugs fixed on the
  way: the restore `ATTACH` used `current_database()` (a bare name, not a
  path), the restore `SELECT *` over a JOIN returned both tables' columns, and
  the missing-state check required the `live` flag on a bulk-only source
  (`contracts_pd`) that never carries it.
- Coverage ceilings (honest, documented in-source): committee evidence
  ends 2015-06-18; committee meetings start 2025-11; intl_assistance ends
  2016-17; intl_obligations 2013→ (pre-2013 deleted upstream); CRTC recent
  years sparse (archive coverage); estimates 2021-22→ (2026-27 pending
  archive capture).

### Next step
1. Commit the night's changes (crtc connector + fetcher, estimates fetcher +
   connector, corp live section, verify-harness fixes, cache-dir default,
   NOTES) and push.
2. YouTube still needs the owner's YOUTUBE_API_KEY (`canopy.py youtube
   --handle @channel` is fully wired, waiting on the key).
3. Known follow-ups: CRTC archive coverage of recent years grows over time
   (re-run `setup crtc` to top up); corp detail pages (directors) would need
   a session-driven scraper — out of scope for v1.

## Night 12 (2026-12-23 — report redesign, themes, grants fields, work plan)

### Report modal invisible — fixed
The card→report rename changed the HTML ids (`#reportmodal`, `.reportwin`,
`#report-canvas`) but style.css still styled the old names, so "Produce the
report" rendered the sheet as an in-flow block at the bottom of the page
instead of a modal. Renamed the four selectors.

### Theme system
`data-theme` on `<html>`; `<select id="theme">` in the header; persists to
localStorage `canopener.theme`; `?theme=` URL override via an early head
script. Three looks:
- **default (plain Canadian)** — lighter dark palette, no flag backdrop
  (`--bg-deco: none`)
- **CPC** — blue accent, C-logo flag backdrop
- **Liberal** — red accent, flannel-arm flag backdrop
Owner color correction: CPC is blue, Liberals red, default should look
nothing like the old theme. Flags only in the party themes.
Real flag assets (owner-supplied): `flag.webp` (2:1), `flag-cpc.png` +
`flag-liberal.png` (split from one composite via PIL at the seam).
Hand-drawn SVG flags removed. `body::before` renders the backdrop at ~.05
opacity; `html { background: var(--bg) }` so the z-index:-1 layer shows.

### report.js rewritten — "official sheet of record"
Paper/ink/red palette (PAPER #f7f4ee, INK #1b2434, RED #c8341f). Masthead
(letter-spaced kicker, dashed date stamp with REF, type line, title),
identity strip, red-tick sections with hairline k/v rows, FULL TEXT block
for long `extra.content`, dashed provenance stamp + "VERIFIED LOCAL" mark,
footer with the theme's flag (aspect-correct via `flagSpec()`) + print
date. Layout modes reorder + focus (non-focus sections at alpha .55).
Deep link `?report=<record_id>` opens record + report; theme change calls
`Report.retheme()`. Bug fixed on the way: `layoutRecord` must set
`L.rec = r` (provenance rows use it).

### Grants: six dropped fields recovered + DSX card text traced
The DSX grant card's narrative is an **AI rewrite, not a government
field** — assembled from owner_org_title + agreement_value +
recipient_legal_name + dates + description + **expected_results_en** (the
card's highlighted phrase comes verbatim from there). Cyan/yellow
highlights = the owner's own interest keywords; "+ N fields" = official
fields the card hides. Live record pages are SPA shells. Our connector was
ingesting 11 of the CSV's 40 columns; it now carries 17
(`expected_results`, `additional_information`, `program_purpose`,
`recipient_country`, `recipient_postal`, `amendment_number`). Re-ingested
all 1,383,317 grants (server stop/restart, atomic); **1,067,520 records
carry expected_results**. Report surfaces EXPECTED RESULTS / ADDITIONAL
INFORMATION sections. Owner approved auditing the other connectors for
dropped fields (workplan D) and leaving LLM integration hooks (workplan E).

### Work plan + protocol
`WORKPLAN.md` added: six chunks (A install/onboarding — blocked on the
owner's 5 install-flow decisions; B update generalized to all blobs with
measured timings + probe mode; C connector lint gate + user plugins; D
dropped-fields audit; E LLM hooks; F closeout + bundle rebuild). Protocol
(owner-set): per chunk — DONE report, ask for changes, then next step; no
chunk starts until the previous is approved.

## A2 installers: 8-run CI battle + handoff (2026-12-25)
Three-platform installers (Windows .exe / both macOS .dmg / Linux
.AppImage) + source ZIP ship via `.github/workflows/release.yml`
(owner-fired, tag default app-<today>). Eight runs to green-on-builds;
root causes in order: macos-14 label gone (→ macos-15-intel),
EXE(version=) is a Windows version-resource file (→ BUNDLE/Info.plist),
macOS needs the BUNDLE() wrapper, linuxdeploy moved org (404s saved as
"binaries"), Inno `{#Const}` syntax + script-relative paths, AppDir
needs an executable AppRun, zip job drew near-full multi-cloud nodes 3×
(→ ZIP build moved into the linux job), linuxdeploy C++ 1-alpha
contract — read from source: desktop file in usr/share/applications/,
icon in the hicolor tree, `--output` is an output-PLUGIN selector,
AppImage lands in the CWD — and `gh release create` (positional asset
args + needs a checkout to mint the tag). All five build jobs green on
the final code (runs 5–8); release job fixed at 8b4286b; final publish
run pending, or the owner's GitHub Copilot fix ("Fix as suggested" =
the checkout addition) — next session pulls first and reconciles.
Owner policy: the repo stays PRIVATE until the actual public release
(private releases, owner-only; unauthenticated API 404s; 500 MB
artifact-storage cap).

## Parked — "private repo, yet the Mac app got the data from GitHub?" (2026-12-25)
Owner question, parked by owner request — revisit later (distribution
design). APP SIDE FIXED 2026-12-26: the data screen now probes the piece
URL before starting and refuses with a clear message when the release is
unreachable (see the 2026-12-26 entry below); the owner's distribution
decision (public release / public data repo / official-only) is the
remaining open item.

- Facts established: the repo is private; unauthenticated requests to the
  private release asset URLs return 404 (tested: bundle parts under
  data-2026-12-23, per-source pieces under 2026-12-23, and the release
  pages) — GitHub gates the private releases correctly, the app sends no
  credentials, so end users CANNOT reach the prebuilt sets today.
- The Mac smoke test's data download came from the "Local · Official"
  route: the app fetches the official public government sources directly
  (open.canada.ca CKAN, CanadaBuys, Parliament of Canada, StatsCan,
  Hansard/committee feeds) — public endpoints, no GitHub involved.
- The "from GitHub" impression came from the app's own wording (the
  prebuilt option + release notes mention the published set); the only
  GitHub-bound paths are Prebuilt (bundle + pieces), which are 404 for
  anyone without repo access.
- OPEN for later: how should end users get the prebuilt sets while the
  repo stays private? Options to weigh: publish the data release public
  (the underlying data is public government data, provenance intact),
  token-gated distribution, or Official-source-only for the public build.

## 2026-12-25 (cont.) — smoke test fallout, two fixes
- Owner smoke test on first installers: macOS arm64 PASSES (install clean,
  app launched, data downloading via the official sources). Windows .exe
  FAILED at the final step — Inno ran the WebView2 bootstrapper out of
  {tmp}: "CreateProcess failed: code 1392" (ERROR_FILE_CORRUPT; AV
  quarantines freshly extracted temp exes). Fixed (3 layers): bootstrapper
  ships in the app folder and stays after install; the [Run] step skips
  when the file is missing/short (Check + 500 KB floor); workflow fails
  the build if the bootstrapper download lands short; and the app itself
  (app.py _ensure_webview2) installs the bundled bootstrapper on first
  launch if the runtime is still missing, else points at the Microsoft
  download page and exits. Needs: a fresh full run + owner's Windows
  re-test. Linux AppImage: left to a user to test (owner decision).
- Release job contention: same-day re-runs collide on the default tag
  app-<date> ("a release with the same tag name already exists"). Fixed:
  the Create release step now deletes the existing release (removes the
  tag too) and republishes the current build. Note for the owner: the
  "Re-run failed jobs" button re-runs the OLD workflow code from the
  original commit — workflow fixes only take effect in a FRESH run.

## 2026-12-25 (cont. 2) — Copilot .iss fix + certification phase (release gate)
Owner: installer now fixed (by Copilot); "do nothing more than document."
- Copilot audit: the 3 commits since fb18497 (d0dcd6b + PR#2 merge b258ff1
  + 7b0fd72) touched ONLY packaging/CanOpener.iss — nothing else
  (owner's "only touched the installer" belief CONFIRMED). Progression:
  FileSize() → GetSizeOfFile() → FindFirst/SizeHigh-Low (Inno 6.7.1
  rejected the first form). Final logic behaves as intended (2 MB passes,
  94 KB fails, missing → skip).
- CRITICAL finding (verified via git): the PUBLISHED release tag
  app-2026-12-25 points at 8b4286b — BEFORE all the Windows fixes. Its
  release job had no delete/recreate + the dead bootstrapper URL, so the
  published Windows .exe embeds the 94 KB Bing redirect page in {tmp}
  (the original 1392/corrupt-install bug). Mac/Linux artifacts in that
  release are fine (paths unchanged), Windows is broken. => a fresh
  workflow_dispatch run from main (7b0fd72) is required before Windows
  can be certified; do NOT certify Windows from the current release.
- Linux (this box = aarch64) — partial, DONE headless: app boots;
  /api/health 200 ok:True sources:25; /api/onboarding 200 (bundle tag
  data-2026-12-23, 24 sources, presets quick/minimum/money/parliament
  resolve); index.html 200 (22 KB); fresh 1.3 MB DuckDB created (schema +
  seeded sources + default keep-all). Cosmetic: scheduler-thread
  core-dump on process teardown (post-checks) — non-blocking. Still
  needed: the x86_64 AppImage as-installed on the owner's box.
- Plan (A2.1 in WORKPLAN): certify mac + windows as-installed from the
  FRESH republished release; release gate = both green → go public +
  final release.

## 2026-12-25 (cont.) — Windows smoke test round 2: two new failures, fixed

Owner screenshots from the new installer test, both diagnosed:

1. **"There was a problem installing. Error code: 0x80040c01."** (Edge
   logo, Help/Close) — that is NOT CanOpener's installer; it is the
   Microsoft Edge installer stack's failure dialog. The WebView2
   (Evergreen) runtime install failed on the owner's box — 0x80040c01 is
   the generic "install failed" HRESULT that shows up with the
   Edge/Chromium installer family (Edge, WebView2 bootstrapper, Chrome/
   Google Update, Brave). The old .iss ran the bootstrapper as a blind
   [Run] waituntilterminated step, so the failure produced only the
   bootstrapper's own cryptic dialog.

2. **"Failed to load Python DLL
   C:\Users\Shred\AppData\Local\Programs\CanOpener\_internal\python312.dll.
   LoadLibrary: The specified module could not be found."** — the
   PyInstaller bootloader error 126. Verified by reading the ACTUAL
   python312.dll import table (Python 3.12 embed, pefile): its only
   non-in-box dependency is VCRUNTIME140.dll (the Visual C++ 2015-2022
   runtime); every api-ms-win-* it imports is UCRT, in-box on Windows
   10. A machine without the VC++ redist loads the exe fine (the
   bootloader is statically linked) and dies exactly here. Second
   candidate cause on this machine: AV quarantine of the freshly written
   unsigned DLL (same AV that caused the 1392 temp-exe event) — a
   quarantined file gives the identical 126.

Fixes (runtime issue — the user needs NO Python and NO redist, the app
carries both):
- packaging/vcruntime/ — seven MSVC 14.44 x64 runtime DLLs
  (VCRUNTIME140.dll, VCRUNTIME140_1.dll, MSVCP140.dll, MSVCP140_1.dll,
  MSVCP140_2.dll, MSVCP140_ATOMIC_WAIT.dll, MSVCP140_CODECVT_IDS.dll),
  extracted from the official vc_redist.x64.exe (aka.ms/vs/17/release,
  the current one: file version 14.44.35211.0). The set is the closed
  import closure (verified with pefile: nothing outside it but UCRT).
  Redistributable per the MSVC license. ~900 KB.
- canopener.spec — on Windows, the vcruntime dir ships as data into
  _internal (the onedir contents dir, which the bootloader adds to the
  DLL search path ahead of System32). Windows-only (os.name guard), no
  effect on mac/linux builds.
- app.py — two real bugs found while wiring this up: (a) _ensure_webview2
  read HKLM via the WOW6432Node (32-bit) path, but a 64-bit process reads
  the native 64-bit HKLM view — so a SYSTEM-WIDE WebView2 runtime was
  invisible and the app would "not find" a runtime that is present; the
  path is now plain for both HKCU and HKLM. (b) the manual-download
  message pointed at the DEAD fwlink linkid=2146403 (Bing redirect page);
  it now points at the working link (LinkId=2124703, the same ~2 MB
  bootstrapper the installer bundles).

Fixes (installer issue — make the failure explainable, not fatal):
- CanOpener.iss rewritten [Code]: the WebView2 bootstrapper now runs from
  CurStepChanged(ssPostInstall) via Exec (not blind [Run]) so the result
  is verifiable; the runtime is then checked in the registry (same four
  Evergreen GUIDs + 86.0.622.0 floor as app.py, HKCU + HKLM64) and if it
  is still missing the owner gets one clear message: app retries at
  first launch, manual URL (the working one), and the escape hatch
  (CanOpener.exe --server + browser, no WebView2 needed). The app
  itself verifies it installed completely: {app}\CanOpener.exe and
  {app}\_internal\python312.dll must exist at usable sizes or the
  installer says so out loud with antivirus guidance (Protection history,
  restore/exclusion, re-run) — this is the owner-machine AV scenario,
  which a post-copy check catches. Bootstrapper size guard kept in the
  final FindFirst/SizeHigh-SizeLow form (FileSize()/GetSizeOfFile() do
  not compile under Inno 6.7.1 — battle log #10). All Pascal used
  re-verified against the official docs: FindFirst two-arg + TFindRec
  SizeHigh/SizeLow, StrToIntDef, HKLM64, RegQueryStringValue,
  MsgBox(text, typ, buttons), Exec(..., ewWaitUntilTerminated, RC).

Verified here: local aarch64 frozen build from the changed spec still
boots (server up, /api/health ok:True sources:25); vcruntime DLL import
closure + PE sanity checked with pefile; python312.dll import table
checked against the real 3.12 embed DLL. NOT verifiable here: the
Windows onedir layout from this box (CI builds it) and the ISCC compile
(no Windows toolchain on this machine) — the first fresh workflow run is
the compile check; every construct used is doc-verified.

State: the published release app-2026-12-25 is STILL the stale one from
8b4286b (see CRITICAL note above) and predates everything here too. A
fresh workflow_dispatch run from current main is required before the
owner re-tests Windows; do not certify from the current release.

## 2026-12-25 (cont.) — CI run after the round-2 push: Inno compile failure, fixed

The fresh run's windows job failed at ISCC (Inno 6.7.1): "Error on line 53
... 'BEGIN' expected." Root cause: `;`-prefixed lines are comments only in
Inno's SCRIPT sections ([Files] etc.) — the [Code] section is Pascal, where
`;` is a statement separator, so the four `;` comment blocks I had written
there (mirroring the [Files] comment style) were garbage to the compiler.
(The 7b0fd72 .iss — which CI had never actually compiled, since it merged
after the last green run — had no comments in [Code] at all, so this went
unnoticed.) Fix: converted all four [Code] comment blocks to Pascal `{ }`
block comments (no `{`/`}` inside the comment text — Pascal comments do not
nest, so the original "Clients\{guid}\pv" wording would have terminated the
comment early), and swapped `Cardinal` for `Integer` in FileMissingOrSmall
(Cardinal is not in Inno Pascal's documented type list; Integer covers the
thresholds used). Everything else in the [Code] re-verified: try/finally
(exact pattern from the official FindFirst example), const arrays of String,
StrToIntDef, HKLM64, RegQueryStringValue, MsgBox(text, typ, buttons),
Exec(..., ewWaitUntilTerminated, RC), preprocessor {#...} inside [Code]
strings. Needs: one more run.

## 2026-12-25 (cont.) — second CI failure: typed const array, [Code] rewritten to bulletproof form

The run after the #11 fix failed at ISCC again: "Error on line 57 ...
is ('=') expected." Line 57 was `GUIDS: array[0..3] of String = (...)`.
The official "Pascal Scripting: Introduction" page states the rule
explicitly: "No typed constants (const X: Integer = 1). Only untyped
constants (const X = 1)" — and the compiler source (RemObjects
PascalScript, uPSCompiler.pas, DoConstBlock) shows the exact error path:
after the const identifier the parser expects `=` (ecIsExpected), which
is the error text in the CI log verbatim.

Deeper audit of the same compiler source found the real trap: the
const-expression parser (ReadConstant/ReadFactor) accepts only scalar
const values — strings, integers, reals, previously-defined consts, and
parenthesized single-expression grouping. There is no array-literal
case, so even the "fixed" untyped `GUIDS = ('a','b','c','d')` would
have been the next failure ("close round expected" at the comma).

The [Code] is therefore rewritten in the only fully bulletproof form,
with every construct now verified against BOTH the official docs and the
compiler source, not just the docs:
- GUIDs as four separate untyped string consts (GUID1..GUID4);
  HaveWebView2Runtime is an explicit 8-way or-chain over HKCU/HKLM64.
- BuildAtLeast rewritten with scalar vars only (no static array vars).
- `High(GUIDS)` dropped (docs: Low/High/SizeOf "must be used with a
  variable, not a type").
- Verified in compiler source: Integer-vs-LongWord comparisons are
  compatible (IsCompatibleType: IsIntType(x) and IsIntType(y);
  SizeHigh/SizeLow are LongWord per the official FindFirst page);
  comma-separated var declarations (DoVarBlock); builtins Pos/Copy/
  Length/StrToIntDef (registered in the compiler); `#13#10` string
  escapes (ParseString/ChrToStr); `Result := ...; Exit;` matches the
  "No Exit(Value)" rule; function declaration order avoids forward
  references.
- Prototypes re-checked against the official support-functions pages:
  FindFirst/FindClose/TFindRec(SizeHigh/SizeLow), RegQueryStringValue
  (HKEY) + HKCU/HKLM64, Exec(..., SW_SHOWNORMAL, ewWaitUntilTerminated,
  RC), MsgBox(..., mbError/mbInformation, MB_OK), ExpandConstant,
  CurStepChanged(CurStep: TSetupStep) + ssPostInstall.

State: needs one more run. The windows job's ISCC step is the compile
gate for this whole [Code]; if it passes, the next failure (if any) can
only be runtime behaviour on the owner's box.

## 2026-12-25 (cont.) — third CI failure: HKEY not a type in 6.7.1; full audit against the 6.7.1 source

The run after the #12 rewrite failed at "Error on line 110: Unknown type
'HKEY'" — my `HaveRuntimeIn(keyType: HKEY; ...)` parameter. This time the
root cause was a VERSION mismatch between the docs and the compiler: the
current documentation (and the current issrc main branch) register
`HKEY` (`RegisterType('HKEY', 'HANDLE')`) and document
RegQueryStringValue with `RootKey: HKEY`, but the Chocolatey Inno **6.7.1**
that CI installs registers the built-in as
`function RegQueryStringValue(const RootKey: Integer; ...)` (verified in
Projects/Src/Shared.ScriptFunc.pas at tag is-6_7_1), and its type table
(Projects/Src/Compiler.ScriptFunc.pas at the same tag) has no HKEY/HANDLE
at all. HKCU/HKLM64 are registered as Integer constants
(RegisterConst) in both. Fix: the parameter is now `Integer`.

This round the WHOLE [Code] was audited against the 6.7.1 source, not the
current docs:
- Type table at is-6_7_1 (Compiler.ScriptFunc.pas): TFindRec (Name,
  Attributes: LongWord, SizeHigh/SizeLow: LongWord, TFileTime fields,
  FindHandle: THandle), TFileTime, TMsgBoxType, TSetupStep, TExecWait,
  TExecOutput, TWindowsVersion, TArrayOfString, DWORD/UINT/BOOL/... —
  every type annotation in the [Code] (String/Integer/Boolean core
  types, TFindRec, TSetupStep) is in it. HKEY was the only one that
  wasn't.
- Function signatures at is-6_7_1 (Shared.ScriptFunc.pas):
  RegQueryStringValue(RootKey: Integer; ...), FindFirst(FileName: String;
  var FindRec: TFindRec), FindClose, MsgBox(Text; TMsgBoxType; Integer),
  Exec(Filename, Params, WorkingDir; ShowCmd: Integer; Wait: TExecWait;
  var ResultCode: Integer), ExpandConstant, StrToIntDef(S; LongInt).
- Constants at is-6_7_1: HKCU, HKLM64, SW_SHOWNORMAL, MB_OK,
  ssPostInstall (TSetupStep enum via RegisterRealEnum),
  ewWaitUntilTerminated (TExecWait), mbError/mbInformation (TMsgBoxType).
- The Pascal Script compiler bundled with 6.7.1 is a pinned submodule
  (Components/UniPs -> remobjects/pascalscript@d6e2543); its
  uPSCompiler.pas was pulled and re-verified for: const values are
  scalars only (ReadFactor has no comma/array case), comma-separated var
  declarations (DoVarBlock), Integer-vs-LongWord compatibility
  (IsCompatibleType/IsIntType), #13#10 string escapes (ParseString/
  ChrToStr), Pos/Copy/Length builtins, ecIsExpected error path.
- The CurStepChanged export ('0 @TSetupStep') confirmed at is-6_7_1.

State: needs one more run. Every type, function, constant, and grammar
construct in the [Code] has now been checked against the exact compiler
+ registration tables of the Inno 6.7.1 build, and the preprocessor
handling of the remaining lines (mid-line # in strings, { } Pascal
comments passed through to [Code], {#MyAppExeName} expansion) matches
patterns CI already parsed successfully.

## 2026-12-25 (cont.) — owner installed the green-build installer: real root cause found, AV hypothesis retracted

The build from bc6fafb installed (the [Code] finally compiles and runs —
the owner's screenshots show my WebView2 failure message). But the app
still failed on python312.dll, and my "installation incomplete" check
fired. Owner states 100% no antivirus involvement, and I was wrong to
blame it.

The real root cause (verified in the 6.7.1 compiler source): the [Files]
entry was `Source: "..\dist\CanOpener\*"; DestDir: "{app}"` WITHOUT the
`recursesubdirs` flag. Inno's `*` wildcard alone copies only the TOP
LEVEL of the source directory — Compiler.SetupCompiler.pas BuildFileList
only descends into subdirectories when RecurseSubdirs (the
recursesubdirs flag) is set, and the official docs say the same:
"recursesubdirs: Instructs the compiler or Setup to also search for the
Source filename/wildcard in subdirectories under the Source directory."
So the installer contained CanOpener.exe plus the bootstrapper, and NONE
of the _internal tree — python312.dll, the vendored VC++ runtime,
everything. Hence:
- "Failed to load Python DLL ..._internal\python312.dll, LoadLibrary:
  The specified module could not be found" = the file was never
  installed (error 126 = file absent, not a missing dependency);
- my CheckInstalledFiles warning was CORRECT that a file was missing,
  wrong about why (it was not quarantined — it was never there).
The VC++-runtime diagnosis was at best a secondary concern; the app
never even had its files.

Fixes:
- [Files] now has `Flags: ignoreversion recursesubdirs`. Verified the
  destination mapping in the same source (ProcessFileList:
  DestName := ADestDir + relative name) — _internal\python312.dll lands
  at {app}\_internal\python312.dll, the source base dir is not
  duplicated.
- All AV-blame messaging removed from the installer per the owner:
  CheckInstalledFiles/FileMissingOrSmall deleted, the [Files] and
  [Code] comments neutralized. (The BootstrapperUsable guard stays —
  it verifies the bootstrapper is a real ~2 MB PE vs a bad-download
  error page; not an AV claim.)

Still open (environmental, not installer code): the WebView2 Evergreen
bootstrapper itself fails on the owner's box with 0x80040c01, so the
runtime is still absent there. The installer now explains this, the app
retries at launch, and the --server + browser escape hatch works
without WebView2. If the bootstrapper keeps failing on that box, the
manual download from the documented URL is the path.

## 2026-12-25 (cont.) — 0x80040c01 deep dive (owner: "you are not the only one who runs into this") + both real bugs found and fixed

Owner's directive: give Option A (keep the WebView2 window) one more go,
with a deep dive into the 0x80040c01 bootstrapper failure, reading only
current sources. The owner's hunch was right — 0x80040c01 is a well-known,
widely documented WebView2 installer failure, with reports spanning 2020–
2026 (MS Q&A thread 2379600 says "Same question: 80+").

What the sources say (all verified 2026-12-25):
- Microsoft's CURRENT official error-code table (support.microsoft.com
  "Troubleshooting tips for installing and updating Microsoft Edge",
  the page the WebView2 download page itself links for "installation
  issues and error codes"): 0x80070057 = "invalid parameters during
  installation or update"; 0x8004xxxx (last four digits anything) =
  "installation or update files are missing or corrupt"; 0x80040154 =
  "Edge update service is missing or disabled"; plus access-denied,
  DNS, proxy, wrong-date-time codes. So the official reading of
  0x80040c01: the install payload was missing or unverifiable.
- GitHub MicrosoftEdge/WebView2Feedback#1582 (MSFT member champnic):
  "It looks like the error code 0x80040c01 can be due to INCORRECT
  PARAMETERS when calling the installer." The OP's resolved case was
  signature verification: the bootstrapper verifies its OWN signature,
  and OVERWRITING the signature chain (re-signing) breaks it; adding a
  signature (-as) is fine. (We never sign the bootstrapper, so that
  cause does not apply to us — but it proves the bootstrapper
  self-verifies and reports 0x80040c01 when it can't.)
- GitHub MicrosoftEdge/WebView2Feedback#555 (silent-mode failures, MSFT
  involved): the bootstrapper's parameter parsing is ORDER-SENSITIVE
  and STRICT — "requires the /silent parameter to be first", "any
  parameter occurring after /install can cause this error", MSFT: "the
  order of the parameters needs to match what's described in the docs"
  (docs command: MicrosoftEdgeWebview2Setup.exe /silent /install).
  Same error family: 0x80040c01, 0x80040719, 0x80070057.
- ittrip (2025-12-21, LTSC-focused): GPO angle —
  HKLM\SOFTWARE\Policies\Microsoft\EdgeUpdate (InstallDefault,
  Install{F3017226-...}) can block the runtime install; the MSIX
  dependency path fails on LTSC without App Installer; "avoid
  re-packaging or re-signing the runtime installer".

Our two real bugs (found by checking the CURRENT official docs,
updated 2026-10-02, against our code):
1. Invocation. The installer ran the bootstrapper with
  '--silent --major-version-only --accept-license-terms' and app.py
  with '--major-version-only --accept-license-terms'. Neither is the
  documented form (/silent /install, single dash, that order, only
  those two flags), and --major-version-only / --accept-license-terms
  are NOT documented anywhere in the WebView2 ecosystem (zero search
  hits) — undocumented flags to a strict, order-sensitive parser =
  exactly the "incorrect parameters" cause MSFT named for 0x80040c01.
  It also explains the owner's screenshot: --silent not honored → the
  bootstrapper's own progress UI appeared, then failed.
2. Detection. The current docs state that on 64-bit Windows the
  per-machine runtime registers pv under
  HKLM\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-
  FE2A-4295-8BDF-00C3A9A7E4C5} — the 32-bit view — while per-user
  installs register under HKCU. Microsoft's own deployment sample
  (WebView2Samples, WV2DeploymentWiXCustomActionSample) confirms it:
  RegistrySearch Root="HKLM" Win64="no". We checked only the native
  64-bit HKLM view + HKCU, so a machine-wide runtime (present on most
  Win10/11 boxes — Win11 preinstalls it, Win10 gets it via Edge) was
  invisible → the bootstrapper ran even though the runtime was there,
  and failed. (Commit 46b186a had "fixed" app.py in the opposite
  direction of what the docs say; the docs' current wording wins — and
  now every view is checked, so it works whichever view the runtime
  lands in.)

Bootstrapper binary analysis (downloaded the exact file CI ships, same
fwlink LinkId=2124703 — 1,997,576 bytes, PE32 GUI, intact):
- It is a thin client on the EdgeUpdate infrastructure:
  MicrosoftEdgeUpdate.exe / MicrosoftEdgeUpdateSetup.exe, the
  Global\EdgeUpdate lock, and the needsadmin=prefers query with
  appguid {F3017226-...}; elevated → per-machine install, non-elevated
  → per-user (docs: a per-user install is auto-replaced by per-machine
  if a per-machine Edge Updater is in place).
- Windows Update fallback paths are present in the strings
  (WUInstallTimeout, WUZDPBlocked, WUUpdateCheckTimeout,
  windowsupdate_zdp) — machines that block the update paths (GPO/WSUS/
  AV) can therefore surface 0x8004xxxx-family failures, matching the
  official "missing or corrupt files" reading when the runtime payload
  cannot be fetched.
- Args parsed via CommandLineToArgvW; no flag names in the strings
  (the table is compiled in), so the docs are the authority: /silent
  /install.

Also surveyed (current docs, 2026-10/2026-09): Evergreen Standalone
Installer (offline-capable, "most reliable for no-internet devices")
and Fixed Version runtime (now 250 MB+ — not viable for our package).
No stable public URL for the standalone installer was found (the
developer page is JS-rendered; old fwlinks redirect to Bing; the
Microsoft.Web.WebView2 NuGet nupkg does not ship it), so it is NOT
bundled this round — the detection + invocation fixes + manual URL +
--server escape hatch cover the documented failure surface, and the
standalone can be added later if the owner's box still fails.

Fixes in:
- CanOpener.iss [Code]: HaveWebView2Runtime now checks HKCU, HKCU32,
  HKLM32 AND HKLM64 (all four are registered Integer constants in Inno
  6.7.1 — verified at tag is-6_7_1) × all four GUIDs; the bootstrapper
  runs ONLY when the runtime is really missing; invocation is the
  documented '/silent /install'.
- app.py _ensure_webview2: same all-view detection (winreg views 0 +
  KEY_WOW64REG over HKLM + HKCU × four GUIDs); invocation '/silent
  /install' with a 900 s timeout so a blocked download can't hang
  startup; the failure message now names the internet requirement and
  the --server escape hatch.

## 2026-12-26 — "--server asked once for network perms, but nothing stays running": silent-death paths found and fixed

Owner report after the #15 build: the installer errors are sequestered,
but the app still does not run, and `CanOpener.exe --server` asked for
network perms once (the Windows Firewall prompt for the first LAN
listen) and then nothing stays running.

Key fact that explains the silence: the packaged Windows exe is built
with `console=False` (packaging/canopener.spec, the EXE section) — it is
a GUI-subsystem executable with NO console at all. A `--server` run
without a visible cmd window prints nothing anywhere; the only visible
artifact of its whole life is the firewall prompt, and a crash leaves
just the error log (which nobody knew to look for).

Death paths in the old code (all real, all now fixed):
1. DuckDB cross-process lock. DuckDB allows one writer per file. The
   window app opens canopener.duckdb at startup and holds it; a second
   process (--server, or a second window run) dies inside
   create_app() with a raw IO error. In a console-less exe that is
   invisible: no window, no console, no prompt -> "nothing stays
   running". (The firewall prompt in the owner's report is consistent
   with the first instance's WebView2/network use, while the --server
   attempt died on the lock before its own socket.)
2. Stale LAN IP. _lan_ip() takes the default-route interface's address;
   after a NIC switch / VPN / DHCP renewal that address may no longer
   exist, and app.run(host=ip) raises OSError -> crash -> exit.
3. Port already in use. app.run on a taken port raises -> crash (window
   mode already handled this via _port_open reuse; --server did not).

Fixes (app.py + desktop.py):
- _create_server_app(): wraps create_app; when the DB is locked by
  another CanOpener process it raises an actionable RuntimeError
  ("another instance has the database open - close it; if a server is
  already running, use its URL") instead of the raw IO error. Used by
  both run_window and run_server.
- run_server(): if the port is already listening, it now says "a
  CanOpener server is already running at http://127.0.0.1:<port> -
  reusing it; nothing new was started" and exits CLEANLY (0) instead of
  dying on the bind (mirrors the window-mode reuse semantics).
- _can_bind() pre-checks the LAN address before committing to it; a
  stale IP falls back to loopback with a message instead of crashing.
- _write_server_note(): the running server's URL (+ pid-less timestamp,
  reuse flag) is written to <data>/canopener-server.txt so the address
  is findable even without a console.
- desktop.py: on any startup exception the (already-written)
  %LOCALAPPDATA%\CanOpener\canopener-error.log path is now also shown
  in a Windows MessageBox - a console-less startup failure can no
  longer be invisible.

Verified locally (aarch64, .venv): syntax OK; port-open short-circuit
prints + writes the note and exits cleanly; simulated DB-lock raises
the friendly message; full --server boot (fresh temp DB) serves
/api/health on LAN + loopback and writes the note.

Still open: WHY the window mode dies on the owner's box. The next
failure will be visible (MessageBox + canopener-error.log in the data
dir); the owner's log is needed to name the cause (candidates: the
installed build pre-dates the recursesubdirs fix so python312.dll is
still missing; or a pythonnet/.NET load failure; or a WebView2
create-environment failure).

## 2026-12-26 — "the image seems to be a lie": prebuilt progress bar, and the private-release 404 it hides

Owner, running the b67bfc3 build via --server, on the data screen:
"Start — 25 Prebuilt" was running ("9 / 25 — intl_assistance · starting ·
32%") and the owner asked whether download/fetch is really wired in, and
why the progress looked like a lie.

Answer (verified in code + a live probe):
- The fetch IS real: core/pieces.py fetch_piece() downloads each piece
  over HTTP (urllib, chunked, sha256-verified, 3 retries), decompresses
  it, and ingest_piece() loads it into DuckDB transactionally.
- But it can NEVER succeed while the repo is private: the pieces live on
  the private release 2026-12-23 and the app sends no credentials, so
  every one of the 25 fetches 404s (already established in the
  2026-12-25 "Parked — private repo, yet the Mac app got the data from
  GitHub?" note: tested, unauthenticated = 404).
- The bar "lied" because it counts attempts, not successes: each 404
  fails fast (3 tries + sleeps ≈ 6 s), the source is marked failed, the
  loop advances — the bar races to 100% while installing nothing, and
  the per-source failures were only visible in the final line, never in
  the live progress line.

Fixes (app/server.py + app/static/app.js):
- Pre-flight reachability probe: before starting N downloads, one quick
  HEAD against the first piece URL. 404/401/403 (or any failure) → no
  job starts; the data screen shows "Not started: the prebuilt sets
  cannot be downloaded (HTTP 404): the data release lives in the private
  repo and this app has no access to it. Use the Official route
  (public government sources), or make the data release reachable."
  A local CANOPENER_PIECES_DIR (file://) skips the probe.
- The live progress line now says out loud what failed while running
  ("3 failed: ati, bills, briefing_notes") — the bar can no longer hide
  the truth.
Verified with the Flask test client: real private URL → state=error +
message (no job); reachable local URL → probe passes, job runs, real
download + checksum verification; 404 URL → state=error + message.

OPEN (owner decision, distribution): while the repo stays private,
"Start — 25 Prebuilt" is dead for everyone. Options (from the 2026-12-25
parked note): (a) make the data release(s) reachable — repo public
(already the end-goal at the release gate) or a public data-only repo;
(b) token-gated distribution; (c) ship Official-route-only until then.

## 2026-12-26 (cont.) — owner's public-repo test: the pieces were never on GitHub at all

Owner made the repo public to test the prebuilt download and watched the
network: NO transfer happened while the progress bar advanced. (Owner:
"Stop questioning things I tell you and look." — the public-repo test
was the decisive one; my #17 conclusion "it only fails because the repo
is private" was wrong.)

Root cause, established by looking:
- Remote tags (git ls-remote origin): app-2026-12-25, app-2026-12-26,
  data-2026-12-23 ONLY. There is no 2026-12-23 tag.
- core/pieces.json pointed at tag 2026-12-23 → every piece URL
  https://github.com/…/releases/download/2026-12-23/canopener-…zst is a
  404 no matter what the repo's visibility is (request + 404 = a few
  bytes, no visible transfer — exactly what the owner observed).
- CORRECTION (same day, after the owner provided a PAT for a look at
  the real release): the 25 pieces ARE on the data-2026-12-23 release —
  uploaded by an earlier session (build-box artifacts /tmp/opencode:
  chunklist.txt, chunks/, split_pieces.py). Verified with the API:
  25/25 asset names + exact sizes, and an authenticated download of
  corp (25,028 B) matches its manifest sha256 byte-for-byte. The ONLY
  defect was pieces.json pointing at the nonexistent tag 2026-12-23
  instead of data-2026-12-23. Nothing needed uploading; no PAT even
  needed for the fix (read-only verification).
- The 2026-12-25 "Parked" 404 test was against the private repo, where
  everything 404s regardless — it proved nothing about asset existence.

Fixes:
- core/pieces.json tag → data-2026-12-23 (the real, existing data
  release, which already carries the bundle).
- The pre-flight probe error now names the EXACT URL so it can be
  opened in a browser ("HTTP 404 for <url> … Open that URL in a browser
  to see why"), and the rejection is logged to the console + log file.
- Console + file logging for the whole data install (owner: "these are
  the kinds of things I expect a console for with progress and info.
  Bytes not %"): every step now prints to the server console AND to
  <data>/canopener-data-install.log — source start, piece URL,
  per-second download progress with BYTES and MB/s ("bills:
  downloading … — 12.4 MB / 45.1 MB @ 1.8 MB/s"), cache hits are
  labelled "hashing cached <sid>", checksum/ingest outcomes, per-source
  timings, failures with the full exception, and a finished summary
  ("12 installed, 13 failed, 4,123,456 records"). The data-screen
  progress line now shows bytes ("12.4 MB / 45.1 MB") alongside the
  percent, and lists failures as they happen.
- Verified with the Flask test client + a local server holding a REAL
  piece (bills, 615 KB, valid sha256): probe 200 → real download →
  checksum OK → decompress → 5,481 records installed; second run logs
  "hashing cached bills" (the no-network path, now visible by name);
  missing asset → state=error with the exact URL in the message.

STILL BLOCKING (owner action): nothing to upload — the pieces are all
on data-2026-12-23 (25/25 verified). The only remaining gate is
visibility: the app downloads anonymously, so the data release must be
reachable without repo access — the repo public (the stated end-goal at
the release gate) or the data on a public repo. The owner flipped the
repo public for the earlier test and back again; the re-test after
48b844e needs it public (or a public data repo) to see the pieces
download for real.

## 2026-12-26 — graceful stop from the web interface (owner: "server has no clean way to shut it down")

The packaged app is console-less, so a --server run could only be stopped
with Ctrl-C in a visible console or by killing the process. Now: a Stop
button in the header (confirm dialog) POSTs /api/shutdown, which closes
the DuckDB connection (flushes the WAL) and stops every registered
werkzeug server (LAN + loopback); the process exits when the entry
point's serve loop returns. In the desktop window the UI also closes the
window after the server stops (pywebview intercepts window.close()); in a
plain browser it shows a "server stopped, close this tab" farewell.
Mid-download stops are safe: the partial .zst.tmp is dropped and
re-downloaded next time (fetch_piece's size check).

Implementation: entry point serves via werkzeug make_server() (returns
the server object BEFORE the serve loop, unlike app.run); all three serve
sites register via register_shutdown_hooks(). Two bugs found while
verifying:
1. register_shutdown_hooks did `_SHUTDOWN_HOOKS[:] = servers` — a COPY of
   the (empty) list at registration time, so servers appended later were
   invisible to the endpoint and Stop did nothing. Fixed: alias the list
   (global rebind), not copy it.
2. Startup race in the LAN branch: the loopback server was registered
   before the main (LAN) server existed, so an early Stop could stop the
   loopback and leave the main server running forever. Fixed: the main
   server's socket is created and registered BEFORE anything serves.
Verified headless (5/5 runs + a final deep run): Stop → clean process
exit in <1 s, port released, DB closed and re-openable (12 tables),
shutdown logged. (The earlier "exited cleanly" results from wrapper
scripts were FALSE POSITIVES — the wrapper had crashed at import; lesson:
verify the server actually started before trusting an exit.)

## 2026-12-26 (cont.) — the error log earned its keep: window mode died on winreg.KEY_WOW64REG

Owner's box, build 0e47876: `--server` runs fine, the window dies, and the
new canopener-error.log named the cause in one line:

    AttributeError: module 'winreg' has no attribute 'KEY_WOW64REG'.
    Did you mean: 'KEY_WOW64_32KEY'?

My #15 all-view runtime detection (b67bfc3) used a constant name that does
not exist in Python's winreg module. run_window calls _ensure_webview2()
first thing, so every launch of that build crashed at the registry probe —
before the runtime check, before the bootstrapper, before anything.
--server never calls _ensure_webview2, which is exactly why the server
worked and the window didn't. (Before #15 the older single-view detection
at least ran; the "fix" was a typo-grade regression the owner hit first.)
Fixed: winreg.KEY_WOW64_32KEY — the documented name (setuptools itself
uses it). The MessageBox + error log from #16 did the job they were built
for: instead of guessing at 0x80040C01 again, the cause was one paste.

## 2026-12-26 (cont.) — Sources screen smarts: no re-downloads, installed-method highlight, refresh-safe

Owner: "the sources screen needs some smarts about not re-download files —
maybe also a highlight on the currently installed method ... if there is
nothing installed there is no highlight. What happens when someone
refreshes while there is downloads in progress. I keep saying gold. I want
you to do what is right with colour."

- Install provenance per source: new sources.install_method column
  (schema + ALTER migration for existing DBs). Prebuilt ingest writes
  'prebuilt'; official ingest writes 'official'; live needs no column —
  live data is what it is: on_demand records.
- /api/data now reports per source: install_method, local_records
  (existing), live_records (on_demand count).
- Start does not re-download: the install endpoint pre-checks each
  selected source — records present + installed via the selected method =
  skipped (logged to console + canopener-data-install.log, shown in the
  progress line and the finished summary). A source the user picks again
  is fetched once, not every click. When nothing is new the button says
  "Reinstall — N installed" and that click sends force=true (explicit
  choice, no silent magic).
- Highlight: the method chip that actually has local data gets a check +
  the theme's success green (--ok / new --ok-soft per theme). Deliberately
  NOT gold: green is the existing "good/installed" colour in all three
  themes and the selected-method blue stays distinct from installed-green.
  Nothing installed = no highlight.
- Refresh mid-download: showData() now re-checks /api/data/status after
  rendering — a running job re-attaches to the live progress bar (the job
  lives in the server, never in the page), a pre-flight refusal shows its
  message. The Start button is disabled while a job runs and dmStart
  refuses a second start; boot logs a line when a background install is
  in progress so it is never invisible.
Verified (Flask test client, .venv python): /api/data fields; all-installed
start → jobs:0 + skipped list, no thread; mixed start → pre-skipped source
carried into the job, fresh source attempted; force=true → re-queued with
no skips; official-route skip for an official-installed source. JS
re-checked line by line (no node in this env); backticks balanced; Python
compiles clean.
