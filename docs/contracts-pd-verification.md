# contracts_pd chains for verification

Ten multi-row procurement chains from the proactive-disclosure contracts source
(`data/sources/contracts_pd/contracts.csv`, 1,336,147 rows, 99 departments),
picked 2026-12-29 for check-by-check verification against the official
proactive-disclosure portal (open.canada.ca dataset d8f85d91, per-department
contract records). A chain is one (department, procurement_id, vendor) group
with more than one disclosed row. Rows are in the order the fold uses to pick
the latest row: fiscal start year then quarter parsed from the
reporting_period column (e.g. 2021-2022-Q1 = 2021, Q1); a row without a
usable reporting_period falls back to its reference number
(C-YYYY-YYYY-QN-NNNN), then its contract date. (Earlier versions of the
app ordered by the reference number, which picked the wrong row when a
reference was mistyped or out of period order.)

For each chain, check on the portal:
1. how many distinct real contracts the rows represent (one contract re-disclosed
   per amendment, or several contracts that share a procurement id);
2. the current total value of the contract(s);
3. whether the procurement id is really shared with the other departments /
   vendors listed under `shared_with`.

Per-row fields: reference_number, contract_date, contract_value (the value
disclosed in that row), amendment_value (the delta disclosed in that row, blank
when the department left it empty), original_value (the value first disclosed,
blank when the department left it empty).

## Key measurement: department + procurement_id + vendor

Keying the rows on (owner_org, procurement_id, vendor_name); 430 rows carry a
placeholder procurement id (NULL / Acquisition Card / ######## / 0 / 1 /
N/A / NA) and are excluded from both counts ('NULL' alone spans 79 vendors in
two departments; 'Acquisition Card' 34 vendors in one):

- 122,741 groups hold more than one row (322,741 rows; 200,000 surplus).
  Size: 83,894 groups of 2; 34,290 of 3-5; 4,055 of 6-10; 502 of 11-50.
- 23,569 procurement ids are still shared: they appear under more than one
  (department, vendor) group (74,460 rows involved):
  - 1,683 shared across departments with the same vendor;
  - 15,236 shared across vendors within one department;
  - 6,654 shared across both departments and vendors.
  (21,886 of them are still shared across vendors — adding the department to
  the key does not change vendor-sharing; the earlier procurement_id+vendor
  measurement counted 21,922, the difference being placeholder-id rows.)

The 10 chains: a mix of sizes (from 2 rows up to a 46-row and a 48-row
chain); four of them carry a procurement id also disclosed by other
departments or by other (variant-spelled) vendors.

## Chains

### 1. casdo-ocena — P2100001 — OpenConcept Consulting Inc.

- department: Accessibility Standards Canada | Normes d’accessibilité Canada
- rows: 2
- cumulative walk (value = previous value + amendment, in quarter order):
  1/1
- self-contained (value = original + amendment on the same row):
  1/2
- same procurement id also disclosed by: acoa-apeca | Anthony Macauley Associates (1 row); cics-scic | Pixelera Inc. (1 row); ijc-cmi | MOWER (1 row); oag-bvg | ERNST & YOUNG LLP (1 row); prairiescan | Lionbridge Ltd. (1 row); wage | Excel Human Resources Inc. (1 row); wd-deo | Lionbridge Ltd. (1 row)

| reference_number | contract_date | contract_value | amendment_value | original_value |
|---|---|---|---|---|
| C-2020-2021-Q1-00003 | 2020-06-26 | 40000.0 | (blank) | 40000.0 |
| C-2020-2021-Q3-00001 | 2020-06-26 | 60000 | 20000 | 40000 |

### 2. atssc-scdata — 4001592 — PRICEWATERHOUSE COOPERS LLP

- department: Administrative Tribunals Support Service of Canada | Service canadien d'appui aux tribunaux administratifs
- rows: 2
- cumulative walk (value = previous value + amendment, in quarter order):
  1/1
- self-contained (value = original + amendment on the same row):
  2/2

