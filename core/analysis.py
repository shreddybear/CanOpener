"""Cross-reference & anomaly analysis over the federal record index.

These are the "the tool began to catch anomalies" capabilities — pure SQL over
the already-indexed elections + lobbying data (no new data):

  * lobbyist_donor_xref — people/companies that are BOTH election contributors
    and lobbyists (or lobbying clients). The "cross-reference between lobbyists
    and the people that have paid."
  * duplicate_donors — same postal code + same amount paid by several different
    names (coordination / shared-address patterns), plus one name across several
    postal codes.
  * anomalies — the contribution-limit check (below), plus identical-amount
    patterns across many distinct donors.

Contribution limits, point-in-time (verified against as-enacted text;
WORKLOG R2-11 carries the citations and the pending items):

  * 2004-2006 (s.405 before the 2007 replacement): ONE pot per calendar year
    = the party + its registered associations, nomination contestants and
    candidates combined ($5,000 / $5,100 / $5,200 — base verified, indexed
    figures secondary), plus per-election to an independent candidate, plus
    per leadership contest.
  * 2007-2014 (s.405(1) as replaced by S.C. 2006, c. 9, s.46): (a) per
    calendar year to the party; (a.1) per calendar year to that party's
    registered associations, nomination contestants and candidates combined;
    (b) per election to an independent candidate; (c) per leadership contest.
    Base $1,000 indexed per s.405.1 — $1,100 2007-2011 (cross-checked,
    secondary), $1,200 2012-2014 (2012-2013 pending primary confirmation;
    2014 corroborated by the $1,200 hard-coded in the 2014 Act's s.367(1)).
  * 2015+ (s.367(1) as re-enacted by S.C. 2014, c. 12, s.87(1)): (a) per
    calendar year to the party; (b) per calendar year to that party's
    registered associations, nomination contestants and candidates; (c) per
    election to an independent candidate; (d) per calendar year to the
    leadership contestants of a particular leadership contest. $1,500 plus
    $25 each January 1 (s.87(2) / s.367(1.1)); cross-checked against
    Elections Canada (2023 $1,700, 2026 $1,775).

Organizations: gifts to a party were always prohibited; 2004-2006
district-level org gifts were capped at $1,000 (s.404.1 wording not on
record here — marked pending); 2007+ org gifts are prohibited at any amount
(s.404(1), now s.363(1)).

Testamentary contributions ('... estate of ...' donors): exempt through
2014-12-18 (old s.405(2), unconditional testamentary dispositions); counted
against the limits from 2014-12-19 (new s.367(2)/(3): one calendar year,
the testator's lifetime contributions included, non-conforming bequests
read down). The data cannot tell a conditional bequest apart, so estate
rows from that date on are counted and labeled.

Own funds (s.405(4); 2015+ s.367(5)-(7)): a candidate's, nomination
contestant's or leadership contestant's contribution to their own
campaign does not count, up to the pot's cap — the owner's uniform
rule. The statute's sub-caps differ from the pot cap: 2007-2014 fixed
$1,000 each (s.405(4)(a)-(c), S.C. 2006, c. 9, s.46(3)); 2015+ $1,000
nomination / $5,000 candidate / $25,000 leadership (s.367(5)-(7),
S.C. 2014, c. 12). The uniform "up to the cap" rule is the agreed
simplification; the data cannot tell which kind of contestant a
recipient is. Detected as a donor name matching the recipient name;
excluded up to the pot's cap and labeled.

Report-total rows (no date and no contributor address) are not
contributions and are excluded; undated rows WITH an address are tested
against the highest cap in any year ($5,200) only. Pre-2004 rows are
excluded (no verified pre-2004 regime; the data holds 3 rows).

Donor identity is name + postal code (a name alone is not a person).
Findings are reported as POSSIBLE over-limit, never as violations.
"""
from __future__ import annotations

import duckdb

