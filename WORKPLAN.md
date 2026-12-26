# CanOpener work plan

One chunk at a time. Protocol (owner-set):

1. Finish a chunk -> say **DONE: <chunk>** and list what changed.
2. Ask: any changes?
3. If all good: commit (owner approves), then state the next step.
4. No chunk starts until the previous one is approved.

Status legend: BLOCKED (needs owner decision) / READY / IN PROGRESS / DONE.

Standing rule (owner, 2026-12-23): nothing published says anything about
the source of inspiration, the owner, or the decision process. We are our
own thing. Covers: repo files, README, release notes, app UI strings.

Note (2026-12-25): lettering reworked — F = entity evidence (new),
G = licensing (former F), H = closeout (former G); letters match real
order. Docs-only change, made while A2 (installers) is still in progress:
nothing relevant to A2 or the installer path was touched (note in the A2
section).

## 0 — Publish the data bundle to the GitHub Release  [DONE 2026-12-23 — release page verified: both assets present, sizes match]

The fresh bundle is built and verified on disk:
`data/bundle/canopener-data-2026-12-23.duckdb.zst` (2,349,880,849 bytes,
zstd -9; integrity-tested: decompresses to exactly 6,920,351,744 bytes;
content-verified: 25 sources, 13,082,836 records, 34,902,851 mentions —
includes the grants extra-fields re-ingest).

Remaining steps:
1. `gh` auth — `gh` v2.108.0 is installed at `~/opencode/bin/gh`; device
   code flow (owner enters the code at github.com/login/device). One
   attempt expired before approval; just re-run the flow.
2. `gh release create data-2026-12-23 --target main` with the .zst as the
   asset (2.35 GB > 2 GB web-upload limit, so it must go via the API —
   gh does the chunked upload automatically).
3. Release notes: what's inside, provenance, how to install
   (`zstd -d ... -o data/canopener.duckdb`), that the repo holds no data.
4. Keep the 6.9 GB uncompressed `canopener-data-2026-12-23.duckdb` on
   disk — owner decision: do NOT delete it.

## A — Install & onboarding flow  [DONE 2026-12-24 — owner-approved, final; see A2 for the installers]

Scope: split code-getting from data-getting. Primary choice point is an
in-app first-run screen with three explained options:

- A: full bundle download (everything, one click)
- B: pick official sources (granular) — owner decision 5: BOTH, starter
  packs (pre-made source bundles) AND the full picker; the picker
  marks a chosen starter's sources as done (pre-checked)
- C: live-only start (no bulk; portals on demand)

Plus: app-side bundle download with progress (pip `zstandard`, owner
decision 2 — app unzips itself), README rewrite covering bundle /
Update / live and where to get files.
Owner decision 1: in-app first-run screen is the primary choice point.
Owner decision 3: bundle = dataset only, user state stays out.
Installers for non-git users (owner decision 4: ZIP + .exe/.dmg/
.AppImage) live in chunk A2, separate.
Starter packs (2026-12-23, owner: some want a bare minimum): Quick
start, **Bare minimum** (connections core: lobbying_reg + lobbying_mcr +
elections + elections_results, ~250 MB — the smallest set that gives real
cross-source connections), Money & deals, Parliament, plus an
**All official sources** tick. Long-job disclaimer (owner): picking
hansard / committee_evidence / crtc warns "hours to days"; picking
everything offers the full dataset as the faster path. The 6.9 GB bundle
is "everything, one click", not the minimum.

Progress (2026-12-24): repo made public; one-file Windows launcher +
install path fixed and pushed — `199635f` (install.bat if-block parse
bug: unescaped paren in an echo aborted every run, ". was unexpected
at this time."; CanOpener.bat nested-if flattened to goto flow with a
venv+import check before launch) and `3ee8007` (numbered install steps,
fail-fast with a visible error, dropped 3.12-only f-string backslashes
so the app imports on Python 3.10/3.11). Owner's clean Windows
re-test PASSED 2026-12-24: steps 1/5-5/5 ran clean, app window opens,
live portal searches return results. Follow-up fixes pushed during the
re-test: `d602430` (setup step 5 SyntaxError on Python 3.11 — nested
same-quote f-strings in core/cli.py + tools/verify_live.py), `a1ceca1`
(Windows silent crash — _preload_minizip loaded the vendored Linux
.so; now Linux-only, plus startup traceback to canopener-error.log),
`9ab0ef2` (Windows window icon — pywebview's WinForms backend needs a
real .ico; ships logo.ico, PNG stays for GTK/Qt backends).
Remaining: in-app first-run screen (the three options), app-side
bundle download with progress, README bundle/Update/live section.

## A2 — Three-platform installers + release ZIP  [IN PROGRESS — published release `app-2026-12-25` is STALE (built from 8b4286b → broken Windows installer); Windows fixes #11-#19 all landed on main (recursesubdirs bundling + the 0x80040c01 deep-dive fixes + the no-console silent-death fixes for --server/window + the prebuilt reachability probe / honest progress + the pieces.json tag fix + the winreg.KEY_WOW64REG→KEY_WOW64_32KEY window-launch crash fix + Sources-screen smarts: no re-download / installed-method highlight / refresh-safe progress; the pieces are confirmed ON the data-2026-12-23 release — nothing to upload); one more fresh run, then the owner re-installs + re-tests with the data release reachable, 2026-12-26]

Owner decision 4 (2026-12-23): non-git users get BOTH the GitHub release
ZIP and double-click installers — Windows .exe, Mac .dmg, Linux
.AppImage. Own chunk, own review, after A.

Built (2026-12-24):
- `desktop.py` — packaged-build entry: per-user data dir (Windows
  %LOCALAPPDATA%\CanOpener, macOS ~/Library/Application Support/CanOpener,
  Linux ~/.local/share/CanOpener + $XDG_DATA_HOME), injects `--db`, startup
  traceback → <data>/canopener-error.log. app.py / canopy.py untouched.
- `packaging/canopener.spec` — PyInstaller onedir; ships app/static,
  app.py (shadowed by the app/ package → loaded from a data file under an
  alias), connectors/ .py copies (registry.py globs the dir — modules live
  in the archive, the copies are inert), core/schema.sql, core/pieces.json;
  hidden imports for the dynamic bits (connectors, webview backends,
  pythonnet on Windows, PyQt6/qtpy on Linux).
- `connectors/registry.py` — discovery scans *.py AND *.pyc (frozen-safe).
- `packaging/CanOpener.iss` — Inno Setup: per-user (no UAC), Start-menu +
  optional desktop icon, WebView2 bootstrapper run at install.
- `packaging/CanOpener.desktop` + `packaging/gpl-notice.md` — AppImage
  entry + the GPL notices for the bundled Qt.
- `.github/workflows/release.yml` — workflow_dispatch (owner-triggered):
  windows (PyInstaller + Inno + WebView2), macos-arm64 (macos-latest) +
  macos-x86_64 (macos-15-intel), linux (PyInstaller + the source ZIP via
  git archive — no data/.git/internal docs — + linuxdeploy AppImage),
  release job (checkout + download all five artifacts + gh release create
  <tag>, default app-<today>, with all five assets + notes).