| reference_number | contract_date | contract_value | amendment_value | original_value |
|---|---|---|---|---|
| C-2017-2018-Q4-00012 | 2018-03-14 | 11243.5 | 0.0 | 11243.5 |
| C-2018-2019-Q4-00003 | 2018-03-14 | 22711.87 | 11468.37 | 11243.5 |

### 3. aafc-aac — 20160419A — DOYLETECH CORPORATION

- department: Agriculture and Agri-Food Canada | Agriculture et Agroalimentaire Canada
- rows: 3
- cumulative walk (value = previous value + amendment, in quarter order):
  2/2
- self-contained (value = original + amendment on the same row):
  2/3

| reference_number | contract_date | contract_value | amendment_value | original_value |
|---|---|---|---|---|
| C-2015-2016-Q4-01000 | 2016-01-26 | 135135 | 0 | 135135 |
| C-2017-2018-Q3-00027 | 2016-01-26 | 167013.0 | 31878.0 | 135135.0 |
| C-2018-2019-Q4-00006 | 2016-01-26 | 215313.0 | 48300.0 | 135135.0 |

### 4. acoa-apeca — CP24070 — A.V. Bruce & Associates Inc.

- department: Atlantic Canada Opportunities Agency | Agence de promotion économique du Canada atlantique
- rows: 4
- cumulative walk (value = previous value + amendment, in quarter order):
  2/3
- self-contained (value = original + amendment on the same row):
  0/4

| reference_number | contract_date | contract_value | amendment_value | original_value |
|---|---|---|---|---|
| C-2017-2018-Q1-00003 | 2014-06-17 | 272400.0 | 69000.0 | 67800.0 |
| C-2018-2019-Q1-000001 | 2014-06-17 | 283900.0 | 11500.0 | 67800.0 |
| C-2018-2020-Q3-00021 | 2014-06-17 | 303900.0 | 20000.0 | 67800.0 |
| C-2019-2020-Q2-00013 | 2014-07-01 | 335650.0 | 23000.0 | 67800.0 |

### 5. cbsa-asfc — 2017001195 — STRATEGIC RELATIONSHIPS SOLUTIONS INC.

- department: Canada Border Services Agency | Agence des services frontaliers du Canada
- rows: 4
- cumulative walk (value = previous value + amendment, in quarter order):
  1/3
- self-contained (value = original + amendment on the same row):
  2/4
- same procurement id also disclosed by: cbsa-asfc | Strategic Relationships Solutions I (1 row)

| reference_number | contract_date | contract_value | amendment_value | original_value |
|---|---|---|---|---|
| C-2016-2017-Q3-00076 | 2016-10-04 | 230520.0 | 0.0 | 230520.0 |
| C-2017-2018-Q3-00465 | 2016-10-04 | 344944.38 | 114424.37 | 230520.01 |
| C-2018-2019-Q1-00142 | 2016-10-04 | 486906.0 | 141961.9 | 230520.0 |
| C-2018-2019-Q2-00185 | 2016-10-04 | 619263.0 | 132356.9 | 230520.0 |

### 6. ced-dec — 9K001-S16-0121-C — IPSG TECHNOLOGY INC (IPSG)

- department: Canada Economic Development for Quebec Regions | Développement économique Canada pour les régions du Québec
- rows: 4
- cumulative walk (value = previous value + amendment, in quarter order):
  3/3
- self-contained (value = original + amendment on the same row):
  1/4

| reference_number | contract_date | contract_value | amendment_value | original_value |
|---|---|---|---|---|
| C-2016-2017-Q2-00007 | 2016-07-08 | 75000.0 | (blank) | (blank) |
| C-2017-2018-Q1-00011 | 2016-07-08 | 120990.0 | 45990.0 | 75000.0 |
| C-2018-2019-Q1-00011 | 2016-07-08 | 166980.0 | 45990.0 | 75000.0 |
| C-2019-2020-Q1-00009 | 2016-07-08 | 189975.0 | 22995.0 | 75000.0 |

### 7. pwgsc-tpsgc — ED00212664 — POMERLEAU INC.

