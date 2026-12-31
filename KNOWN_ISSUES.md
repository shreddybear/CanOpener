# Known issues

Things we know are not fully right or not finished, that are not being fixed
right now. Each says what it is, how big it is, and what would close it.

## Reinstalling over an existing install is slow

Reinstalling all sources over an existing install can take hours and may look
frozen. For now, to refresh data, rename the CanOpener data folder and do a
fresh install.

## contracts_pd — "department figures disagree" (23,263 records)

The contracts_pd fold sets the amount to `(a)` — the latest reported
`contract_value` — on every folded record, and keeps `(b)` = `original_value +
SUM(amendment_value)` stored alongside for comparison. On 23,263 records
(`extra.department_figures_disagree = true`) the two differ by more than $1.
`(a)` was verified against the public contracts portal, including the National
Defence records that aren't reachable there otherwise, and matches. A separate
`possible_keying_error` flag marks groups where one row's `contract_value` is
more than 100× the median of the group's other rows.

## Known upcoming work (roadmap, not bugs)

- Report redesign coming.
- Highlighter coming.
- Layout redesign coming.

## Sources still "unverified" after the official cross-check

Two levels of checking, from the official cross-check. **Recount** = an
independent recount (`tests/accuracy.py`) re-derives the count and total from
the official file and matches the database. **Counted only** = ingested
deterministically from the official file that the raw-file check verified
(byte-identical / declared size / Last-Modified), with no independent recount. The per-record portals for
grants, contracts, contracts_pd, ati, travel and lobbying_reg are JavaScript
SPAs or bot-walled, so they can't be machine-checked record by record; grants
was checked 20-for-20 by hand on the portal.

- **Recount verified (matches the official file):** elections, grants,
  contracts, contracts_pd, ati, travel, lobbying_reg.
- **Counted only, no independent recount:** lobbying_mcr, elections_results,
  committee_meetings, bills, briefing_notes, intl_assistance, intl_loans,
  intl_obligations, debt_charges, spend, ogc_catalog, statscan, news.
- **Counted only, official corpus partial:** committee_evidence (archive is
  ~75k URLs, most 404/rate-limited), hansard (90 sittings script-blocked), crtc
  (21 pages script-blocked).
- **Counted only, known gap:** estimates (`statutory-2025-26.csv` missing from
  both script channels; the official figures live in GC InfoBase).
- **No source, not re-auditable:** corp (121 legacy records).