# contribution limits by calendar year (see module docstring for the
# point-in-time basis; "secondary" / "pending" flags are logged in WORKLOG)
_LIMITS_2004 = 5000.0   # base verified
_LIMITS_2005 = 5100.0   # indexed, secondary
_LIMITS_2006 = 5200.0   # indexed, secondary
_LIMITS_2007_2011 = 1100.0  # $1,000 base indexed, s.405.1; cross-checked (secondary)
_LIMITS_2012_2014 = 1200.0  # 2012-2013 pending primary confirmation; 2014 corroborated
_LIMITS_BASE_YEAR = 2015
_LIMITS_BASE = 1500.0
_LIMITS_STEP = 25.0
# highest individual limit in any year since 2000 — an undated contribution
# is over the limit in every year if it exceeds this
_LIMITS_UNDATED = 5200.0
# estate rows count from the day the 2014 Act's Part 18 came into force
_ESTATE_COUNTS_FROM = "2014-12-19"
# recipient values that mean "not a registered party" (s.405(1)(b) / s.367(1)(c))
_NOT_A_PARTY = ("Independent", "No Affiliation")


def _limit_rows(year_min: int = 2004, year_max: int = 2030) -> list[tuple[int, float]]:
    rows = [(2004, _LIMITS_2004), (2005, _LIMITS_2005), (2006, _LIMITS_2006)]
    rows += [(y, _LIMITS_2007_2011) for y in range(2007, 2012)]
    rows += [(y, _LIMITS_2012_2014) for y in range(2012, 2015)]
    rows += [(y, _LIMITS_BASE + _LIMITS_STEP * (y - _LIMITS_BASE_YEAR))
             for y in range(_LIMITS_BASE_YEAR, year_max + 1)]
    return [(y, lim) for y, lim in rows if year_min <= y <= year_max]


def lobbyist_donor_xref(con: duckdb.DuckDBPyConnection, limit: int = 50) -> list[dict]:
    """Entities that are both an election contributor and a lobbyist/client."""
    rows = con.execute(
        """
        WITH d AS (
          SELECT em.entity_norm, count(*) rec, coalesce(sum(r.amount), 0) total
          FROM entity_mentions em JOIN records r ON r.record_id = em.record_id
          WHERE r.source_id = 'elections' AND em.role IN ('contributor', 'contributor_organization')
          GROUP BY em.entity_norm
        ),
        l AS (
          SELECT em.entity_norm, count(*) rec
          FROM entity_mentions em JOIN records r ON r.record_id = em.record_id
          WHERE r.source_id IN ('lobbying_mcr', 'lobbying_reg')
          GROUP BY em.entity_norm
        )
        SELECT d.entity_norm, d.rec, d.total, l.rec
        FROM d JOIN l ON l.entity_norm = d.entity_norm
        ORDER BY d.total DESC
        LIMIT ?
        """,
        [limit],
    ).fetchall()
    return [
        {"name": r[0], "donor_records": r[1], "donor_total": float(r[2]), "lobbying_records": r[3]} for r in rows
    ]


def duplicate_donors(con: duckdb.DuckDBPyConnection, limit: int = 50) -> list[dict]:
    """Same postal code + same amount from several distinct names (coordination
    or a shared mailing address). Ordered by how many distinct names are involved."""
    rows = con.execute(
        """
        WITH c AS (
          SELECT json_extract_string(extra, '$.contributor_postal') postal,
                 json_extract_string(extra, '$.party') party,
                  amount, em.entity_norm donor
           FROM entity_mentions em JOIN records r ON r.record_id = em.record_id
           WHERE r.source_id = 'elections' AND em.role IN ('contributor', 'contributor_organization')
        )
        SELECT postal, party, amount, count(DISTINCT donor) names,
               string_agg(DISTINCT donor, ', ') donors
        FROM c
        WHERE postal IS NOT NULL AND postal <> ''
        GROUP BY postal, party, amount
        HAVING count(DISTINCT donor) >= 2
        ORDER BY names DESC, amount DESC
        LIMIT ?
        """,
        [limit],
    ).fetchall()
    return [
        {
            "postal": r[0], "party": r[1], "amount": float(r[2]),
            "distinct_names": r[3], "donors": (r[4] or "")[:400],
        }
        for r in rows
    ]