- department: Public Services and Procurement Canada | Services publics et Approvisionnement Canada
- rows: 46
- cumulative walk (value = previous value + amendment, in quarter order):
  28/45
- self-contained (value = original + amendment on the same row):
  2/46

| reference_number | contract_date | contract_value | amendment_value | original_value |
|---|---|---|---|---|
| C-2023-2024-Q2-01675 | 2023-08-28 | 93108345.85 | -4902217.7 | 98010563.55 |
| C-2023-2024-Q2-02273 | 2023-08-28 | 93108345.83 | -4902217.72 | 98010563.55 |
| C-2024-2025-Q3-01308 | 2023-08-28 | 101238883.2 | 8130537.37 | 98010563.55 |
| C-2024-2025-Q4-01560 | 2023-08-28 | 101275632.82 | 36749.62 | 98010563.55 |
| C-2025-2026-Q1-01805 | 2023-08-28 | 102041377.01 | 765744.19 | 98010563.55 |
| C-2025-2026-Q2-01995 | 2023-08-28 | 102196804.55 | 155427.54 | 98010563.55 |
| C-2025-2026-Q3-02272 | 2023-08-28 | 102235418.17 | 33269.33 | 98010563.55 |
| C-2025-2026-Q3-02273 | 2023-08-28 | 102259881.42 | 18212.3 | 98010563.55 |
| C-2025-2026-Q3-02274 | 2023-08-28 | 102316954.47 | 45057.86 | 98010563.55 |
| C-2025-2026-Q3-02275 | 2023-08-28 | 102334381.51 | 11723.75 | 98010563.55 |
| C-2025-2026-Q3-02276 | 2023-08-28 | 102397224.32 | 62842.81 | 98010563.55 |
| C-2025-2026-Q3-02277 | 2023-08-28 | 102411408.13 | 14183.81 | 98010563.55 |
| C-2025-2026-Q3-02278 | 2023-08-28 | 102444331.07 | 32922.94 | 98010563.55 |
| C-2025-2026-Q3-02279 | 2023-08-28 | 102457107.89 | 12776.82 | 98010563.55 |
| C-2025-2026-Q3-02280 | 2023-08-28 | 102633304.43 | 176196.54 | 98010563.55 |
| C-2025-2026-Q3-02281 | 2023-08-28 | 102692434.05 | 55598.49 | 98010563.55 |
| C-2025-2026-Q4-01937 | 2023-08-28 | 102749474.98 | 57040.93 | 98010563.55 |
| C-2025-2026-Q4-01938 | 2023-08-28 | 102763411.66 | 13936.68 | 98010563.55 |
| C-2025-2026-Q4-01939 | 2023-08-28 | 102751574.16 | -11837.5 | 98010563.55 |
| C-2025-2026-Q4-01940 | 2023-08-28 | 103037163.45 | 270547.64 | 98010563.55 |
| C-2025-2026-Q4-01941 | 2023-08-28 | 103777632.37 | 740468.92 | 98010563.55 |
| C-2025-2026-Q4-01942 | 2023-08-28 | 103794196.34 | 16563.97 | 98010563.55 |
| C-2025-2026-Q4-01943 | 2023-08-28 | 103805429.92 | 11233.58 | 98010563.55 |
| C-2025-2026-Q4-01944 | 2023-08-28 | 99753701.52 | -4055007.26 | 98010563.55 |
| C-2025-2026-Q4-01945 | 2023-08-28 | 99803872.63 | 50171.11 | 98010563.55 |
| C-2025-2026-Q4-01946 | 2023-08-28 | 99828846.4 | 22657.41 | 98010563.55 |
| C-2025-2026-Q4-01947 | 2023-08-28 | 99858045.54 | 29199.14 | 98010563.55 |
| C-2025-2026-Q4-01948 | 2023-08-28 | 99902114.15 | 44068.61 | 98010563.55 |
| C-2025-2026-Q4-01949 | 2023-08-28 | 99939607.02 | 37492.87 | 98010563.55 |
| C-2025-2026-Q4-01950 | 2023-08-28 | 99952765.9 | 13158.88 | 98010563.55 |
| C-2025-2026-Q4-01951 | 2023-08-28 | 100023862.79 | 71096.89 | 98010563.55 |
| C-2025-2026-Q4-01952 | 2023-08-28 | 100005269.33 | -18593.46 | 98010563.55 |
| C-2026-2027-Q1-02386 | 2023-08-28 | 100071871.49 | 59922.48 | 98010563.55 |
| C-2026-2027-Q1-02387 | 2023-08-28 | 100098390.81 | 26519.32 | 98010563.55 |
| C-2026-2027-Q1-02388 | 2023-08-28 | 100276790.63 | 179400.0 | 98010563.55 |
| C-2026-2027-Q1-02389 | 2023-08-28 | 100291446.19 | 14655.56 | 98010563.55 |
| C-2026-2027-Q1-02390 | 2023-08-28 | 100305148.95 | 10570.09 | 98010563.55 |
| C-2026-2027-Q1-02391 | 2023-08-28 | 100301224.25 | -11053.8 | 98010563.55 |
| C-2026-2027-Q1-02392 | 2023-08-28 | 100318534.83 | 17310.58 | 98010563.55 |
| C-2026-2027-Q1-02393 | 2023-08-28 | 100346647.01 | 19589.08 | 98010563.55 |
| C-2026-2027-Q2-02385 | 2023-08-28 | 100381828.5 | 29061.94 | 98010563.55 |
| C-2026-2027-Q2-02386 | 2023-08-28 | 100395660.72 | 13832.22 | 98010563.55 |
| C-2026-2027-Q2-02387 | 2023-08-28 | 100414289.42 | 18628.7 | 98010563.55 |
| C-2026-2027-Q2-02388 | 2023-08-28 | 100433399.54 | 19110.12 | 98010563.55 |
| C-2026-2027-Q2-02389 | 2023-08-28 | 100458420.88 | 17412.37 | 98010563.55 |
| C-2026-2027-Q2-02390 | 2023-08-28 | 100499389.67 | 33738.89 | 98010563.55 |