Owner decision (2026-12-24, asked at A2 start): Linux AppImage bundles Qt
(+ GPL notices shipped inside the AppImage) — self-contained, the tested
Linux path. Recorded for chunk G's acceptance.

Owner policy (2026-12-25): the repo stays PRIVATE until it is ready for the
actual public release — installers/releases are private GitHub releases
(owner-only) until then. Consequences: unauthenticated API checks on this
repo always 404 (tags/releases cannot be verified from outside), and
free-plan artifact storage caps at 500 MB (delete old run artifacts).

Verified locally (aarch64 frozen build, headless): server boots, /api/health
25 sources (frozen registry discovery works), onboarding names all resolved,
statics serve, fresh DB lands in the temp data dir, error-log fallback
writes to the data dir; dev-mode desktop.py entry passes the same checks.
CI matrix verified in the 8-run battle below (all five jobs green on the
final code: windows .exe, both DMGs, AppImage + ZIP).
Owner smoke test (2026-12-25, first installers on the owner's boxes):
macOS arm64 PASSES — install clean, app launched, data download running.
Windows .exe FAILED at the final step: Inno ran the WebView2
bootstrapper out of {tmp} → "CreateProcess failed: code 1392"
(ERROR_FILE_CORRUPT — AV quarantining a freshly extracted temp exe).
Fixes landed (all on main now): the bootstrapper ships in the app
folder (kept after install, re-runnable by the app), the [Run] step
skips when the file is missing or under 500 KB, the workflow fails the
build when the download lands short, the dead fwlink was replaced
(fb18497), and the app installs the bundled bootstrapper on first
launch if the runtime is still missing (else points at the Microsoft
page). Copilot then re-wrote the .iss size check (FileSize →
GetSizeOfFile → FindFirst/SizeHigh-Low) because Inno 6.7.1 rejected the
first form — see battle log #10.

CRITICAL — the published release is STALE (verified 2026-12-25): the
release tag `app-2026-12-25` points at commit 8b4286b, which predates
ALL of the Windows fixes. Its release job has no delete/re-create and
the dead bootstrapper URL, so the published Windows .exe embeds the
94 KB "bootstrapper" (the Bing redirect page) in {tmp} — the exact
1392/corrupt-install bug from the first screenshot. The Mac + Linux
artifacts in that release are functionally fine (their code paths are
unchanged since 8b4286b), but the Windows installer is broken. => A
fresh release run from current main (7b0fd72) is REQUIRED before
Windows can be certified. (Do not certify Windows from the current
published release.)

CI battle log (9 owner-fired runs, 2026-12-25; fixes from the owner's log
screenshots, one push per root cause):
- #1–#2: `macos-14` label retired → `macos-15-intel`; `EXE(version=)` is
  a Windows version-resource FILE path (dropped; version via BUNDLE
  into Info.plist); macOS needs the `BUNDLE()` wrapper for the .app;
  linuxdeploy URLs moved org (probonopd 404s saved as "binaries":
  'Not: command not found').
- #3: Inno `{MyAppName}` without the `#` parses as a built-in parameter
  ("Unknown constant") → `{#MyAppName}`; AppDir needs an executable
  AppRun (job writes one; .desktop Exec=AppRun); the standalone zip job
  drew near-full multi-cloud nodes 3× ("No space left" in the runner's
  own _diag log; the step writes ~30 MB) → ZIP build moved into the
  linux job.
- #4: Inno Source/OutputDir are relative to the .iss (packaging/) →
  `..\dist\...` sources + upload path `packaging/out/`.
- #5–#6: linuxdeploy is C++ 1-alpha now — read from source: the desktop
  file is only discovered in usr/share/applications/ and the icon in
  the hicolor tree (a root .desktop is invisible); `--output` selects
  the output *plugin* (appimage), it is not a directory (runs 4/5
  wrote the AppImage to the CWD silently; run 6, flag dropped,
  produced nothing) → canonical locations + `--output appimage` +
  move-to-appimage/ step.
- #7: `gh release create` — assets are positional args, not `-f` flags.
- #8: `gh release create` needs a git checkout to mint + push the tag
  → `actions/checkout` added to the release job.
- #9: WebView2 bootstrapper fwlink `linkid=2146403` is DEAD (redirects
  to a Bing HTML page — the new size guard caught it: 93 KB < 500 KB
  floor, build failed cleanly instead of shipping a corrupt installer)
  → the link the Edge WebView2 dev page's "Get the Link" button uses
   today: `https://go.microsoft.com/fwlink/p/?LinkId=2124703`
   (MicrosoftEdgeWebview2Setup.exe, ~2 MB, msedge CDN; verified
   2,000,000+ bytes + PE32).