def name_variant_donors(con: duckdb.DuckDBPyConnection, limit: int = 50) -> list[dict]:
    """One contributor name paid from several different postal codes (same person,
    multiple addresses) — a duplicate-donor signal."""
    rows = con.execute(
        """
        WITH c AS (
          SELECT em.entity_norm donor, json_extract_string(extra, '$.contributor_postal') postal
          FROM entity_mentions em JOIN records r ON r.record_id = em.record_id
          WHERE r.source_id = 'elections' AND em.role IN ('contributor', 'contributor_organization')
        )
        SELECT donor, count(DISTINCT postal) postals, string_agg(DISTINCT postal, ', ') postal_list,
               count(*) payments
        FROM c
        WHERE postal IS NOT NULL AND postal <> ''
        GROUP BY donor
        HAVING count(DISTINCT postal) >= 2
        ORDER BY postals DESC
        LIMIT ?
        """,
        [limit],
    ).fetchall()
    return [
        {"name": r[0], "distinct_postals": r[1], "postals": (r[2] or "")[:200], "payments": r[3]} for r in rows
    ]


def _not_bulk(donor_col: str) -> str:
    """Aggregate report rows ('Contributions of $200 or less' etc.) are not
    individual contributions — they never enter the limit test."""
    return (
        f"AND NOT ({donor_col} ILIKE 'contributions of %'"
        f" OR {donor_col} ILIKE '%ou moins%'"
        f" OR {donor_col} ILIKE 'z - bulk contributions%')"
    )