### 8. cra-arc — 2016002691 — Softchoice Corporation

- department: Canada Revenue Agency | Agence du revenu du Canada
- rows: 48
- cumulative walk (value = previous value + amendment, in quarter order):
  0/47
- self-contained (value = original + amendment on the same row):
  0/48

| reference_number | contract_date | contract_value | amendment_value | original_value |
|---|---|---|---|---|
| C-2015-2016-00589 | 2016-03-15 | 21712.95 | (blank) | 21712.95 |
| C-2015-2016-Q4-00589 | 2016-03-15 | 21712.95 | (blank) | 21712.95 |
| C-2017-2018-Q1-00059 | 2016-03-15 | 98578.01 | 21351.41 | 21712.95 |
| C-2017-2018-Q1-00060 | 2016-03-15 | 98578.01 | 55513.65 | 21712.95 |
| C-2017-2018-Q1-00061 | 2016-03-15 | 99289.91 | 237.3 | 21712.95 |
| C-2017-2018-Q2-00062 | 2016-03-15 | 100713.71 | 237.3 | 21712.95 |
| C-2017-2018-Q2-00063 | 2016-03-15 | 100476.41 | 1186.5 | 21712.95 |
| C-2017-2018-Q3-00083 | 2016-03-15 | 100951.01 | 237.3 | 21712.95 |
| C2017-2018-Q4-00177 | 2016-03-15 | 188238.51 | 1898.4 | 21712.95 |
| C2017-2018-Q4-00178 | 2016-03-15 | 188238.51 | 85389.1 | 21712.95 |
| C2018-2019-Q1-00029 | 2016-03-15 | 194174.05 | 948.96 | 21712.95 |
| C2018-2019-Q1-00030 | 2016-03-15 | 194174.05 | 474.48 | 21712.95 |
| C2018-2019-Q1-00031 | 2016-03-15 | 194174.05 | 1897.9 | 21712.95 |
| C2018-2019-Q1-00032 | 2016-03-15 | 194174.05 | 1423.43 | 21712.95 |
| C2018-2019-Q1-00033 | 2016-03-15 | 194174.05 | 474.48 | 21712.95 |
| C2018-2019-Q1-00034 | 2016-03-15 | 194174.05 | 474.48 | 21712.95 |
| C2018-2019-Q3-00308 | 2016-03-15 | 201908.65 | 482.51 | 21712.95 |
| C2018-2019-Q3-00309 | 2016-03-15 | 201908.65 | 241.81 | 21712.95 |
| C2018-2019-Q3-00310 | 2016-03-15 | 201908.65 | 241.26 | 21712.95 |
| C2018-2019-Q3-00311 | 2016-03-15 | 201908.65 | 482.51 | 21712.95 |
| C2018-2019-Q3-00312 | 2016-03-15 | 201908.65 | 241.26 | 21712.95 |
| C2018-2019-Q4-00332 | 2016-03-15 | 310911.86 | 1480.3 | 21712.95 |
| C2018-2019-Q4-00335 | 2016-03-15 | 310911.86 | 106796.3 | 21712.95 |
| C2018-2019-Q4-00337 | 2016-03-15 | 310911.86 | 482.52 | 21712.95 |
| C2019-2020-Q1-00169 | 2016-03-15 | 323901.33 | 429.21 | 21712.95 |
| C2019-2020-Q1-00170 | 2016-03-15 | 323901.33 | 367.13 | 21712.95 |
| C2019-2020-Q1-00171 | 2016-03-15 | 323901.33 | 1756.79 | 21712.95 |
| C2019-2020-Q1-00172 | 2016-03-15 | 323901.33 | 1354.75 | 21712.95 |
| C2019-2020-Q1-00173 | 2016-03-15 | 323901.33 | 4585.31 | 21712.95 |
| C2019-2020-Q1-00174 | 2016-03-15 | 323901.33 | 448.11 | 21712.95 |
| C2019-2020-Q1-00175 | 2016-03-15 | 323901.33 | 1297.62 | 21712.95 |
| C2019-2020-Q1-00176 | 2016-03-15 | 323901.33 | 458.53 | 21712.95 |
| C2019-2020-Q1-00177 | 2016-03-15 | 323901.33 | 439.2 | 21712.95 |
| C2019-2020-Q1-00178 | 2016-03-15 | 323901.33 | 994.4 | 21712.95 |
| C2019-2020-Q1-00179 | 2016-03-15 | 323901.33 | 485.9 | 21712.95 |
| C-2019-2020-Q2-00172 | 2016-03-15 | 325782.79 | 300.99 | 21712.95 |
| C-2019-2020-Q2-00173 | 2016-03-15 | 325782.79 | 327.33 | 21712.95 |
| C-2019-2020-Q2-00176 | 2016-03-15 | 325782.79 | 917.06 | 21712.95 |
| C-2019-2020-Q2-00178 | 2016-03-15 | 325782.79 | 336.08 | 21712.95 |
| C2019-2020-Q3-00216 | 2016-03-15 | 327823.82 | 300.99 | 21712.95 |
| C2019-2020-Q3-00217 | 2016-03-15 | 327823.82 | 287.27 | 21712.95 |
| C2019-2020-Q4-00286 | 2016-03-15 | 328788.03 | 731.88 | 21712.95 |
| C2019-2020-Q4-00287 | 2016-03-15 | 328788.03 | 141.72 | 21712.95 |
| C2019-2020-Q4-00289 | 2016-03-15 | 328788.03 | 101.23 | 21712.95 |
| C2019-2020-Q4-00290 | 2016-03-15 | 328788.03 | 293.24 | 21712.95 |
| C2019-2020-Q4-00291 | 2016-03-15 | 328788.03 | 820.21 | 21712.95 |
| C2019-2020-Q4-00292 | 2016-03-15 | 328788.03 | 275.81 | 21712.95 |
| C2019-2020-Q4-00293 | 2016-03-15 | 328788.03 | 130.23 | 21712.95 |

