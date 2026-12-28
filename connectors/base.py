from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterator

import duckdb

RECORD_COLS = (
    "record_id", "source_id", "source_ref", "source_url", "mirror_url",
    "snapshot_at", "record_date", "capture_date", "fetch_method",
    "content_hash", "title", "amount", "currency", "keep_flag", "extra",
)

MENTION_COLS = ("record_id", "entity_norm", "entity_raw", "entity_type", "role")


def insert_records(con: duckdb.DuckDBPyConnection, rows: list[tuple]) -> None:
    """Load pre-built record rows with one vectorized INSERT...SELECT instead
    of executemany (S1): the rows are registered as a DataFrame and inserted
    from it. Dates and amounts are cast in SQL, so Python's str/None/
    datetime/float all land in the right column types. A 200k-row load drops
    from ~190s (executemany) to sub-second."""
    if not rows:
        return
    import pandas as pd

    name = "insrec_" + uuid.uuid4().hex
    con.register(name, pd.DataFrame(list(rows), columns=list(RECORD_COLS)))
    try:
        con.execute(
            f"""
            INSERT INTO records
            (record_id, source_id, source_ref, source_url, mirror_url,
             snapshot_at, record_date, capture_date, fetch_method,
             content_hash, title, amount, currency, keep_flag, extra)
            SELECT record_id, source_id, source_ref, source_url, mirror_url,
                   snapshot_at::TIMESTAMP WITH TIME ZONE, record_date::DATE,
                   capture_date::TIMESTAMP WITH TIME ZONE, fetch_method,
                   content_hash, title, amount::NUMERIC, currency,
                   keep_flag::BOOLEAN, extra
            FROM {name}
            """
        )
    finally:
        # cleanup must not raise: a failed INSERT leaves the transaction
        # aborted, and an unregister error here would mask the real one
        try:
            con.unregister(name)
        except Exception:
            pass


def insert_mentions(con: duckdb.DuckDBPyConnection, rows: list[tuple]) -> None:
    if not rows:
        return
    import pandas as pd

    name = "insent_" + uuid.uuid4().hex
    con.register(name, pd.DataFrame(list(rows), columns=list(MENTION_COLS)))
    try:
        con.execute(
            f"INSERT INTO entity_mentions "
            f"(record_id, entity_norm, entity_raw, entity_type, role) "
            f"SELECT record_id, entity_norm, entity_raw, entity_type, role FROM {name}"
        )
    finally:
        try:
            con.unregister(name)
        except Exception:
            pass


def make_record_id(source_id: str, source_ref: str, part: str = "") -> str:
    h = hashlib.sha256(f"{source_id}|{source_ref}|{part}".encode()).hexdigest()
    return f"rec-{h[:24]}"


def content_hash_of(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


@dataclass
class SourceSpec:
    source_id: str
    display_name: str
    source_class: str
    live_url: str
    mirror_url: str = ""
    license: str = ""
    tos_notes: str = ""


class ConnectorBase:
    spec: SourceSpec

    def ingest(self, con: duckdb.DuckDBPyConnection) -> dict:
        """Replace a source's records — atomically.

        The delete and the load run in one transaction: if the load fails
        (bad file, dead link, out-of-disk) the delete is rolled back and the
        previously-ingested data stays exactly as it was. A wipe-and-redo can
        therefore never leave a source half-empty.
        """
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute(
                "DELETE FROM entity_mentions WHERE record_id IN (SELECT record_id FROM records WHERE source_id = ?)",
                [self.SPEC.source_id],
            )
            con.execute("DELETE FROM records WHERE source_id = ?", [self.SPEC.source_id])
            self.load(con)
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        from core import db as dbmod

        dbmod.sync_entity_norms_for_source(con, self.SPEC.source_id)
        total = con.execute("SELECT COUNT(*) FROM records WHERE source_id = ?", [self.SPEC.source_id]).fetchone()[0]
        dr = con.execute(
            "SELECT MIN(record_date), MAX(record_date) FROM records WHERE source_id = ?", [self.SPEC.source_id]
        ).fetchone()
        con.execute(
            """
            INSERT INTO sources (source_id, display_name, source_class, live_url, mirror_url, license, tos_notes, records_total, last_ingest_at, status)
            VALUES (?,?,?,?,?,?,?, ?,now(),'active')
            ON CONFLICT (source_id) DO UPDATE SET
              display_name = EXCLUDED.display_name,
              source_class = EXCLUDED.source_class,
              live_url = EXCLUDED.live_url,
              mirror_url = EXCLUDED.mirror_url,
              license = EXCLUDED.license,
              tos_notes = EXCLUDED.tos_notes,
              records_total = EXCLUDED.records_total,
              last_ingest_at = EXCLUDED.last_ingest_at
            """,
            [
                self.SPEC.source_id,
                self.SPEC.display_name,
                self.SPEC.source_class,
                self.SPEC.live_url,
                self.SPEC.mirror_url,
                self.SPEC.license,
                self.SPEC.tos_notes,
                total,
            ],
        )
        return {
            "source": self.SPEC.source_id,
            "records_ingested": total,
            "date_range": [str(dr[0])[:10] if dr[0] else None, str(dr[1])[:10] if dr[1] else None],
        }

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = []
        ent_rows = []
        for rec in self.pull():
            rows.append(
                (
                    rec.record_id,
                    rec.source_id,
                    rec.source_ref,
                    rec.source_url,
                    rec.mirror_url,
                    rec.snapshot_at,
                    rec.record_date,
                    rec.capture_date,
                    rec.fetch_method,
                    rec.content_hash,
                    rec.title,
                    rec.amount,
                    rec.currency,
                    False,
                    json.dumps(rec.extra) if rec.extra else None,
                )
            )
            for norm, raw, etype, role in rec.entities:
                if norm:
                    ent_rows.append((rec.record_id, norm, raw, etype, role))
        insert_records(con, rows)
        insert_mentions(con, ent_rows)

    def pull(self) -> Iterator:
        raise NotImplementedError

    def lookup(self, dsl: dict) -> Iterator:
        raise NotImplementedError("on-demand lookup not implemented for this source yet")
