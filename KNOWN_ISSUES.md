 # Known issues

Things we know are not fully right or not finished, that are not being fixed
right now. Each says what it is, how big it is, and what would close it.

## contracts_pd — fold being corrected, counts to be republished

The contracts fold is being corrected: it picked each contract's latest row by
the reference number instead of the reporting period, counted identically
repeated rows twice when summing amendments, and folded groups that may be
more than one contract (different vendors, or no original value with no
usable reporting period). After the correction the "figures disagree" and
"keying error" counts will be republished once the rebuilt data is re-checked
against the official file. Until then the record panel and the report show
the two figures (latest reported value, and original value plus amendments)
with their labels, without asserting that they disagree.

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