### 9. dnd-mdn — W5830-030002/006/CW — Trico Group

- department: National Defence | Défense nationale
- rows: 13
- cumulative walk (value = previous value + amendment, in quarter order):
  0/12
- self-contained (value = original + amendment on the same row):
  0/13
- same procurement id also disclosed by: dnd-mdn | Gordon Group (1 row); dnd-mdn | St-Joseph Print Group (1 row); dnd-mdn | TRI-CO GROUP (1 row); dnd-mdn | TRICO (2 rows); dnd-mdn | TRICO GROUP (5 rows); dnd-mdn | TRICO GROUP INC. (1 row); dnd-mdn | The Tri-Co Group Inc. (1 row); dnd-mdn | The Tri-co Group Inc. (1 row); dnd-mdn | Tri-Co Group (1 row); dnd-mdn | Trico (1 row); dnd-mdn | Trico Group - 6 (1 row)

| reference_number | contract_date | contract_value | amendment_value | original_value |
|---|---|---|---|---|
| C-2005-2006-Q2-01378 | 2005-08-30 | 21187.07 | (blank) | (blank) |
| C-2005-2006-Q3-01112 | 2005-11-10 | 24089.77 | (blank) | (blank) |
| C-2005-2006-Q3-02174 | 2005-12-19 | 107759.7 | (blank) | (blank) |
| C-2005-2006-Q4-00290 | 2006-02-07 | 22475.35 | (blank) | (blank) |
| C-2005-2006-Q4-00335 | 2006-02-10 | 26865.03 | (blank) | (blank) |
| C-2005-2006-Q4-00453 | 2006-02-23 | 14581.0 | (blank) | (blank) |
| C-2006-2007-Q3-00993 | 2006-11-14 | 59709.8 | (blank) | (blank) |
| C-2006-2007-Q4-00269 | 2007-02-05 | 23705.0 | (blank) | (blank) |
| C-2006-2007-Q4-00277 | 2007-02-06 | 16762.84 | (blank) | (blank) |
| C-2006-2007-Q4-00337 | 2007-02-14 | 17101.0 | (blank) | (blank) |
| C-2006-2007-Q4-00427 | 2007-02-23 | 48500.0 | (blank) | (blank) |
| C-2006-2007-Q4-00636 | 2007-03-16 | 11917.05 | (blank) | (blank) |
| C-2006-2007-Q4-00786 | 2007-03-27 | 15025.0 | (blank) | (blank) |

