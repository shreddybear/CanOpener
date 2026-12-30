# Contributing

CanOpener is MIT-licensed: do whatever you want with it. If you want to
contribute back, here's how it works.

## The one rule that isn't a rule

No CLA, no paperwork, no account requirements. By opening a pull request you
license your contribution under MIT — the same license as everything else —
and that's the entire obligation. The grant, like the rest of the project,
is **perpetual, irrevocable, worldwide and royalty-free**: what you contribute
stays free forever, and the project never requires you to sign anything.

AI-assisted contributions are fine. So are human ones. Everything is
reviewed by a human before it merges; that's the whole quality gate.

## Getting running

```bash
./launch/install.sh     # macOS / Linux        (launch/install.bat on Windows)
. .venv/bin/activate    # .venv\Scripts\activate on Windows
python app.py           # opens the app window
```

There is no test suite yet; the project has been verified end-to-end with
live API checks (search, live fetch, retention, groups, entities, scheduled
runs). If your change touches search or retention, exercise it through the
app and say what you ran in the PR.

## What counts as a good PR

- **One thing, small.** A bug fix or a feature, not a bundle.
- **No silent provenance changes.** The provenance fields
  (`source_id`, `source_ref`, `source_url`, `mirror_url`, `snapshot_at`,
  `fetch_method`, `capture_date`) are the project's core promise: every
  record must still be traceable to its official source.
- **No silent data-source changes.** Swapping where a source is fetched
  from (or changing its semantics) is a discussion first, PR second —
  it changes what the data *means*.
- **New data sources** get: a connector module in `connectors/`, a setup
  manifest entry in `core/setup.py`, and a provenance note. Prefer official
  `.gc.ca` / `elections.ca` / Library of Parliament endpoints. A step-by-step
  walkthrough is in `docs/adding-a-source.md` (the travel connector is the
  template); pull requests are welcome.
- **The app never uploads user data.** Live search queries go to the
  official government portals and nowhere else; that boundary is
  load-bearing. Don't break it.
- UI changes: plain HTML/JS/CSS in `app/static/`, no build step, no
  dependencies, fully offline.

## Where to start

- Small wins that matter: a real test suite, better error messages in the
  console, the flat-favicon variant, PyInstaller packaging.

## How this project is made

An AI coding agent (OpenCode) runs the build on a local machine;
every change is reviewed before it merges. See the README's "How this
was made" section.
