<p align="center"><img src="packaging/assets/logo.png" width="220" alt="CanOpener — a Canadian-flag can, tab pulled"></p>

# CanOpener

A complete, local-first search engine over retrievable **Canadian federal
government public records**. Everything runs on your machine, in a single
database file, in a desktop app (with a browser fallback). Nothing leaves
the box.

## Getting started

You download **one file** and run it. The first time, it fetches the rest of
CanOpener from GitHub, sets everything up, and opens the app. No terminal
needed for day-to-day use.

### Step 1 — download the launcher (one file)

| You're on | This one file |
|---|---|
| **macOS** | `launch/CanOpener.command` |
| **Windows** | `launch/CanOpener.bat` |
| **Linux** | `launch/CanOpener.sh` |

Get it from the [repo](https://github.com/shreddybear/CanOpener) — open the
file in your browser and download it (advanced: `git clone` the whole repo and
use the launcher inside it). Put the file anywhere; the Desktop works.

### Step 2 — run it

| You're on | Do this |
|---|---|
| **macOS** | Double-click (first time: right-click → **Open**) |
| **Windows** | Double-click |
| **Linux** | `chmod +x launch/CanOpener.sh` once, then double-click (or `./launch/CanOpener.sh`) |

The first run needs **Python 3.10+** and an internet connection. If Python is
missing, the launcher tells you exactly how to get it (macOS/Windows: the
[python.org](https://www.python.org/downloads/) installer; Linux:
`python3 --version`). It then fetches CanOpener and installs its
dependencies — a minute or two — and the window opens. Every run after that
just opens the app.

### Step 3 — choose your data (the Data screen)

The first time the app opens, the **Data** screen lets you choose how you
get *each* source — every source sits in one of three states:

- **Local · Prebuilt** — download the set we prepared and publish with the
  app (one piece per source, from the [GitHub release](https://github.com/shreddybear/CanOpener/releases)).
  Fastest way to the data; every record carries its provenance and the
  release page publishes the checksum and record counts.
- **Local · Official** — fetched straight from the official government
  files, by the app. Always the freshest bytes; the big ones (Hansard,
  committee evidence, CRTC) take hours to days and run in the background.
- **Live** — nothing to download; each search queries the official portal
  on demand and caches the results locally.

Pick one state per source, or use the group **presets** (Money & deals,
Parliament, Ministers, …) to set a whole group at once, or *Set all to*
Prebuilt / Official / Live. *Start* installs your local choices in the
background (progress bar); *Later* starts live-only. You can return to this
screen any time from the Sources tab → *Data setup*, and updates to your
local sources happen on demand (Sources tab → *Update*) — never silently.

### Step 4 — search

Type a keyword (finds records that *mention* it) or an entity name
(person/org — finds records that *involve* them), pick sources if you like,
and hit Search. Click any name in the results to open its dossier.

### From another device on your network

```bash
python app.py --server
```

Starts a **LAN-only** server: it binds to this machine's own network
address (printed for you, e.g. `http://<your-LAN-address>:8321`) and is reachable
from devices on your local network only — never on other interfaces, never
on the internet. (A loopback listener runs alongside it so the desktop
window and local browsers keep working.) `python app.py --host 0.0.0.0`
still exists if you explicitly want every interface.

## Installers (one download, double-click)

The [releases](https://github.com/shreddybear/CanOpener/releases) page also
publishes ready-to-run builds — no Python, no git, no launcher:

| You're on | Install this |
|---|---|
| **Windows** 10/11 (64-bit) | `CanOpener-windows-x64-setup.exe` — double-click, no admin rights needed |
| **macOS** (Apple Silicon) | `CanOpener-macos-arm64.dmg` — drag to Applications |
| **macOS** (Intel) | `CanOpener-macos-x86_64.dmg` — drag to Applications |
| **Linux** x86_64 | `CanOpener-x86_64.AppImage` — `chmod +x` once, then run |
| any OS | `CanOpener-<date>.zip` — the source, for the `launch/install.sh` / `launch/install.bat` route |

The installers carry the app, not the data: first launch opens the same Data
screen as above (per-source prebuilt / official / live-only).
The database and all downloads live in a per-user folder that an uninstall
never touches:

- Windows: `%LOCALAPPDATA%\CanOpener`
- macOS: `~/Library/Application Support/CanOpener`
- Linux: `~/.local/share/CanOpener`

Notes: the Windows app is fully self-contained — it carries its own Python
*and* the Visual C++ runtime it needs, so nothing extra has to be
installed; the installer also sets up the WebView2 runtime if it is
missing (and says so, with a manual download link, if that fails). If the
Windows app ever fails to launch with "Failed to load Python DLL", your
antivirus most likely quarantined part of the app: check its protection
history (e.g. Windows Security → Protection history), restore the files
or add an exclusion for the CanOpener folder, then reinstall. The macOS
builds are unsigned — first launch is right-click → **Open**. The Linux
AppImage is self-contained (it bundles its own Qt runtime; the
`gpl-notice.md` inside the AppImage covers the bundled GPL components).

## Desktop window (default) and `--server`

The launchers (`launch/CanOpener.command` / `launch/CanOpener.bat` / `launch/CanOpener.sh`) just
find Python, run `launch/install.sh`/`launch/install.bat` once, then start the window —
which is the same as:

- **`python app.py`** (or `--window`) — opens the CanOpener window. Backend:
  pywebview — Qt WebEngine on Linux (a copy of `libminizip` is vendored
  under `packaging/runtime/libminizip/` for Linux systems missing it), the system
  webview on macOS and Windows. If a server is already
  running on `127.0.0.1:8321`, the window just attaches to it.
- **`python app.py --server`** — headless server bound to the LAN (see
  above), no window.
- **`python app.py --port 9000`** — any other port works too.

## Prefer the terminal?

```bash
./launch/install.sh         # macOS / Linux        (launch/install.bat on Windows)
. .venv/bin/activate        # .venv\Scripts\activate on Windows
python app.py
```

`launch/install.sh --full` also downloads every auto-downloadable source;
`--no-window` skips the window libraries; `--desktop` registers the Linux
app-menu entry.

## First run, minute by minute

1. Double-click the launcher → install runs in ~2 minutes (window
   libraries dominate) → the window opens → the first-run screen asks how
   you want to get the data.
2. Pick, per source: prebuilt (download the prepared set), official
   (background download + ingest from the government files), or
   live-only (each search queries the portal and caches locally).
3. Search — instant for local data; live-portal wait for the rest.
4. Optional: save a search with a schedule (Saved tab) and it runs in the
   background, captured as groups.

## What you can search

Local (bulk-downloaded) sources:

| Source | What it is | Coverage |
|---|---|---|
| `lobbying_mcr` | Federal lobbying registry — who lobbied whom, on what (Monthly Communication Reports) | 2008 → 2026 |
| `lobbying_reg` | Lobbying Registrations — historical registry (lobbyists, clients, subject matters, gov-institutions) | 1996 → 2026 |
| `grants` | Proactive Disclosure — Grants & Contributions (who got money from which department, under which program) | 1989 → 2028 |
| `contracts` | CanadaBuys contract history (suppliers, departments, amounts) | 2023-06 → 2026 |
| `elections` | Elections Canada contributions to political entities (donor names, cities, postal codes, amounts, recipients) | 2000 → 2029 (scheduled) |
| `elections_results` | Elections Canada official general election returns — every candidate, votes, districts (42nd–44th parliaments) | 2015 → 2021 |
| `travel` | Proactive Disclosure — ministerial & associate travel (who flew where, on what, cost) | 1999 → 2026 |
| `estimates` | Treasury Board main estimates — per-department budgets & transfer payments, all years on the live host | 2021-22 → 2026-27 |
| `spend` | Spend Canada — advertising by institution (all years) + all government expenditures by department & commodity | 2010 → 2016 |
| `hansard` | House of Commons Hansard — the official record, one record per speaking turn (speaker, subject, full text) | current session (2025 →) |

Live (Class B) sources — searchable through the official government portals
even with no local data, cached locally:

| Source | Portal | Notes |
|---|---|---|
| `grants` (live) | search.open.canada.ca/grants | supplements local grants |
| `travel` (live) | search.open.canada.ca/travelq | supplements local travel |
| `contracts` (live) | search.open.canada.ca/contracts | supplements local contracts |
| `ati` | search.open.canada.ca/ati | completed Access-to-Information requests — live only |

**How live search works:** every search runs locally first. For any selected
source that has **no local data**, the app automatically fetches it live from
the official portal (toggle: *auto-live* checkbox, on by default) — the only
difference to you is the wait while the query finishes. You can also force a
live fetch on any live source with *Search live portal*. Results are cached as
records flagged `LIVE` and follow **one-shot retention**: the built-in global
policy removes them 30 days after capture unless you flag the record **Keep**
(see Retention tab). The Console shows each step as it happens.

**Hansard:** the official per-sitting XML (Library of Parliament open data on
ourcommons.ca) is WAF-protected against bulk pulls, so `canopy.py setup
hansard` enumerates the archived sittings and downloads them from the Wayback
Machine — same official bytes. Extend coverage by re-running setup (it
resumes over files already downloaded).

Search is cross-source by default: one keyword, one entity name, or one
amount threshold runs across everything you've downloaded.

**Data attribution and licensing.** Contains information licensed under the
Open Government Licence – Canada (OGL-CA), drawn from the federal open-data
sources listed above (Treasury Board proactive disclosure, Estimates, Elections
Canada, Statistics Canada, Corporations Canada and the departmental files). The
Elections Canada contributions data (donor names, cities, postal codes) is
published by Elections Canada and must not be used to solicit or encourage
political contributions or donations.

## The app

- **Search** — two fields with different jobs (press `?` for the full guide):
  *keyword* finds records that **mention** a word anywhere; *entity* finds
  records that **involve** a person/org (fuzzy: typos, spelling variants and
  merges resolve). Combine with a **source flyout** (multi-select, save named
  source sets), dates, amounts, or a group. Rows carry `LIVE` and `HIGH VALUE`
  flags; every entity name in a result is clickable.
- **Cross-reference & anomalies (X-Ref)** — analysis over the indexed
  elections + lobbying records: lobbyist↔donor cross-references, duplicate /
  coordinated donors, one-donor-many-addresses, and a contribution-limit check.
  **Computational flag only: possible match to published contribution limits.
  Not a determination of any breach. Verify with Elections Canada.** Each flag
  shows the source records, amounts, dates and the limit figure used, and can
  be hidden (stored on this device only).
- **Record report — "produce the report"** — open any record and hit
  **Produce the report**: the record becomes a rendered Government record
  report (header with reference, stat boxes, structured sections per source
  — lobbying, travel, grants, contracts and a generic layout for the rest).
  Tools: **highlight** (rectangle / circle / any color / undo / clear),
  **layout modes** — Balanced, Who, Money, and **Evidence**, which surfaces
   the full local provenance chain (dataset, fetch method, capture time,
   snapshot, source URL, mirror) — and **zoom**. Out: **Copy image** to the
   clipboard, **Copy as text** (clean structured text), **Print / Save as
   PDF**, or **Export PNG** (in the desktop window the PNG is saved through
   the operating system’s save dialog, with an “Open folder” link afterwards;
   in a browser it downloads). Canvas-rendered, no libraries, fully offline.
- **Entity dossier** — click any entity anywhere (results, record report,
  candidates) for its dossier: all records across sources, totals, date range,
  name variants, merge history, and "appears with" (who else shows up in the
  same records). One click turns a name into a working group preset.
 - **Sources** — per-source coverage, class (A local / B live / A+B), license
   and provenance notes. For sources that stay official-file-backed, an
   **Update** button fetches the newest official export and appends only
   new records (lobbying data this way is days, not years, behind live).
- **Retention** — everything is kept by default. Policies (keep-all, "older
  than N years by record date", "older than N days by capture", "one-shot
  fetches only") scope globally or to a source / group / entity. Every
  deletion is two-stage: dry-run preview → mark → purge after a grace period.
  Anything flagged **Keep** is never removed by any policy.
- **Groups** — name a set of records captured from any search. The
  *Discovered for you* panel flags group-worthy patterns automatically:
  entities that appear across multiple sources, high-value recent records,
  top suppliers over 12 months, and pending live-fetch cleanup — each with a
  one-click *Create group*.
 - **Entities** — find the same person/org under different spellings across
   sources, merge them, search by one name to hit everything. Every merge is
   recorded and can be **ungrouped** at any time.
 - **Saved** — save any search by name (including source-only "sets"); re-run
   it later with one click. Optionally give it a **schedule** (hourly / daily /
   weekly): the app runs it in the background (checked every 15 min) and each
   run is captured as a group named “&lt;name&gt; — scheduled &lt;date&gt;”,
   visible in the Groups tab.
 - **Console** — a closable progress log (button in the header, floating `▣`
   when closed). Shows every search, live fetch, group, retention and merge
   action as it happens, with timings. Reopen it any time from the header.

## Getting the data

Two ways, same result — records in your local database:

**In the app (the Data screen).** The default path. Every source is one of
three states — **Local · Prebuilt**, **Local · Official**, or **Live**.
Prebuilt sources download a small, checksum-verified piece (one per source,
from the [GitHub release](https://github.com/shreddybear/CanOpener/releases))
and ingest it with a progress bar — the app does the downloading and
decompressing itself. Official sources fetch straight from the government
hosts. Live sources download nothing. The group **presets** set whole groups
at once, and *Set all to* covers everything.

**Terminal.** Download exactly the sources you want from the official hosts:

```bash
python canopy.py setup --list     # every source, size, and how it's fetched
python canopy.py setup            # interactive pick
```

The prebuilt set is published on the [GitHub Releases
page](https://github.com/shreddybear/CanOpener/releases) as one small,
checksummed piece per source — 25 pieces, ~2.4 GB total compressed, ~6.9 GB
expanded (25 sources, ~13.1 million records, ~34.9 million entity mentions).
The app verifies each piece's sha256 before ingesting it, and the piece list
with every hash ships in `core/pieces.json`. The set is the **dataset
only** — no watchlists, saved searches, groups or policies. Your user state
lives in your local database file, never in the release, so installing or
updating never touches it.

**Build your own (terminal).** Download exactly the sources you want:

```bash
python canopy.py setup --list     # every source, size, and how it's fetched
python canopy.py setup            # interactive pick
```

`python canopy.py setup estimates grants` names sources explicitly;
downloads are cached in `data/cache/<source>/` and resume if interrupted;
estimates fetches every available fiscal year (live host first, archived
fallback for years the live host has dropped).

**Update.** The **Update** button (Sources tab) keeps the updatable
sources — the two lobbying registries today — fresh from the official
files: download the newest export, append only new records, no
wipe-and-redo.

**Where to get files:** the code is this repo — it contains no data. The
database lives only in the [releases](https://github.com/shreddybear/CanOpener/releases);
each release is dated (the current one: `data-2026-12-23`).

## CLI

```bash
. .venv/bin/activate
python canopy.py sources                     # what's in the database
python canopy.py setup --list                # coverage choice at install
python canopy.py search "Telesat"            # keyword search
python canopy.py search --entity "Barton"    # entity search
python canopy.py search --source grants --min-amount 1000000
python canopy.py policy list|preview|mark    # retention (also: add, delete, unmark)
python canopy.py purge --grace-seconds 0     # purge marks past grace
python canopy.py update [sources]            # refresh lobbying sources from the latest official files
python canopy.py bundle                      # export the prebuilt dataset bundle (release asset)
python canopy.py ingest <source> --dir <staging-dir> \
    [--fetch-method bulk_live|bulk_archived|on_demand|user_supplied] \
    [--mirror-url URL] [--snapshot-at 2026-12-18T17:17:46]
```

Note: the web app and the CLI can't open the database at the same time
(DuckDB single-writer). Stop the app (`kill $(ss -ltnp | grep 8321 | grep -oP
'pid=\K[0-9]+')`) before CLI ingests.

## How it's built

```
launch/CanOpener.command  double-click launcher (macOS)
launch/CanOpener.bat      double-click launcher (Windows)
launch/CanOpener.sh       double-click / menu launcher (Linux)
launch/install.sh         one-command install, macOS / Linux (--full, --no-window, --desktop)
launch/install.bat        one-command install, Windows
canopy.py            CLI entry (search / retention / ingest / setup)
app.py               web app entry (python app.py)
desktop.py           entry point for the packaged builds (.exe/.app/AppImage) —
                     resolves the per-user data directory, then runs app.py
packaging/           installer build files: PyInstaller spec (canopener.spec),
                     Windows installer script (CanOpener.iss, Inno Setup),
                     AppImage desktop entry (CanOpener.desktop), GPL notice
                     for the bundled Qt (gpl-notice.md)
.github/workflows/release.yml  on demand, builds the .exe / .dmg / .AppImage
                     + source ZIP on native runners and publishes the release
app/server.py        Flask API (search, live, retention, groups, entities,
                     dossiers, suggestions, saved, export)
app/static/          the UI — vanilla HTML/JS/CSS, no build step, fully offline
core/schema.sql      the database schema (records, entity_mentions, merges,
                     policies, purge_marks, groups, saved_searches, sources)
core/db.py           database open/init
core/search.py       search DSL builder + totals + CSV
core/retention.py    retention engine (policies, dry-run, mark, purge, keep flags)
core/live.py         live-search engine (official portal fetch + parse + cache)
core/setup.py        coverage choice: manifest of official bulk URLs + ingest
core/bundle.py       prebuilt-bundle install: download, checksum, unpack, swap
core/cli.py          CLI commands
connectors/          one module per source; auto-discovered by registry.py
```

**Engine:** DuckDB 2.0.1 (single file, in-process). **Language:** Python 3.12 +
pandas for bulk loads. Ingests run in SQL (register CSVs, join, expand
entities) — the 1.38M-row grants file ingests in about a minute.

**Provenance:** every record carries `source_id`, `source_ref`, `source_url`,
optional `mirror_url` + `snapshot_at`, `capture_date`, and `fetch_method`
(`bulk_live` = fetched live from the official host, `bulk_archived` = fetched
from an archived copy of the same public file, `on_demand` = live portal
fetch, `user_supplied` = file you provided). The lobbying registry's live
host is bot-walled from this machine, so that source came in via a Wayback
capture; all others were live-fetched. The UI shows this on every record.

## How this was made (yes, really)

CanOpener was built by an **AI coding agent (OpenCode) running on a local
machine** — the model runs on-device, nothing was uploaded to any
service. Contributions follow the same rule: reviewed before merging,
licensed the moment they're proposed, no signatures (see
`.github/CONTRIBUTING.md`).

Everything is auditable:

- **The code** — this repo, dead ends included (a WAF-walled Hansard
  host, a missing system library, a bot-walled lobbying portal).
- **Every record** — carries its provenance in the database and in the UI:
  official source URL, fetch method (`bulk_live` / `bulk_archived` /
  `on_demand` / `user_supplied`), capture date, and mirror/snapshot details
  when a file was fetched from an archive copy of the same public bytes.
- **The data** — fetched only from official Canadian federal open-data
  endpoints (canada.ca, elections.ca, Library of Parliament, open.canada.ca).
  It lives in a single local database file and never leaves your machine.

## License

**MIT — do whatever you want with it.** Commercial, personal, closed-source
derivative: all fine. The single condition is keeping the license text with
the code.

The grant is **perpetual, irrevocable, worldwide and royalty-free**: once a
version is released under MIT it stays that way — nobody, including the
author, can take it back or add conditions later. And there is **zero
responsibility on the author side**: the full warranty disclaimer and
liability waiver live in `LICENSE`. The software is provided as-is; you
build with it at your own risk, and the author is not liable for what you
build or what you find.

## What "not local" means, and how it stays closed

Nothing is missing. One nuance, stated plainly: the **Lobbying Canada
interactive portal** (its search page) sits behind a bot-protection
challenge that some machines cannot pass — verified with full browser
headers and even a real browser engine. It doesn't matter, because the
portal only searches official files, and CanOpener keeps *those* current:
the **Update** button on the Sources tab (or `canopy.py update`) fetches
the newest official export and appends only new records — so the lobbying
data is days (not years) behind live, and the gap closes automatically
whenever a fresh copy lands in the archive. Every other source is fully
local.

## What each search does, step by step

1. **Local** — every source with local data is searched instantly (fuzzy
   entity matching, keyword match, amount and date filters, groups).
2. **Auto-live** — any selected source with *no* local data is queried live
   from the official portal and merged into the same result set (wait is the
   only difference; the Console shows each step).
3. **Cache** — live results are stored as `LIVE` records under the same
   source, deduplicated, and governed by one-shot retention (30 days unless
   kept).

## Beta: how to help

CanOpener is in open beta. The fastest way to help is to use it and tell us
what you find. When you open a [new issue](https://github.com/shreddybear/CanOpener/issues),
pick the template that fits:

- **Found a bug?** — the **Bug report** template.
- **A record looks wrong, off or missing?** — the **Wrong data** template,
  with the record's link, so it can be checked against the official source.
  (CanOpener never changes a figure; amended contracts show the latest
  official value, with their history; it shows exactly what the official
  source publishes.)
- **Want a data source we don't have?** — the **New source idea** template.
- **Want to add a source yourself?** — read
  [`docs/adding-a-source.md`](docs/adding-a-source.md) and open a pull
  request. No signature, no account, no paperwork — see
  `.github/CONTRIBUTING.md`.

The templates live in `.github/ISSUE_TEMPLATE/`.

No GitHub account? Message @ShreddyBear on X.

## Docs

- `LICENSE` — MIT (perpetual, irrevocable; zero author liability)
- `.github/CONTRIBUTING.md` — how to run it, what a good PR looks like, no-CLA rule
- `docs/runbooks/dev-env.md` — environment + usage
- `docs/adding-a-source.md` — how to add a new data source (pull requests welcome)
- `.github/ISSUE_TEMPLATE/` — the bug, wrong-data and new-source issue templates
