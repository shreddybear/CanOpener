"""Cross-reference & anomaly analysis over the federal record index.

These are the "the tool began to catch anomalies" capabilities — pure SQL over
the already-indexed elections + lobbying data (no new data):

  * lobbyist_donor_xref — people/companies that are BOTH election contributors
    and lobbyists (or lobbying clients). The "cross-reference between lobbyists
    and the people that have paid."
  * duplicate_donors — same postal code + same amount paid by several different
    names (coordination / shared-address patterns), plus one name across several
    postal codes.
  * anomalies — contributions over the applicable maximum (individual: the
    individual max; organization: the organization max), and identical-amount
    patterns across many distinct donors.

Donor reports cover both individual contributors (role 'contributor') and
organizational donors (role 'contributor_organization') — corporate and union
donors are in scope everywhere.
"""
from __future__ import annotations

import duckdb

MAX_INDIVIDUAL = 1750.0
MAX_ORGANIZATION = 5000.0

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
    """Contributions over the applicable maximum (individual vs organization),
    plus identical-amount patterns (the same unusual amount paid by many distinct
    donors)."""
    over = con.execute(
        """
        SELECT em.entity_norm, em.entity_raw, r.amount,
               json_extract_string(r.extra, '$.party') party,
               json_extract_string(r.extra, '$.electoral_event') event, r.record_date
        FROM entity_mentions em JOIN records r ON r.record_id = em.record_id
        WHERE r.source_id = 'elections'
          AND em.role IN ('contributor', 'contributor_organization')
          AND (
            (em.role = 'contributor' AND r.amount > ?)
            OR (em.role = 'contributor_organization' AND r.amount > ?)
          )
          AND em.entity_norm NOT ILIKE 'contributions of %'
          AND em.entity_norm NOT ILIKE '%ou moins%'
        ORDER BY r.amount DESC
        LIMIT ?
        """,
        [MAX_INDIVIDUAL, MAX_ORGANIZATION, limit],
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
        ORDER BY (amount NOT IN (1, 5, 10, 25, 50, 100, 250, 500, 1000, 1750, 5000)) DESC, donors DESC
        LIMIT ?
        """,
        [limit],
    ).fetchall()
    patterns = [
        {"amount": float(r[0]), "distinct_donors": r[1], "payments": r[2]} for r in patt
    ]
    return {"over_max": over_max, "identical_amount_patterns": patterns}
