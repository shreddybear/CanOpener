# Known issues

Things we know are not fully right or not finished, that are not being fixed
right now. Each says what it is, how big it is, and what would close it.

## contracts_pd — "department figures disagree" (23,263 records)

The contracts_pd fold stores two candidate figures on every folded record:
`(a)` the latest reported `contract_value` and `(b)` `original_value +
SUM(amendment_value)`. On 23,263 records (`extra.department_figures_disagree =
true`) the two differ by more than $1. The fold uses `(b)` when the contract has
its original Contract row (`instrument_type C`) and `(a)` when it has only
Amendment rows — that resolves the known chains to the portal figure (chain 7
-> a, chain 8 -> b) — but for the rest the data alone can't say which figure the
portal shows, so the amount may be off.

- **National Defence procurement ids can't be checked on the portal.** Defense
  contracts are not on the public contracts portal we can reach, so the National
  Defence records among these (and in the 10 "for Claude to verify") can't be
  verified, so we can't confirm which figure is the portal's.
- **Example — `W8472-075091/001/FX` (National Defence):** (a) $1,383,542,709 vs
  (b) $691,127,209, so (a) is about 2x (b). Big early amounts (the 2010 and 2018
  jumps) were never published as amendments, so (b) understates the total and the
  true figure is unknown without the portal.

## Known upcoming work (roadmap, not bugs)

- Report redesign coming.
- Highlighter coming.
- Layout redesign coming.
- Sources still "unverified" after B0.4: to be listed here (see B7).