def anomalies(con: duckdb.DuckDBPyConnection, limit: int = 50) -> dict:
    """Contribution-limit check: each donor's gifts are summed per pot
    (party / that party's riding-level recipients / independent candidate /
    leadership contest, per calendar year where the pot is yearly) and
    compared against that year's limit — see the module docstring for the
    point-in-time rules. Plus identical-amount patterns.

    Findings are POSSIBLE over-limit, never violations: donor identity is
    name + postal code, own-funds gifts are only excluded up to the cap on a
    name match, and estate rows count from 2014-12-19 on a best-effort
    basis (the data cannot see bequest conditions)."""
    pot_ctes = f"""
        WITH base AS (
          SELECT r.record_id, r.amount, r.record_date,
                  date_part('year', r.record_date)::INT AS year,
                  COALESCE(json_extract_string(r.extra, '$.party'), '') party,
                  COALESCE(json_extract_string(r.extra, '$.electoral_district'), '') district,
                  COALESCE(json_extract_string(r.extra, '$.electoral_event'), '') event,
                   COALESCE(json_extract_string(r.extra, '$.leadership_contestants[0]'), '') contest,
                  COALESCE(json_extract_string(r.extra, '$.contributor_postal'), '') postal,
                  ec.entity_norm donor, ec.entity_raw donor_raw,
                  er.entity_norm recip_norm
          FROM records r
          JOIN entity_mentions ec ON ec.record_id = r.record_id AND ec.role = 'contributor'
          LEFT JOIN entity_mentions er ON er.record_id = r.record_id AND er.role = 'recipient'
          WHERE r.source_id = 'elections'
            AND r.record_date IS NOT NULL
            AND r.record_date >= DATE '2004-01-01'
             {_not_bulk('ec.entity_norm')}
          ),
          base2 AS (
            -- a leadership contribution is reported once per contestant of the
            -- same contest (one form, one gift); count the physical gift once,
            -- not once per contestant — s.367(1)(d) caps the contest, not each
            -- contestant separately
            SELECT record_id, amount, record_date, year, party, district, event,
                   contest, postal, donor, donor_raw, recip_norm
            FROM (
              SELECT b.*,
                     ROW_NUMBER() OVER (
                       PARTITION BY donor, postal, COALESCE(recip_norm, ''),
                                    record_date, amount
                       ORDER BY contest
                     ) AS rn
              FROM base b
            ) t
            WHERE contest = '' OR rn = 1
          ),
          rows_ AS (
            SELECT b.*,
                   CASE WHEN b.contest <> '' THEN 'leadership'
                       WHEN b.party IN {_NOT_A_PARTY!r} THEN 'independent'
                       WHEN b.district <> '' THEN 'district'
                       ELSE 'party' END AS pot,
                  CASE WHEN b.year <= 2006 THEN '2004-2006'
                       WHEN b.year <= 2014 THEN '2007-2014'
                       ELSE '2015+' END AS regime,
                  CASE WHEN b.donor = b.recip_norm THEN b.amount ELSE 0.0 END AS own_amount,
                  CASE WHEN b.donor ILIKE '%estate of %' THEN b.amount ELSE 0.0 END AS estate_amount,
                  CASE WHEN b.year = 2004 THEN {_LIMITS_2004}
                       WHEN b.year = 2005 THEN {_LIMITS_2005}
                       WHEN b.year = 2006 THEN {_LIMITS_2006}
                       WHEN b.year <= 2011 THEN {_LIMITS_2007_2011}
                       WHEN b.year <= 2014 THEN {_LIMITS_2012_2014}
                        ELSE {_LIMITS_BASE} + {_LIMITS_STEP} * (b.year - {_LIMITS_BASE_YEAR}) END AS cap_year
            FROM base2 b
            -- testamentary gifts count only from the 2014 Act's Part 18 in-force date
           WHERE NOT (b.donor ILIKE '%estate of %' AND b.record_date < DATE '{_ESTATE_COUNTS_FROM}')
        ),
        -- one pot per donor: party and riding-level merge only under the
        -- 2004-2006 single-pot regime; independent is per election;
        -- leadership per contest, per calendar year from 2015 (s.367(1)(d)) —
        -- the contest is keyed by party+year, since the data reports each
        -- contestant of the same contest as separate rows
        keyed AS (
            SELECT r0.*,
                   CASE
                    WHEN pot IN ('party', 'district') THEN
                      'pd|' || donor || '|' || postal || '|' || party || '|' || year
                      || CASE WHEN year >= 2007 THEN '|' || pot ELSE '' END
                    WHEN pot = 'independent' THEN
                      'in|' || donor || '|' || postal || '|' || COALESCE(recip_norm, '') || '|' || event
                    WHEN pot = 'leadership' AND year <= 2014 THEN
                      'ld|' || donor || '|' || postal || '|' || party
                    ELSE
                      'ld|' || donor || '|' || postal || '|' || party || '|' || year
                  END AS pot_key
            FROM rows_ r0
        ),
        grouped AS (
            SELECT pot_key,
                   MAX(pot) pot, MAX(donor) donor, MAX(donor_raw) donor_raw, MAX(postal) postal,
                   MAX(party) party, MAX(event) event, MAX(contest) contest,
                   MAX(regime) regime,
                   MIN(year) year_min, MAX(year) year_max,
                   MAX(cap_year) cap,
                   SUM(amount) total,
                   SUM(own_amount) own_total,
                   SUM(estate_amount) estate_total,
                   count(*) gifts
            FROM keyed
            GROUP BY pot_key
        ),
        findings AS (
            SELECT g.*,
                   LEAST(own_total, cap) own_excluded,
                   GREATEST(total - LEAST(own_total, cap), 0) countable
            FROM grouped g
        )
    """
    over = con.execute(
        pot_ctes + """
        SELECT pot_key, donor, donor_raw, postal, pot, party, contest, event, regime,
               year_min, year_max, cap, total, countable, own_excluded, estate_total, gifts
        FROM findings
        WHERE countable > cap
        ORDER BY (countable - cap) DESC
        LIMIT ?
        """,
        [limit],
    ).fetchall()
    # the source records behind each flagged pot, so the UI can show them beside
    # the finding (B3): date + amount of every counted contribution
    recs = con.execute(
        pot_ctes + """
        , flagged AS (
            SELECT pot_key FROM findings WHERE countable > cap
            ORDER BY (countable - cap) DESC LIMIT ?
        )
        SELECT k.pot_key, k.record_date, k.amount
        FROM keyed k JOIN flagged f ON f.pot_key = k.pot_key
        ORDER BY f.pot_key, k.record_date
        """,
        [limit],
    ).fetchall()
    rec_by_pot: dict = {}
    for pot_key, rdate, ramt in recs:
        rec_by_pot.setdefault(pot_key, []).append({"date": str(rdate)[:10], "amount": float(ramt)})

    possible = []
    for r in over:
        (pot_key, donor, donor_raw, postal, pot, party, contest, event, regime,
         year_min, year_max, cap, total, countable, own_excluded, estate_total, gifts) = r
        years = str(year_min) if year_min == year_max else f"{year_min}–{year_max}"
        # 2004-2006: party and riding-level are ONE pot (the old s.405(1))
        pot_disp = "combined" if (regime == "2004-2006" and pot in ("party", "district")) else pot
        labels = []
        if estate_total and estate_total > 0:
            labels.append(f"includes testamentary gifts, counted (s.367(2)): ${estate_total:,.2f}")
        if own_excluded and own_excluded > 0:
            cite = {"2004-2006": "s.405(4)",
                    "2007-2014": "s.405(4)(a)-(c), as amended 2006",
                    "2015+": "s.367(5)-(7)"}.get(regime, "s.405(4)")
            labels.append(f"own-funds gifts excluded up to the cap ({cite}): ${own_excluded:,.2f}")
        if regime == "2007-2014" and year_min <= 2013 and year_max >= 2012:
            labels.append("cap for the year(s) pending primary confirmation")
        if regime == "2004-2006" and year_min >= 2005:
            labels.append("indexed cap, secondary source")
        if pot in ("independent", "leadership") and year_min != year_max:
            labels.append(f"cap = the highest of the years spanned ({years})")
        possible.append(
            {
                "flag_id": "over|" + pot_key,
                "donor": donor, "donor_raw": donor_raw, "postal": postal or None,
                "pot": pot_disp, "party": party or None,
                "contest": (party if pot == "leadership" else contest) or None,
                "election": event or None,
                "regime": regime, "years": years,
                "cap": float(cap), "counted": float(countable),
                "total_gifts": float(total), "over_by": float(countable - cap),
                "gifts": int(gifts), "labels": labels,
                "records": rec_by_pot.get(pot_key, [])[:50],
            }
        )

    # organizational gifts: prohibited 2007+ at any amount; 2004-2006 party
    # gifts prohibited, district-level capped at $1,000 (wording pending)
    org = con.execute(
        f"""
        SELECT ec.entity_norm AS donor, ec.entity_raw AS donor_raw,
               COALESCE(json_extract_string(r.extra, '$.contributor_postal'), '') AS postal,
               COALESCE(json_extract_string(r.extra, '$.party'), '') AS party,
               CASE WHEN json_extract_string(r.extra, '$.electoral_district') IS NULL
                     OR json_extract_string(r.extra, '$.electoral_district') = ''
                     THEN '' ELSE 'district' END AS district,
               COALESCE(json_extract_string(r.extra, '$.electoral_event'), '') AS event,
               date_part('year', r.record_date)::INT AS year,
               r.amount
        FROM records r
        JOIN entity_mentions ec ON ec.record_id = r.record_id AND ec.role = 'contributor_organization'
        WHERE r.source_id = 'elections' AND r.record_date IS NOT NULL
          AND r.record_date >= DATE '2004-01-01'
          {_not_bulk('ec.entity_norm')}
        """
    ).fetchall()
    org_bans = []
    post_2007: dict[tuple, dict] = {}
    org_2004_2006_district: dict[tuple, dict] = {}
    org_2004_2006_indep: dict[tuple, dict] = {}
    for donor, donor_raw, postal, party, district, event, year, amount in org:
        amount = float(amount)
        if year >= 2007:
            e = post_2007.setdefault(
                (donor, postal),
                {"donor": donor, "donor_raw": donor_raw, "postal": postal or None,
                 "total": 0.0, "gifts": 0, "year_min": year, "year_max": year,
                 "parties": set()},
            )
            e["total"] += amount
            e["gifts"] += 1
            e["year_min"] = min(e["year_min"], year)
            e["year_max"] = max(e["year_max"], year)
            if party:
                e["parties"].add(party)
        elif party in _NOT_A_PARTY:
            # old s.404.1 allowed $1,000 to an independent candidate per
            # election period (2006 Act summary, c2_2007.txt:64; wording
            # pending — the section was repealed without re-printing)
            e = org_2004_2006_indep.setdefault(
                (donor, postal, event),
                {"donor": donor, "donor_raw": donor_raw, "postal": postal or None,
                 "election": event or None, "year": year, "total": 0.0, "gifts": 0},
            )
            e["total"] += amount
            e["gifts"] += 1
            e["year"] = min(e["year"], year)
        elif district == "":
            org_bans.append(
                {"donor": donor, "donor_raw": donor_raw, "postal": postal or None,
                 "party": party or None, "year": year, "amount": float(amount),
                 "labels": ["prohibited: organizations may not contribute to a party (2004–2006)"]}
            )
        else:
            e = org_2004_2006_district.setdefault(
                (donor, postal, party, year),
                {"donor": donor, "donor_raw": donor_raw, "postal": postal or None,
                 "party": party or None, "year": year, "total": 0.0, "gifts": 0},
            )
            e["total"] += amount
            e["gifts"] += 1
    for e in post_2007.values():
        e["parties"] = sorted(e["parties"])
        e["total"] = float(e["total"])
        ymin, ymax = e.pop("year_min"), e.pop("year_max")
        e["years"] = str(ymin) if ymin == ymax else f"{ymin}–{ymax}"
        e["labels"] = ["prohibited at any amount since 2007 (s.404(1), now s.363(1))"]
        org_bans.append(e)
    for e in org_2004_2006_district.values():
        if e["total"] > 1000.0:
            e["total"] = float(e["total"])
            e["labels"] = ["district-level organization cap $1,000/yr (s.404.1 wording pending)"]
            org_bans.append(e)
    for e in org_2004_2006_indep.values():
        if e["total"] > 1000.0:
            e["total"] = float(e["total"])
            e["labels"] = ["independent-candidate organization cap $1,000/election (old s.404.1, wording pending)"]
            org_bans.append(e)
    org_bans.sort(key=lambda e: e.get("total", e.get("amount", 0.0)), reverse=True)

    # undated rows with an address: no year, so no pot — tested against the
    # highest cap in any year, like the old per-gift check
    undated = con.execute(
        f"""
        SELECT ec.entity_norm AS donor, ec.entity_raw AS donor_raw,
               json_extract_string(r.extra, '$.contributor_postal') AS postal,
               json_extract_string(r.extra, '$.party') AS party, r.amount
        FROM records r
        JOIN entity_mentions ec ON ec.record_id = r.record_id AND ec.role = 'contributor'
        WHERE r.source_id = 'elections'
          AND r.record_date IS NULL
          AND COALESCE(json_extract_string(r.extra, '$.contributor_postal'), '') <> ''
          AND r.amount > {_LIMITS_UNDATED}
          AND ec.entity_norm NOT ILIKE '%estate of %'
          {_not_bulk('ec.entity_norm')}
        ORDER BY r.amount DESC
        LIMIT ?
        """,
        [limit],
    ).fetchall()
    undated = [
        {"donor": r[0], "donor_raw": r[1], "postal": r[2], "party": r[3],
         "amount": float(r[4]),
         "labels": [f"undated — tested against the highest cap in any year (${_LIMITS_UNDATED:,.0f})"]}
        for r in undated
    ]

    # testamentary gifts excluded as exempt (through 2014-12-18)
    est = con.execute(
        f"""
        SELECT count(*), COALESCE(sum(r.amount), 0)
        FROM records r
        JOIN entity_mentions ec ON ec.record_id = r.record_id AND ec.role = 'contributor'
        WHERE r.source_id = 'elections'
          AND r.record_date IS NOT NULL
          AND r.record_date >= DATE '2004-01-01'
          AND r.record_date < DATE '{_ESTATE_COUNTS_FROM}'
          AND ec.entity_norm ILIKE '%estate of %'
          {_not_bulk('ec.entity_norm')}
        """
    ).fetchone()

    # identical unusual amounts across many distinct donors (coordination pattern)
    patt = con.execute(
        """
        WITH c AS (
          SELECT amount, em.entity_norm donor
          FROM entity_mentions em JOIN records r ON r.record_id = em.record_id
          WHERE r.source_id = 'elections' AND em.role IN ('contributor', 'contributor_organization')
        )
        SELECT amount, count(DISTINCT donor) donors, count(*) payments
        FROM c
        GROUP BY amount
        HAVING count(DISTINCT donor) >= 5
        ORDER BY (amount NOT IN (1, 5, 10, 25, 50, 100, 250, 500, 1000, 1100,
                                 1200, 1500, 1750, 5000, 5100, 5200)) DESC, donors DESC
        LIMIT ?
        """,
        [limit],
    ).fetchall()
    patterns = [
        {"amount": float(r[0]), "distinct_donors": r[1], "payments": r[2]} for r in patt
    ]

    return {
        "possible_over_limit": possible,
        "organization_bans": org_bans,
        "undated_over_max": undated,
        "identical_amount_patterns": patterns,
        "excluded_estate_pre2014": {"rows": int(est[0]), "total": float(est[1])},
        "notes": (
            "Findings are POSSIBLE over-limit, not violations: donor identity is "
            "name + postal code (same name, different address = different person); "
            "own-funds gifts are excluded up to the cap on a name match; estate "
            "gifts count only from 2014-12-19 (the data cannot see bequest "
            "conditions); pre-2004 rows and report-total rows are excluded."
        ),
    }