- #10 (Copilot, PR #2 `fix/inno-bootstrapper-check` + a follow-up): the
  `.iss` `Check` function's size call did not compile under Inno Setup
  6.7.1 — `FileSize()` unsupported → `GetSizeOfFile()` (d0dcd6b) →
  `FindFirst`/`SizeHigh`/`SizeLow` (7b0fd72). AUDITED: across all three
  commits since fb18497 (d0dcd6b + merge b258ff1 + 7b0fd72) the ONLY
  file touched is `packaging/CanOpener.iss` — nothing outside the
  installer (owner's "only touched the installer" belief CONFIRMED).
  Final logic is behaviourally equivalent to the intent: a real ~2 MB
   bootstrapper passes, a 94 KB error page fails, a missing file skips
   the [Run] step.
 - #11 (round-2 push, 2026-12-25): ISCC (Inno 6.7.1) rejected the
   rewritten [Code] — "Error on line 53: 'BEGIN' expected": `;` lines are
   comments only in Inno's SCRIPT sections; [Code] is Pascal, where `;` is
   a statement separator (the [Files]-style `;` comment blocks carried
   into [Code] were the defect). Fixed: all four [Code] comments are now
   Pascal `{ }` blocks (no braces inside — comments don't nest), and
   `Cardinal` → `Integer` (not in Inno Pascal's documented types). Note
   for the future: the 7b0fd72 .iss was NEVER CI-compiled (it merged
   after the last green run) — the FindFirst form was doc-audited, not
   machine-verified, until this run.
 - #12 (post-#11 run, 2026-12-25): ISCC failed again — "Error on line
   57: is ('=') expected" at `GUIDS: array[0..3] of String = (...)`. The
   official "Pascal Scripting: Introduction" differences list is explicit:
   "No typed constants (const X: Integer = 1). Only untyped constants".
   Deeper audit of the RemObjects Pascal Script compiler source
   (uPSCompiler.pas) found the const-expression parser (ReadConstant/
   ReadFactor) accepts SCALAR const values only (strings, ints, reals,
   prior consts, parenthesized grouping) — NO array literals at all, so
   even the untyped `GUIDS = (...)` would have been the next failure.
   Rewrite: GUIDs as four separate untyped string consts (GUID1..GUID4),
   BuildAtLeast without static arrays (scalar vars only),
   HaveWebView2Runtime as an explicit or-chain, `High(GUIDS)` dropped
   (docs: "Low, High, and SizeOf must be used with a variable, not a
   type"). Also
   machine-verified against compiler source this round: IsCompatibleType
   accepts Integer-vs-LongWord comparisons (SizeHigh/SizeLow are
   LongWord), DoVarBlock accepts comma var lists, builtins Pos/Copy/
   Length/StrToIntDef registered, #13#10 string escapes parsed,
   Exit-after-Result matches the "No Exit(Value)" rule, declaration
   order avoids forward references.

 - #13 (post-#12 run, 2026-12-25): ISCC failed a third time — "Error on
   line 110: Unknown type 'HKEY'" at my `HaveRuntimeIn(keyType: HKEY;
   ...)` parameter. ROOT CAUSE: docs-vs-compiler VERSION mismatch — the
   current docs (and issrc main) register `HKEY` and document
   RegQueryStringValue with `RootKey: HKEY`, but CI's Chocolatey Inno
   6.7.1 registers the built-in as `RootKey: Integer` (verified in
   Shared.ScriptFunc.pas at tag is-6_7_1) and its type table has no
   HKEY; HKCU/HKLM64 are Integer constants in both. Fix: parameter is
   now `Integer`. The whole [Code] was then audited against the 6.7.1
   source (type table, function signatures, constant registrations at
   tag is-6_7_1) plus the pinned Pascal Script submodule
   (pascalscript@d6e2543) for all grammar rules — HKEY was the only
    mismatch found. Lesson: never trust "current docs" for a version-
    pinned toolchain; check the source at the exact version tag.
  - #14 (owner installed the green-build installer, 2026-12-25): the
    [Code] now compiles AND runs (owner screenshots show my WebView2
    failure message), so the three compile failures are closed. But the
    app still failed on python312.dll, and my "installation incomplete"
    check fired. Owner states 100% no antivirus involvement, and I was
    wrong to blame it. REAL ROOT CAUSE (verified in the 6.7.1 compiler
    source): the [Files] entry `Source: "..\dist\CanOpener\*"` was
    missing the `recursesubdirs` flag — Inno's `*` alone copies only
    the TOP LEVEL (CanOpener.exe) and skips the entire `_internal` tree,
    so python312.dll (and the vendored VC++ runtime) were never in the
    installer at all. LoadLibrary error 126 = file absent, not a missing
    dependency. Fix: `Flags: ignoreversion recursesubdirs`; dest
    mapping verified in the same source (_internal\python312.dll ->
    {app}\_internal\python312.dll). All AV-blame messaging removed from
    the installer per the owner (CheckInstalledFiles/FileMissingOrSmall
    deleted; comments neutralized).
  - #15 (0x80040c01 deep dive, 2026-12-25, owner: "give A one more go,
    you are not the only one who runs into this"): the owner was right —
    0x80040c01 is a well-known, widely documented WebView2 installer
    failure (MS Q&A "Same question: 80+", GitHub #1582/#555 with MSFT
    responses, 2020-2026). Verified findings: (a) Microsoft's CURRENT
    official error-code table (the page the WebView2 download page
    links): 0x80070057 = invalid parameters; 0x8004xxxx (anything) =
    "installation or update files are missing or corrupt" <- the family
    0x80040c01 belongs to; 0x80040154 = Edge update service missing/
    disabled. (b) MSFT (champnic, #1582): 0x80040c01 "can be due to
    incorrect parameters when calling the installer"; that issue's
    resolved case was the bootstrapper's SELF-SIGNATURE verification
    failing when a signature chain is overwritten (we never sign it, so
    not our cause, but it proves the self-check). (c) #555: the
    bootstrapper's parameter parsing is strict and ORDER-SENSITIVE —
    "/silent must be first", "any parameter after /install can cause
    this error", MSFT: match the docs. OUR TWO REAL BUGS (vs the current
    official docs, updated 2026-10): the installer called the
    bootstrapper with '--silent --major-version-only
    --accept-license-terms' and app.py with '--major-version-only
    --accept-license-terms' — NOT the documented form '/silent
    /install' (single dash, that order, only those flags), and the two
    -- flags are documented nowhere in the WebView2 ecosystem (zero
    search hits) = the "incorrect parameters" cause MSFT named; the
    un-honored --silent also explains why the bootstrapper's own UI
    showed in the owner's screenshot. And the detection: current docs
    say the per-machine pv key is under HKLM\SOFTWARE\WOW6432Node\
    Microsoft\EdgeUpdate\Clients\{F3017226...} on 64-bit Windows (32-bit
    view; Microsoft's own WiX sample searches HKLM Win64="no"), while
    per-user registers under HKCU — we checked only the native 64-bit
    view + HKCU, so a machine-wide runtime (present on most Win10/11
    boxes) was invisible and the bootstrapper ran anyway. (46b186a had
    "fixed" app.py the other way; the docs' current wording wins.)
    Bootstrapper binary (the exact 1,997,576-byte PE32 CI ships from
    LinkId=2124703) analyzed: thin client on the EdgeUpdate
    infrastructure (MicrosoftEdgeUpdateSetup.exe, Global\EdgeUpdate,
    needsadmin=prefers), Windows Update fallback strings present
    (WUZDPBlocked et al.) so update-path-blocking machines surface
    0x8004xxxx too; args via CommandLineToArgvW; CI's download intact
    (no "corrupt bootstrapper" cause on our side). Standalone-installer
    fallback surveyed but NOT added: no stable public URL found
    (developer page JS-rendered, old fwlinks dead, not in the NuGet
    nupkg) and Fixed Version is now 250 MB+; detection + invocation
    fixes + manual URL + --server escape cover the documented surface.
    FIXES: [Code] checks HKCU/HKCU32/HKLM32/HKLM64 (all registered
    Integer constants in 6.7.1, verified at is-6_7_1) × four GUIDs,
    runs the bootstrapper only when the runtime is really missing, with
    the documented '/silent /install'; app.py does the same all-view
    detection (views 0 + KEY_WOW64REG over HKLM + HKCU), runs '/silent
    /install' with a 900 s timeout, and its failure message names the
    internet requirement + the --server escape hatch.

16. 2026-12-26 (--server / no-console silent deaths) — OWNER SMOKE TEST:
    "you managed to sequester the errors, but it still does not run;
    --server asked once for network perms, but nothing stays running."
    The packaged Windows exe is console=False (GUI subsystem, no console
    at all): a --server run outside a visible cmd prints nothing
    anywhere, and a crash leaves only the error log nobody knew to look
    for. Three real death paths found in the old code and fixed:
    (a) DuckDB one-writer-per-file lock — the window instance holds
    canopener.duckdb open, so a second process (--server) dies inside
    create_app with a raw IO error (invisible in a console-less exe);
    (b) stale LAN IP — _lan_ip() can return an address that no longer
    exists after NIC/VPN/DHCP changes; the bind raises OSError and
    kills the process; (c) port already in use — --server had no
    reuse handling (window mode did). FIXES (app.py + desktop.py):
    _create_server_app() turns the DB-lock into an actionable message
    in both modes; run_server() on an already-listening port says
    "already running at http://127.0.0.1:<port> — reusing it" and exits
    cleanly instead of dying on the bind; _can_bind() pre-checks the
    LAN address and falls back to loopback when it is gone; the running
    server's URL is written to <data>/canopener-server.txt (findable
    without a console); desktop.py now shows a Windows MessageBox with
    the canopener-error.log path on any startup exception, so a
    console-less failure can no longer be invisible. Verified locally:
    syntax, port-open short-circuit, simulated DB-lock message, and a
    full --server boot serving /api/health on LAN + loopback.
    STILL OPEN: the exact cause of the window-mode death on the owner's
    box (needs the now-visible canopener-error.log; candidates: the
    installed build pre-dates the recursesubdirs fix, pythonnet/.NET
    load failure, or a WebView2 create-environment failure).

17. 2026-12-26 (prebuilt progress "lie" — private-release 404s) — OWNER
    SMOKE TEST (b67bfc3 build, running via --server): "the image posted
    seems to be a lie. Is the download/fetch wired in?" Verified: the
    fetch IS real (core/pieces.py fetch_piece = HTTP download, sha256
    verify, zstd decompress, transactional DuckDB ingest) but it can
    NEVER succeed while the repo is private — the pieces live on the
    private release 2026-12-23, the app sends no credentials, so all 25
    fetches 404 (already established 2026-12-25, "Parked" note). The
    bar counted attempts, not successes: each 404 fails fast (~6 s),
    the loop advances, the bar races to 100% installing nothing, and
    failures were invisible in the live line (only the final line).
    FIXES (app/server.py + app/static/app.js): a pre-flight HEAD probe
    of the first piece URL — unreachable (404/401/403/timeout) → no job
    starts and the data screen shows "Not started: the prebuilt sets
    cannot be downloaded (HTTP 404): the data release lives in the
    private repo … Use the Official route, or make the data release
    reachable" (local CANOPENER_PIECES_DIR skips the probe); the live
    progress line now lists failures as they happen ("3 failed: ati,
    bills, briefing_notes"). Verified with the Flask test client: real
    private URL → state=error + message, no job; reachable local URL →
    probe passes, job runs, download + checksum verification; 404 URL →
    state=error.
    CORRECTION (same day, after the owner's public-repo test — see
    #18): "dead while private" was the wrong root cause. The piece tag
    in pieces.json (2026-12-23) points at a release that does not exist
    (the pieces ARE on GitHub — on data-2026-12-23, verified). Public
    repo or not, every piece URL is a 404 because of the dead tag.

18. 2026-12-26 (owner's public-repo test: no network, bar still
    advances — the piece tag pointed at a release that does not exist) —
    Owner: "I switched it to public when I tried. It's faking it. I
    watched to see if it's hitting the network, it is not. … Bytes not
    %. … Stop questioning things I tell you and look." Looked: remote
    tags are app-2026-12-25, app-2026-12-26, data-2026-12-23 ONLY — no
    2026-12-23 tag. So pieces.json (tag 2026-12-23) pointed every piece
    URL at a nonexistent release → 404 for all 25 regardless of repo
    visibility (request + 404 = no visible transfer — the owner's
    observation is the ground truth, and it exposed the dead URL my #17
    analysis missed). The 25 pieces ARE on GitHub: an earlier session
    had uploaded them to data-2026-12-23 (build-box artifacts
    /tmp/opencode: chunklist.txt, chunks/, split_pieces.py); with the
    owner's PAT I verified 25/25 asset names + exact sizes on that
    release, and an authenticated download of corp (25,028 B) matches
    its manifest sha256 byte-for-byte. So NOTHING needed uploading.
    FIXES: pieces.json tag → data-2026-12-23 (the real data release);
    probe error names the exact URL (openable in a browser) and the
    rejection is logged; full console + <data>/canopener-data-install.log
    for the whole install (per-second BYTES + MB/s, piece URL, "hashing
    cached" label for the no-network path, checksum/ingest outcomes,
    timings, full failure text, finished summary); data-screen line
    shows bytes ("12.4 MB / 45.1 MB") + live failures. Verified: real
    bills piece through a local server → probe 200, download, checksum,
    5,481 records; cache-hit run logs "hashing cached"; dead URL → error
    with the exact URL.
    REMAINING GATE (owner call): the app downloads the data
    anonymously, so the data release must be reachable without repo
    access — the repo public (the stated end-goal at the release gate)
    or the data on a public repo. The owner flipped the repo public for
    the earlier test and back again; the re-test after 48b844e needs it
    public (or a public data repo) to see the pieces download for real.
    With it public, "Start — 25 Prebuilt" should now download for real
    (correct tag + pieces present) — console shows the bytes moving,
    the log file in the data dir keeps the record. Official-route-only
    remains the fallback until then. (The PAT the owner supplied was
    read-only for this verification; no upload was needed.)

Owner status (2026-12-25): the first fresh run after the round-2
rewrites went GREEN (all five jobs + release published) and the owner
installed it — the [Code] compiles and runs, closing battle log #11/#12/
#13. The install then exposed the REAL bug (#14): missing `recursesubdirs`
flag meant the `_internal` tree (python312.dll etc.) was never bundled,
so the app could not load Python. That is now fixed and all AV-blame
messaging is gone from the installer. #14's remaining open item (the
WebView2 bootstrapper failing with 0x80040c01 on the owner's box) was
then deep-dived per the owner ("give A one more go"): it is a widely
documented bootstrapper failure (MS Q&A "80+ same question", MSFT-
answered GitHub issues) and we found + fixed OUR two contributing
bugs — an undocumented/mis-parsed bootstrapper command line (now the
documented '/silent /install') and a registry check that missed the
WOW6432Node view where a machine-wide runtime actually registers (now
all views are checked in installer AND app, so a runtime that is
present is detected and the bootstrapper is not run at all). A2 stays
IN PROGRESS: one more fresh run is needed to republish with the
recursesubdirs + WebView2 fixes, then the owner re-installs; expected
result is the window opening on the owner's box (most Win10/11 boxes
already carry the runtime). If the runtime is genuinely absent and the
download is blocked on that box, the manual URL + --server escape hatch
remain.

Owner smoke test round 2 (2026-12-25, new installer): two more failures,
both fixed (details in NOTES.md "round 2"): (1) "problem installing
0x80040c01" with the Edge logo = the WebView2 runtime install failing on
the owner's box (generic Edge-installer-stack failure code) — the .iss
now runs the bootstrapper from [Code], verifies the runtime in the
registry afterwards (HKCU + HKLM64, same GUIDs/floor as app.py) and
explains any failure (retry at launch, manual URL, `--server` + browser
escape hatch); (2) "Failed to load Python DLL python312.dll" = the
bundled Python links against the VC++ 2015-2022 runtime
(VCRUNTIME140.dll), which a clean Win10/11 box is not guaranteed to have
(import table of the real python312.dll verified) — the app now bundles
the seven MSVC 14.44 runtime DLLs from the official vc_redist.x64.exe
(packaging/vcruntime/ → _internal); the installer also verifies its own
files post-copy and names the likely AV-quarantine cause if they are
missing. app.py fixed along the way: the WOW6432Node registry path made
system-wide runtimes invisible to _ensure_webview2, and the manual
download URL was the dead fwlink. Local Linux frozen build still passes;
Windows layout + ISCC compile must come from the next workflow run
(every Inno Pascal construct re-verified against the official docs).

Note (2026-12-25): the work-plan lettering was reworked while this chunk
was still in progress — docs-only change; nothing relevant to A2 or the
installer path (code, packaging/, .github/workflows, release job) was
touched.

### A2.1 — Certification: test each installer AS-INSTALLED (release gate)

Goal: before we go public, each installer must be certified in a real
"installed and working" state — not just "the build is green." Green CI
only proves it compiles/packages; certification proves the installed
artifact actually runs.

**Release gate (owner's rule):** once **mac + windows** are certified
working-as-installed, we go public + the release is final. Linux is
partial (owner's call) — the owner's smoke-test path is mac + windows.

**Step 0 (BLOCKER) — republish from current main.** The published
`app-2026-12-25` is built from 8b4286b (stale; broken Windows installer —
see CRITICAL note above, and round-2 fixes landed after it). Do a
**fresh `workflow_dispatch` run from current main** (do not re-run the
old run: "Re-run failed jobs" uses the old workflow code). Its release
job now deletes the old release (tag included) and republishes all five
assets from the fixed code, and the tag will point at the new commit.
Only after that run is green should certification start — otherwise
Windows is certified against a broken build.

**"Working state" checklist (same for every platform):**
1. Install on a clean machine / clean user profile (no pre-existing data).
2. Launch. macOS: first launch is right-click → **Open** (unsigned
   ad-hoc build). Windows: double-click (per-user, no admin). Linux:
   `chmod +x` once, then run.
3. Onboarding / data-setup screen appears; the three options (Prebuilt /
   Official / Live) render.
4. Pick a data path that works unauthenticated — **Official** (the
   prebuilt GitHub release is 404 for anyone without repo access, so use
   Official for the cert pass) — and confirm a source downloads +
   ingests.
5. Search returns rows (entity + keyword); open a record report →
   provenance (source URL, fetch method, dates) is present.
6. Entity dossier / a group / a watchlist / a retention policy each work.
7. CSV export (and card export) works.
8. Data lands in the per-user data dir; uninstall (Windows) does not
   touch that data.

**macOS — owner (both arm64 + x86_64 DMGs):**
- Install each DMG to /Applications, right-click → Open, then run the
  checklist above. arm64 is the primary target; x86_64 is the parity
  check (same code, Intel runner build).
- Known-good from the first smoke test: arm64 installed clean + launched
  + was downloading data (Official route). Re-verify on the fresh
  (republished) DMG.

**Windows — owner (must come from the fresh re-run, NOT the stale
release):**
- Install the .exe (per-user, no admin), run the checklist.
- This is the platform the 1392/corrupt-bootstrapper bug hit; confirm
  specifically that the WebView2 bootstrapper step no longer errors and
  the window opens. If the runtime is missing, the app's first-launch
  `_ensure_webview2` should install the bundled bootstrapper (or point
  at the Microsoft page) rather than crash.

**Linux — this environment is aarch64; partial (owner's call):**
- DONE here (headless, aarch64, throwaway data dir): app boots,
  `/api/health` → 200 `ok:True, records:0, sources:25`;
  `/api/onboarding` → 200, bundle tag `data-2026-12-23`, 24 sources
  listed, all four presets (quick / minimum / money / parliament)
  resolve; `index.html` serves (22 KB); a fresh 1.3 MB DuckDB is
  created (schema + seeded sources + default keep-all policy); the
  registry enumerates all 25 sources. → headless app path OK.
- Cosmetic: on process exit the background scheduler thread dumps core
  during teardown (all checks above already passed). Non-blocking; flag
  for a later hardening pass, not a cert blocker.
- STILL NEEDED (owner's x86_64 box): the actual **x86_64 AppImage**
  as-installed — this box is aarch64, so the AppImage binary itself
  (bundled Qt, AppRun, `libminizip` preload) is not exercised here.
  Run the checklist on the republished AppImage.

**After both are green:** go public (owner's call on repo visibility) +
mark A2 DONE; the `app-<date>` release is final.

### A2.2 — Graceful stop from the web interface  [DONE in code 2026-12-26 — rides the next run; owner smoke test: click Stop, confirm clean exit]

Owner (2026-12-26): "we need a graceful exit to be enabled from the web
interface - server has no clean way to shut it down." True as shipped: a
--server run (console-less packaged app) could only be stopped with
Ctrl-C in a console or by killing the process.

Implementation (app/server.py + app.py + app/static):
- POST /api/shutdown: closes the DuckDB connection (flushes the WAL),
  then calls the registered server hooks (werkzeug .shutdown() on each
  listener — LAN + loopback in --server LAN mode), and returns; the
  process exits when the entry point's serve loop returns.
- The entry point serves via werkzeug make_server() (instead of
  app.run): make_server returns the server object BEFORE the serve loop
  starts, so the hooks can stop it mid-flight. All three serve sites
  (window-mode loopback, --server LAN + loopback, loopback-only)
  register their servers via register_shutdown_hooks().
- UI: a Stop button in the header (confirm dialog). In the desktop
  window it closes the window after the server stops (window.close() —
  pywebview intercepts it); in a plain browser it shows a
  "server stopped, close this tab" farewell. A mid-download stop is
  safe: the partial .zst.tmp is dropped and re-downloaded next time
  (fetch_piece's size check).
- Verified headless (5/5 + deep run): Stop → clean exit <1 s, port
  released, DB closed + re-openable. Two bugs found and fixed while
  verifying: register_shutdown_hooks copied the (empty) list at
  registration instead of aliasing it (Stop was a no-op), and a
  startup race where the loopback server registered before the main LAN
  server existed (early Stop could leave the main server running
  forever). Full detail in NOTES 2026-12-26.

## B — `update` generalized to all blobs

Scope: extend `core/updates.py` (today: lobbying_mcr + lobbying_reg only)
to every bulk source, per strategy:

- full-history files (grants, travel, contracts, contracts_pd, ati,
  estimates, intl_*, spend, elections, bills, briefing_notes,
  ogc_catalog, statscan): download latest, diff by record id, insert
  new rows only — no wipe-and-redo
- append feeds (committee_meetings): same diff approach
- corpora (hansard, committee_evidence, crtc — wayback-only):
  re-enumerate, fetch missing files only, ingest what's new
- ephemeral (news): re-pull, replace

Granularity: per source + groups (money, parliament, all-quick);
separable probe / download / ingest steps.
"How long": measure real duration each run, persist in `sources`;
`update --list` shows last updated, data age, measured duration, lag.
Accept: `canopy.py update <any-blob>` works; `--list` shows real numbers.

## C — Connector lint gate + user plugins

Scope: conformance lint before any ingest (the "connector of
connectors"):

- required fields, dates parse, stable record ids, amounts numeric,
  extra JSON-able, row count in sane band
- entity hygiene: non-empty entity_norm, known entity_type,
  consistent naming shape (cross-matching rides on this)
- source_id namespace: built-ins always win
- fail -> refuse ingest

Plus: `canopy.py lint <source>`, dry-run pull (show N rows + entities,
touch nothing), user-connector directory (config path, loaded after
built-ins, can never shadow), scaffold command, user sources appear in
the app picker. Accept: a deliberately broken test connector is
refused; a clean one ingests and shows up.

## D — Dropped-fields audit, all connectors

For each connector: list file columns vs what is ingested, ingest the
clearly useful ones (grants pattern: expected_results etc.), document
the rest in NOTES. Approved by owner.

## E — LLM hooks

Leave integration points only, no feature built: clean access to record
text, search results as JSON, report data. Approved by owner.

## F — Entity evidence: postal-code / address disambiguation  [READY — new 2026-12-25]

Use the location fields already ingested as disambiguation evidence in the
entity layer — no new data, no automatic merges (merges stay human-approved,
versioned, reversible as they are today):

- Candidate display — `GET /api/entity_candidates` carries per-candidate
  location context (distinct postal / city / province + mention counts,
  entity-mention → records.extra join) so same-person vs different-person
  is a judgment with evidence, not name spelling alone
- Entity dossier — `/api/entity/<norm>` gets a location block (addresses
  involved, payments per address)
- Cross-links — the X-Ref `duplicate_donors` / `name_variant_donors` rows
  deep-link into the involved entities' dossiers, so flag → review → merge
  is one click
- Data note: postal/city/province exist in `extra` only on elections
  (`contributor_postal` / `contributor_city` / `contributor_province`) and
  grants (`recipient_postal`); other sources have no location fields, so
  the evidence is elections-led until ingest widens them

Accept: searching a common name shows per-candidate address evidence; the
dossier shows where payments came from; duplicate-donor rows open the
involved entities.

## G — Third-party + data licensing pass  [READY — deferred by owner 2026-12-24; must land before H's final publication]

Two surfaces, no building:

1. Dependency licenses — core set is permissive (MIT/BSD/Apache:
    duckdb, flask, pandas, zstandard, pywebview). PyQt6 /
    PyQt6-WebEngine are GPLv3 (or commercial), pulled in only for the
    Linux backend — Windows (pywebview uses system WebView2) and macOS
    (system WebKit) never install them. Decision for the A2 Linux
    .AppImage: bundle Qt and ship the GPL notices, or ship a
    WebKit-only build. → DECIDED 2026-12-24 (owner, asked at A2 start):
    bundle Qt, ship the GPL notices (packaging/gpl-notice.md goes inside
    the AppImage). Windows .exe and macOS .dmg: no action.
2. Data licenses — every connector already carries its per-source
   license in the DB (mostly Open Government Licence - Canada).
   Public redistribution of the bundle needs an explicit attribution
   in README + release notes: data from official Government of Canada
   open-data portals, with the OGL-CA attribution line and official
   license link. README's provenance section covers code; data gets
   its own lines.

Accept: published surfaces name the dependency licenses and attribute
the data to its official sources; the A2 installer packaging decision
is recorded here.

## H — Closeout

NOTES.md current, final commit, bundle rebuild (do it last — after data
settles; current bundle 2026-12-23 is stale vs grants re-ingest).

Final publication (replaces the current GitHub state, per owner
2026-12-23):
- Purge internal docs from the repo before publishing: docs/dxs-intel.md,
  docs/dsx-build-plan.md, docs/work-order-night-1.md, NOTES.md,
  WORKPLAN.md, PREFLIGHT.md.
- Re-verify every published surface against the standing rule (repo
  files, README, release notes, app UI strings). Leaks already fixed in
  the 2026-12-23 pass: index.html x2, README (docs list + provenance
  section), CONTRIBUTING x2, youtube docstrings x2, verify_live.py x2,
  dev-env.md note.

## I — Data scale & depth: closing the gaps  [READY — added 2026-12-25; starts after A2; investigation-only]

The reference tool (docs/dsx-intel.md) claims scale we do not have on five
dimensions. This chunk breaks that out into five investigations. No building
in this chunk — the build work becomes follow-on chunks named from the I
results. Nothing in I touches the DB, the bundle, or the app.

Method (owner requirement, 2026-12-25):
- Every item closes with a **definitive answer per claim**: ACHIEVABLE /
  PARTIAL (to what boundary) / NOT ACHIEVABLE, with a reason that more
  effort does not fix (source never digitized, never archived, access
  walled, claim unverifiable). A "memo recommending we build X" is not a
  definitive answer.
- Investigation = probing the actual sources (fetch the file lists, count
  the rows, test the fetch routes) — not estimating from the claims. If a
  probe is inconclusive (wall, outage, quota, needs the owner's key), the
  item stays open until the probe can run. Further research beyond the list
  in each item is in scope and gets added when found — the lists are a
  floor, not a ceiling.
- Depth is not effort. "Back to 1970" is only achievable if the data was
  ever digitized; older vintages may exist only as printed tables, punch
  cards or microfilm. Each item must state the digitized boundary.
- The reference numbers are claims from garbled auto-captions, not ground
  truth. Where a claim cannot be verified, the definitive answer is
  "claim unverifiable — our measured boundary is X."

Gap table (ours = measured 2026-12-25 on data/canopener.duckdb, 25 sources /
13,082,836 records / 34,902,851 mentions; theirs = claimed, from transcripts):

| Dimension | Ours (measured) | Theirs (claimed) | Verdict |
|---|---|---|---|
| Source count | 25 sources | "23 databases" | count parity; depth differs (below) |
| Election participants | 634,596 distinct individual contributors (deduped, "as reviewed" file only) | 900,000+ participants, "multiple EC databases", 2014→ ("could have done 2003") | GAP — I1 |
| CRTC | 9,597 pages (Wayback CDX only; recent years ~200/yr vs ~500-900/yr mid-2010s) | "~hundreds of thousands, maybe a million pages" | GAP — I2 |
| StatsCan | catalogue only: 10,283 dataset records, zero time-series values | time series archived to **1970** | GAP — I3 |
| YouTube | pipeline wired, 0 videos in the DB | 10,000+ videos saved locally w/ transcripts (WEF 10,063; Global News 53,000) | GAP — I4 |
| Committee evidence | 1,475,697 records, 2002 → **2015-06-18** (ends) | 2015 → today | complementary split — I5 |
| Estimates | 22,187 records, FY2021-22 → 2025-26 | pre-COVID →, plus deleted tables (FY14-18, 2020-23) recovered via Wayback | GAP — I5 |
| Hansard | 502,360 records, 2008-11 → 2026-12 | 2015 → ("expandable pre-2015") | AHEAD — verify in I5 |
| Refresh cadence | manual per source; diff-based updates = chunk B (planned) | 5–10 minute interval | parity via B — scope in I5 |
| News | 176 records, ephemeral last ~6 weeks | integrated CA/US/intl news, by day/week | check in I5 |

Already ahead (keep, no work): open tool + reproducible published bundle
(theirs is proprietary, closed code); pre-2015 Hansard; full-history lobbying
registry (1996→) + MCR (2008→); travel 1999→; grants 1989→;
contracts_pd 1999→; watchlist live (4 watches, 5,232 hits); entity merging +
retention policies shipped.

### I1 — Elections participants: 634.6k → 900k+ (and the missing spend side)

Claim: "900,000+ participants", "multiple EC databases". Ours: one file —
contributions **as reviewed** (od_cntrbtn_audt_e.zip, 2000→; 6.6M rows;
634,596 distinct contributor persons; 8,801 recipient persons).

Investigate:
1. What his 900k actually counts — raw name strings pre-dedup (he documented
   45,000 rows → ~25,000 after dedupe for one person, so raw counting is
   plausible), "as submitted" + "as reviewed" combined, or all EC files.
2. Enumerate the full Elections Canada open-data file set (the od_* zips:
   contributions submitted/reviewed, party / district / leadership expenses,
   leadership contributions, financial results). Row counts, distinct
   contributors, date span per file. Caveat: the contributions zip 404'd
   within an hour of our pull (NOTES night 11) — file churn is real;
   enumerate fast, cache immediately.
3. Ingest plan for the missing files (expenses = money OUT; leadership =
   leadership contributions — both feed the "where did the money go" side he
   searches). Keying + cross-file dedupe (postal + amount — chunk F
   groundwork); bundle-size impact (elections piece is 954 MB zst today).
4. Definitive ceiling probe: the maximum distinct-participant count across
   the EC files that are retrievable **today** (live or via Wayback). The
   live file set churns — the contributions zip 404'd within an hour of our
   pull — so record what exists on probe day and whether each file is
   archived; the ceiling moves when files are deleted upstream.

Better-than option: publish both numbers honestly — raw rows AND deduped
person entities. "Deduped participant count" is a metric he does not claim.
Definitive answer: 900k+ is ACHIEVABLE (deduped participants across all
retrievable EC files = N ≥ 900k) / PARTIAL (N; file X missing) / NOT
ACHIEVABLE (his count is pre-dedup raw and/or uses data outside the public
set). Plus the per-file table, the measured ceiling, ingest plan, bundle
impact.

### I2 — CRTC corpus: 9.6k pages → the real archive size

Claim: "hundreds of thousands, maybe a million pages". Ours: 9,597 pages via
Wayback CDX (2006→ plus scattered 1984-2005, transcripts 1998→). The ceiling
is the Wayback Machine's crawl coverage of crtc.gc.ca, not CRTC's publishing.

Investigate:
1. Measure the true corpus: CRTC's per-year index pages
   (/eng/archive/YYYY/) are archived far more reliably than leaf pages —
   enumerate every document URL from the archived indexes (EN + FR), count
   the real total since 2003 (and the dt82-xx era before).
2. Coverage delta: of the enumerated URLs, how many have a Wayback snapshot
   today (multi-pass CDX)? The remainder = unfillable pages, by year.
3. Access routes for the missing: live site is Cloudflare-walled from this
   machine — test whether that is wall-by-hour (owner's browser, a plain
   UA) or structural; French mirror; decision PDFs (different urlkeys, may be
   archived where .htm is not); Internet Archive Save-Page-Now backfill (rate
   limits, ethics of mass SPN).
4. Volume/cost: storage per page (9.6k pages → 31 MB zst today ⇒ ~1M pages →
   ~3-4 GB compressed), fetch time (~1 page / 2s ⇒ ~1 day per million).
5. Per-era digitization check: the per-year indexes are the authoritative
   count — "a million" may be a garbled caption, so count the index pages
   before believing the claim. For the pre-2003 era: HTML, scanned PDF, or
   paper? If PDF-only, decide whether OCR counts as "achievable" (owner
   call).

Better-than option: EN + FR bilingual corpus — his is English-only as far as
the transcripts show.
Definitive answer: corpus = N pages (EN+FR); M retrievable now, K fillable
via documented routes (which routes), R unreachable — reason per year
(unarchived / never digitized / walled). Plus storage + time estimates for
M+K.

### I3 — StatsCan: catalogue → time series back to 1970

Claim: "archived back to 1970". Ours: catalogue only — 10,283 dataset records
(title/description/tags/data URL), zero values, no on-demand fetch wired.

Investigate:
1. Scope definition — his "StatsCan to 1970" is almost certainly a curated
   set of headline series, not all of StatsCan (billions of observations;
   out of scope for a records DB). Candidate families: CPI, GDP / national
   accounts, employment / labour, household income & spending, housing,
   immigration, trade, finance / debt.
2. Per-family digitization probe — the gating question, not the effort
   question. For each candidate family find: (a) the oldest year in the
   open.canada.ca CKAN resource files (the statscan.gc.ca site is
   WAF-walled from this machine; the CKAN mirror is the path — it built the
   catalogue; many families only start at 2001 or 2016 there); (b) whether
   any live StatsCan API route still serves older vintages (legacy
   Statistics API v2, "Data product" endpoints) — probe from this machine,
   and if walled, from the owner's; (c) where the pre-digitization vintages
   exist today (printed tables, CANSIM punch-card era, microfilm) — that
   form is NOT ACHIEVABLE in this project; it is the documented boundary.
   "To 1970" is plausible for headline macro series (CPI runs back decades,
   GDP quarterly from 1948) and implausible for survey microdata — verify
   per family, do not assume.
3. Storage + query design: observations table (series_id, date, value, unit,
   frequency, vintage) — bundle impact of the "core set" in GB; search
   semantics (keyword over series titles + unit/frequency filters vs value
   scans).
4. Refresh: which series move monthly (CPI, employment) → rides chunk B's
   diff approach.
Definitive answer per family: ACHIEVABLE to YYYY (via which route) / PARTIAL
(YYYY → 1970 not digitized: printed/microfilm only — boundary documented).
Recommended core set = the achievable subset; schema + bundle impact.

### I4 — YouTube: 0 → 10k+ videos with transcripts

Claim: "10,000+ videos saved locally… all signed by YouTube" (WEF alone
10,063; Global News 53,000). Ours: pipeline fully wired (core/youtube_fetch.py
+ connectors/youtube.py) but 0 videos ingested — waiting on the owner's
YOUTUBE_API_KEY.

Investigate:
1. Quota/cost math: Data API v3 default 10,000 units/day (playlistItems 1u,
   video stats 1u/50) ⇒ catalog + stats for 53k videos ≈ a few hundred units,
   one day's quota. Transcripts go via youtube-transcript-api (non-API):
   ~1-3 s/video ⇒ 10k ≈ 3-9 h, 53k ≈ 1.5-4 days of background runs.
2. Design deltas vs the current pipeline: (a) transcript truncated at 40,000
   chars → store full; (b) no timestamps → he deep-links to the exact video
   moment + name-occurrence skip-through, so store segments with start
   times; (c) one channel per catalogue → multi-channel + incremental
   (new uploads only).
3. Storage: 53k × ~30-80 KB ≈ 2-4 GB (bundle impact; starter-pack option).
4. ToS posture: official API for metadata; the timedtext transcript endpoint
   is grey — document the same posture he runs ("all signed by YouTube").
5. Owner input: which channels for v1 (his dig targets: WEF, Global News, …).
6. Availability probe on the shortlisted channels **before any bulk run**:
   per channel — total video count, transcript availability (sample
   50-100: none / ASR-only / manual captions), deleted / private /
   region-blocked counts. "10k+" is only achievable where transcripts exist
   and the fetch route holds at scale — measure that, don't assume it.
Definitive answer per channel: V videos, T transcripts (A of them ASR-only),
not retrievable: D (private / deleted / region-blocked / no captions). Plus
quota math, design deltas, storage estimate, channel shortlist for the
owner's pick.

### I5 — Breadth audit: count parity ≠ depth parity (the rest of the scale list)

One pass over every remaining claimed scale item — quantify ours, measure
theirs, decide work per item:
- Committee evidence post-2015 (ours ends 2015-06-18; his starts 2015) —
  source = parl.ca PDFs → text extraction; size estimate.
- Estimates FY2014-18 + 2020-2023 (he recovered the deleted tables via
  Wayback by reverse-engineered filenames; ours start FY2021-22; the
  intl_obligations precedent says Wayback may not hold the full files —
  check per file).
- Hansard completeness (ours 2008→; verify no gaps; better-than option:
  pre-2008 via the Open Parliament archive — he has not done this).
- Public accounts / transfer payments (his 2025 foreign: 604 records, $6B,
  ~1-yr lag) vs our intl_assistance (34k records, ends 2016-17 — check what
  that source actually covers).
- Procurement / CanadaBuys (ours: contracts 2009→ in two files +
  contracts_pd 1999→; his: 2015→; verify ours is complete after the
  cbcomplete.csv deletion).
- News by day/week (ours: 176 records, ephemeral; feed breadth + retention
  decision).
- Finance Canada debt / public debt charges (ours: debt_charges 2,259; he
  found ~$46B live — verify depth).
- Bill tracker continuity (ours: bills 5,481; verify readings history +
  freshness).
- Refresh cadence: what "5-10 minutes" actually refreshes (likely only the
  constantly-moving sources: lobbying, election filings) ⇒ realistic parity
  target for chunk B = diff updates + frequent cadence on the fast sources.
Definitive answer per row: work needed (what, size) / ceiling documented
(reason: never digitized, never archived, deleted upstream, access walled,
claim unverifiable) / already ahead. The full 25-source table is the
deliverable, feeding the follow-on chunks.

Order: I5 first (one day; gives every row of the table honest numbers),
then I1 (cheapest, biggest claim), then I2 (biggest fetch), then I3 (the
digitization gate), then I4 (needs the owner's key + channel pick). Each
item: probe → definitive answer → owner decision → build chunk if
ACHIEVABLE / PARTIAL (named from the result) or the ceiling stands
documented if NOT.

## Decisions (owner — all in, 2026-12-23)

1. In-app first-run onboarding as the primary choice point? → **yes**
2. `zstandard` pip package for in-app bundle download? → **yes**
3. Bundle contents = dataset only, user state stays out? → **yes, as now**
4. Non-git users: release ZIP enough, or packaged installer? → **both**
   — release ZIP AND installers: Windows .exe, Mac .dmg, Linux
   .AppImage (split to chunk A2)
5. Choice B: full pick-your-sources, or curated fast starter set? →
   **both** — starter packs AND full picker; picker marks a chosen
   starter's sources as done (pre-checked)

## State snapshot

- Server running :8321; DB 25 sources, 13,082,836 records.
- main up to the #19 fixes (2026-12-26): #15 WebView2
  deep-dive (all-view detection + '/silent /install'), #16 no-console
  silent-death fixes (--server reuse/LAN-fallback/DB-lock message +
  server note file + error MessageBox), #17 prebuilt reachability probe
  + honest progress (bytes, not %), #18 pieces.json retagged
  2026-12-23 → data-2026-12-23 (the real data release; the 25 pieces
  are confirmed ON it — 25/25 names + exact sizes + a sha256 spot
  check — so nothing needed uploading; the earlier "pieces never
  uploaded" claim was wrong and is corrected in NOTES #18), A2.2
  graceful Stop from the web UI (0508e23), #19 winreg.KEY_WOW64REG→
  KEY_WOW64_32KEY (the owner's canopener-error.log named it: window
  mode crashed at the #15 runtime probe on every launch) +
  Sources-screen smarts (per-source install_method; Start skips
  already-installed sources instead of re-downloading; installed-method
  chip highlight in the theme green, not gold; refresh mid-download
  re-attaches the progress bar). Internal docs untracked (purge list,
  chunk H).
- Fresh bundle built + verified (see chunk 0); old 00:03 build replaced.
  Upload landed + verified on release page (both assets, exact sizes).
  6.9 GB uncompressed copy stays on disk (owner decision: do not delete).
- Chunk 0 done; decisions 1–5 in; chunk A DONE (owner-approved
  2026-12-24: launcher/install + first-run screen).
- Chunk A2 IN PROGRESS (2026-12-25): all five build jobs green + a
  release is published, BUT it is STALE — the tag app-2026-12-25 points
  at 8b4286b (pre-fixes), so the published Windows .exe is broken
  (corrupt 94 KB bootstrapper in {tmp} = the 1392 bug). All fixes are
  on main now: be105cc (bootstrapper in {app} + release
  delete/recreate), fb18497 (dead fwlink → 2124703), 5107b78/a914fc1/
  bc6fafb (the three [Code] compile fixes), 5090022 (recursesubdirs —
  the _internal tree bundling bug), and the #15 deep-dive fixes
  (all-view WebView2 detection + documented '/silent /install'; the
  0x80040c01 was a known bootstrapper failure — incorrect parameters
   + a registry view we never checked), and the #16 fixes (2026-12-26,
   after the owner's "--server asked once for network perms, but
   nothing stays running": the exe is console=False so all of this was
   invisible — DB-lock, stale-LAN-IP and taken-port deaths now fail
   loud and actionable; failures surface via a MessageBox + the log at
   %LOCALAPPDATA%\CanOpener\canopener-error.log). Next: a fresh
   workflow_dispatch run from current main to republish, then certify
   mac + windows as-installed (see A2.1); if the window still fails on
   the owner's box, the error log names the cause. Linux partially
   verified headless on aarch64 here (boot/health/onboarding/statics/
   fresh-DB all pass). Release gate: mac + windows certified → go public.
- Lettering reworked 2026-12-25 (docs-only, nothing relevant to in-flight
  A2 touched): F = entity evidence (new, READY), G = licensing pass
  (owner-deferred 2026-12-24, must land before H), H = Closeout. Letters
  match real order.
- Chunk I added 2026-12-25 (owner request): data scale/depth gap broken into
  five investigations (I1 elections participants, I2 CRTC corpus, I3
  StatsCan time series, I4 YouTube, I5 breadth audit). Investigation-only,
  READY, starts after A2. Gap table in the chunk is measured against
  data/canopener.duckdb (2026-12-25).
- verify_live PASSED (grants 87/87, travel 68/71, contracts 90/94,
  ATIP 89/89; all missing CONFIRMED).
- watchlist: 4 watches, 5,232 hits.