### 10. nbc-ccbn — P2400034 — PUBLIC SERVICES AND PROCUREMENT CANADA

- department: The National Battlefields Commission | Commission des champs de bataille nationaux
- rows: 5
- cumulative walk (value = previous value + amendment, in quarter order):
  2/4
- self-contained (value = original + amendment on the same row):
  2/5
- same procurement id also disclosed by: casdo-ocena | Canadian Association of the Deaf (1 row); iic-iac | WPP Group Canada Communications Limited (1 row); ijc-cmi | IAGLR (1 row); oag-bvg | PRICEWATERHOUSECOOPERS LLP (1 row); ocl-cal | TRM Technologies, Inc. (1 row); oic-ci | Donna Cona Inc. (1 row); pbc-clcc | BELL CANADA TELEPHONE (1 row)

| reference_number | contract_date | contract_value | amendment_value | original_value |
|---|---|---|---|---|
| C-2023-2024-Q1-00022 | 2023-05-23 | 332920.15 | 0 | 332920.15 |
| C-2023-2024-Q4-00004 | 2023-05-23 | 299244.13 | -33676.02 | 332920.15 |
| C-2024-2025-Q2-00004 | 2023-05-23 | 436736.15 | 145092.55 | 332920.15 |
| C-2024-2025-Q4-00002 | 2023-05-23 | 474456.4 | 37720.25 | 332920.15 |
| C-2025-2026-Q2-00002 | 2023-05-23 | 4861383.95 | 4389628.76 | 332920.15 |

