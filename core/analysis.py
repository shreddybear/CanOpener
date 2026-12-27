"""Cross-reference & anomaly analysis over the federal record index.

These are the "the tool began to catch anomalies" capabilities — pure SQL over
the already-indexed elections + lobbying data (no new data):

  * lobbyist_donor_xref — people/companies that are BOTH election contributors
    and lobbyists (or lobbying clients). The "cross-reference between lobbyists
    and the people that have paid."
  * duplicate_donors — same postal code + same amount paid by several different
    names (coordination / shared-address patterns), plus one name across several
    postal codes.
  * anomalies — contributions over the applicable maximum for their calendar
    year, and identical-amount patterns across many distinct donors.

The per-year individual limits under the Canada Elections Act:
  * 2004-2006: CPI-indexed $5,000 base — $5,000 / $5,100 / $5,200 per the
    official Elections Canada limits tables;
  * 2007-2014: $1,000 base times the CPI inflation factor, rounded to the
    nearest $100 (s.405/405.1 as amended 2006) — $1,100 for 2007-2011,
    $1,200 for 2012-2014;
  * 2015 onward: $1,500 rising by $25 each January 1 (s.367(1)/(1.1)).
Organizational contributions had no "maximum": they were allowed up to
$1,000-$1,100 per party until 2006, then prohibited at any amount
(s.404(1) / s.363(1)) — so an organization-typed contribution is an
anomaly in itself, and there is no org limit to test against.
Report-total rows (no date, no contributor address) are not contributions
and are excluded from the over-limit test. So are testamentary
contributions ('... estate of ...' donor names) before 2015: the old
s.405(2) exempted unconditional testamentary dispositions from the
limits, and the 2014 reforms (now s.367(2)) count them against the
limit from 2015 on.

Donor reports cover both individual contributors (role 'contributor') and
organizational donors (role 'contributor_organization') — corporate and union
donors are in scope everywhere.
"""
from __future__ import annotations

import duckdb

# individual contribution limits by calendar year (see module docstring)
LIMITS_BY_YEAR = {
    2004: 5000.0, 2005: 5100.0, 2006: 5200.0,
    2007: 1100.0, 2008: 1100.0, 2009: 1100.0,
    2010: 1100.0, 2011: 1100.0, 2012: 1200.0,
    2013: 1200.0, 2014: 1200.0,
}
_LIMITS_BASE_YEAR = 2015
_LIMITS_BASE = 1500.0
_LIMITS_STEP = 25.0
# highest individual limit in any year since 2000 — a contribution with no
# date is over the limit in every year if it exceeds this
_LIMITS_UNDATED = 5200.0


def _limit_rows(year_min: int = 2004, year_max: int = 2030) -> list[tuple[int, float]]:
    rows = [(y, LIMITS_BY_YEAR[y]) for y in range(year_min, year_max + 1) if y in LIMITS_BY_YEAR]
    rows += [(y, _LIMITS_BASE + _LIMITS_STEP * (y - _LIMITS_BASE_YEAR))
             for y in range(_LIMITS_BASE_YEAR, year_max + 1)]
    return rows

# every donor role worth reporting: individuals + organizations
DONOR_ROLES = ("contributor", "contributor_organization")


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


def anomalies(con: duckdb.DuckDBPyConnection, limit: int = 50) -> list[dict]:
    """Contributions over the applicable maximum for their calendar year, plus
    identical-amount patterns (the same unusual amount paid by many distinct
    donors)."""
    caps = ",\n         ".join(f"({y}, {lim})" for y, lim in _limit_rows())
    over = con.execute(
        f"""
        WITH caps(y, cap) AS (VALUES
         {caps})
        SELECT em.entity_norm, em.entity_raw, r.amount,
               json_extract_string(r.extra, '$.party') party,
               json_extract_string(r.extra, '$.electoral_event') event, r.record_date
        FROM entity_mentions em JOIN records r ON r.record_id = em.record_id
        LEFT JOIN caps c ON c.y = date_part('year', r.record_date)
        WHERE r.source_id = 'elections'
          AND em.role IN ('contributor', 'contributor_organization')
          AND NOT (r.record_date IS NULL
                   AND json_extract_string(r.extra, '$.contributor_postal') IS NULL)
          AND r.amount > COALESCE(c.cap, {_LIMITS_UNDATED})
          AND em.entity_norm NOT ILIKE 'contributions of %'
          AND em.entity_norm NOT ILIKE '%ou moins%'
          AND em.entity_norm NOT ILIKE 'z - bulk contributions%'
          AND NOT (em.entity_norm ILIKE '%estate of %'
                   AND (r.record_date IS NULL OR date_part('year', r.record_date) < 2015))
        ORDER BY r.amount DESC
        LIMIT ?
        """,
        [limit],
    ).fetchall()
    over_max = [
        {
            "donor": r[0], "donor_raw": r[1], "amount": float(r[2]), "party": r[3],
            "event": r[4], "date": str(r[5])[:10] if r[5] else None,
        }
        for r in over
    ]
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
    return {"over_max": over_max, "identical_amount_patterns": patterns}
