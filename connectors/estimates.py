from __future__ import annotations

import pathlib
import re
from datetime import datetime

import duckdb
import pandas as pd

from connectors.base import ConnectorBase, SourceSpec

DATASET_URL = "https://open.canada.ca/data/en/dataset/e4f16feb-dc6f-438f-9d76-330f9e2251f5"


def _num_cell(v) -> float | None:
    s = str(v).replace(",", "").replace("$", "").strip()
    if s in ("", "null", "nan", "NaN"):
        return None
    try:
        f = float(s)
        return f if f == f else None
    except ValueError:
        return None


class EstimatesConnector(ConnectorBase):
    SPEC = SourceSpec(
        source_id="estimates",
        display_name="Treasury Board Estimates — votes, transfer payments & standard-object detail",
        source_class="A",
        live_url="https://www.canada.ca/content/dam/tbs-sct/documents/planned-government-spending/main-estimates/",
        mirror_url="",
        license="Planned Government Spending, Treasury Board Secretariat (Canada)",
        tos_notes="Official bulk CSVs published on www.canada.ca (Treasury Board Secretariat); live fetch, one file per fiscal year.",
    )

    def __init__(self, dir: str, mirror_url: str = "", snapshot_at: str | None = None, fetch_method: str = "bulk_live"):
        self.dir = pathlib.Path(dir)
        self.mirror_url = mirror_url
        self.snapshot_at = datetime.fromisoformat(snapshot_at) if snapshot_at else None
        self.fetch_method = fetch_method

    @staticmethod
    def _read_csv(f: pathlib.Path, nrows: int | None = None, skiprows: int = 0) -> pd.DataFrame:
        raw = f.read_bytes()
        import io

        last = None
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                df = pd.read_csv(
                    io.BytesIO(raw), encoding=enc, dtype=str,
                    keep_default_na=False, na_values=["null", ""], nrows=nrows,
                    skiprows=skiprows,
                )
                df.columns = [str(c).strip() for c in df.columns]
                return df
            except UnicodeDecodeError as e:
                last = e
        raise last

    def _read_rows(self, f: pathlib.Path) -> pd.DataFrame:
        """Detail tables (standard objects / statutory / purpose) — read with
        no header row: the real header sits below title rows and varies by
        fiscal year, so the loader scans rows itself."""
        raw = f.read_bytes()
        import io

        last = None
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                return pd.read_csv(
                    io.BytesIO(raw), encoding=enc, dtype=str,
                    keep_default_na=False, na_values=["null", ""], header=None,
                )
            except UnicodeDecodeError as e:
                last = e
        raise last

    def _files(self) -> list[tuple[pathlib.Path, str]]:
        out = []
        for f in sorted(self.dir.glob("*.csv")):
            if f.stat().st_size < 100:
                continue
            m = re.search(r"(\d{4}-\d{4})", f.name) or re.search(r"(\d{4}-\d{2})", f.name)
            if m:
                out.append((f, m.group(1)))
                continue
            m = re.search(r"(\d{4})", f.name)
            if m:
                y = int(m.group(1))
                fy = f"{y}-{y + 1}"
                df = self._read_csv(f, nrows=0)
                if "Organization" in df.columns:
                    out.append((f, fy))
        return out

    @staticmethod
    def _clean(v) -> str:
        if v is None or (isinstance(v, float) and v != v):
            return ""
        v = re.sub(r"<[^>]+>", " ", str(v))
        return re.sub(r"\s+", " ", v).strip()

    def load(self, con: duckdb.DuckDBPyConnection) -> None:
        frames = []
        detail_frames = []
        for f, year in self._files():
            prefix = f.name.split("-", 1)[0] if "-" in f.name else ""
            try:
                if prefix in ("so", "statutory", "purpose"):
                    detail_frames.append((prefix, year, self._read_rows(f)))
                    continue
                df = self._read_csv(f).drop_duplicates()
            except Exception as e:
                print(f"  estimates: skipping unparseable {f.name}: {str(e)[:60]}", flush=True)
                continue
            tag = "org" if "Vote" in df.columns else "transfer"
            org = self._clean_series(df["Organization"]) if "Organization" in df.columns else ""

            if tag == "org":
                col = f"{year} Main Estimates"
                if col not in df.columns:
                    col = [c for c in df.columns if c.endswith("Main Estimates")][-1]
                vote = self._clean_series(df.get("Vote", ""))
                desc = self._clean_series(df.get("Description", ""))
                key = ["estimates", "org", year, org, vote, desc]
                title = "Main Estimates " + year + ": " + org + " — " + desc + " (vote " + vote + ")"
                amount = df[col].str.replace(",", "", regex=False)
                ref = year + "/" + vote
                extra_cols = {c: df[c] for c in df.columns if c not in ("Organization", "Vote", "Description")}
            else:
                tp = self._clean_series(df.get("Transfer Payment", ""))
                key = ["estimates", "transfer", year, org, tp]
                title = "Transfer payment " + year + ": " + org + " — " + tp
                amount = df["Amount"].str.replace(",", "", regex=False)
                ref = year
                extra_cols = {"program": df.get("Transfer Payment", "")}

            df["_title"] = title
            df["_amount"] = amount
            df["_ref"] = ref
            df["_org"] = org
            src_cols = [c for c in df.columns if not c.startswith("_")]
            parts = [pd.Series(k, index=df.index) for k in key]
            df["_key"] = parts[0]
            for p in parts[1:]:
                df["_key"] = df["_key"] + "|" + p.fillna("")
            for c in src_cols:
                df["_key"] = df["_key"] + "|" + df[c].fillna("")
            df["_key"] = df["_key"].replace("", "x")
            for k, v in extra_cols.items():
                df["_x_" + k] = self._clean_series(v)
            frames.append((year, df))

        for year, df in frames:
            name = f"est_{year.replace('-', '_')}"
            con.register(name, df)
            fy_start = year.split("-")[0] + "-04-01"
            extra_cols = [c for c in df.columns if c.startswith("_x_")]
            if extra_cols:
                extra_json = ", ".join(f"'{c[3:]}': \"{c}\"" for c in extra_cols)
                extra_expr = f"to_json({{{extra_json}}})"
            else:
                extra_expr = "'{}'"
            con.execute(
                f"""
                INSERT INTO records
                SELECT 'rec-' || substr(sha256("_key"), 1, 24),
                       'estimates', "_ref", '{DATASET_URL}', ?, ?, DATE '{fy_start}', now(), ?,
                       sha256("_key"), "_title",
                       NULLIF(TRIM("_amount"), '')::NUMERIC, 'CAD', FALSE, {extra_expr}
                FROM "{name}"
                WHERE NULLIF(TRIM("_org"), '') IS NOT NULL
                """,
                [self.mirror_url or None, self.snapshot_at, self.fetch_method],
            )
            con.execute(
                f"""
                INSERT INTO entity_mentions
                SELECT 'rec-' || substr(sha256("_key"), 1, 24),
                       NULLIF(UPPER("_org"), ''), "_org", 'org', 'department'
                FROM "{name}"
                WHERE NULLIF(TRIM("_org"), '') IS NOT NULL
                """,
            )
            con.unregister(name)

        for tag, year, df in detail_frames:
            self._load_detail(con, tag, year, df)

    def _load_detail(self, con: duckdb.DuckDBPyConnection, tag: str, year: str, df: pd.DataFrame) -> None:
        import hashlib
        import json

        now = datetime.now()
        rows = []
        ents = []

        def emit(org: str, item: str, label: str, v: float, table: str = "") -> None:
            nonlocal rows, ents
            if v == 0:
                return
            if tag == "so":
                title = f"Main Estimates {year}: {org} — {item} (standard object)"
            elif tag == "statutory":
                title = f"Statutory forecast {year}: {org} — {item}" + (f" ({label})" if label else "")
            else:
                title = f"Expenditures by purpose {year}: {org} — {item}" + (f" ({label})" if label else "")
            key = f"estimates|{tag}|{year}|{table}|{org}|{item}|{label}"
            rid = "rec-" + hashlib.sha256(key.encode()).hexdigest()[:24]
            extra = {"detail": tag, "organization": org, "line": item}
            if table:
                extra["table"] = table
            if label and label != item:
                extra["column"] = label
            rows.append(
                (rid, "estimates", key, DATASET_URL, self.mirror_url or None, None,
                 year.split("-")[0] + "-04-01", now, self.fetch_method,
                 hashlib.sha256(key.encode()).hexdigest(), title, v, "CAD", False,
                 json.dumps(extra))
            )
            ents.append((rid, org.upper(), org, "org", "department"))

        if tag == "so":
            raw = df.values.tolist()
            header: list[str] = []
            for vals in raw:
                cells = [self._clean(c) for c in vals]
                if cells and cells[0].lower() == "organization" and len(cells) > 2:
                    header = cells
                    break
            if not header:
                return
            for vals in raw:
                cells = [self._clean(c) for c in vals]
                if not cells or len(cells) < len(header) and len(cells) < 3:
                    continue
                if cells[:1] == [header[0]]:
                    continue  # the header row itself
                org = cells[0]
                if not org:
                    continue  # title rows, the 1,2,3… index row
                for i, item in enumerate(header[1:], start=1):
                    if not item:
                        continue
                    v = _num_cell(cells[i] if i < len(cells) else "")
                    if v is None:
                        continue
                    emit(org, item, "", v)
        else:
            raw = df.values.tolist()
            headers: list[str] = []
            table = ""
            org = ""
            for vals in raw:
                first = self._clean(vals[0]) if vals else ""
                if first.startswith("Table "):
                    table = re.sub(r"\s*\(.*\)\s*$", "", first)
                    headers = []
                    org = ""
                    continue
                if first.lower().startswith("department, agency"):
                    headers = [self._clean(c) for c in vals[1:] if self._clean(c)]
                    continue
                # purpose-format header: empty first cell, named value columns
                if not headers and not first and sum(1 for x in vals[1:] if self._clean(x)) >= 2:
                    headers = [self._clean(c) for c in vals[1:]]
                    continue
                if not headers or not first:
                    continue
                values = [self._clean(x) for x in vals[1:]]
                nonblank = [v for v in values if v]
                if not nonblank:
                    org = first
                    continue
                if not org:
                    continue
                for col, v in zip(headers, values):
                    n = _num_cell(v)
                    if n is None:
                        continue
                    emit(org, first, col, n, table)
        if rows:
            con.executemany(
                """
                INSERT INTO records
                (record_id, source_id, source_ref, source_url, mirror_url, snapshot_at,
                 record_date, capture_date, fetch_method, content_hash, title, amount, currency, keep_flag, extra)
                 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                rows,
            )
            if ents:
                con.executemany(
                    "INSERT INTO entity_mentions (record_id, entity_norm, entity_raw, entity_type, role) VALUES (?,?,?,?,?)",
                    ents,
                )

    @staticmethod
    def _clean_series(s: pd.Series) -> pd.Series:
        return s.map(
            lambda v: "" if (v is None or (isinstance(v, float) and v != v))
            else re.sub(r"\s+", " ", str(v)).strip()
        )

    def lookup(self, dsl: dict):
        raise NotImplementedError("estimates is class A (bulk); on-demand lookup not needed")
