# Known issues

Things we know are not fully right or not finished, that are not being fixed
right now. Each says what it is, how big it is, and what would close it.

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
- Sources still "unverified" after B0.4: to be listed here (see B7).
