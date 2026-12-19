"""Incremental extract from the legacy Oracle system into the landing zone.

Each run reads, inside one read-only transaction (so every query sees the same snapshot):

* the rows of PROVIDER and PROVIDER_LOCATION changed since the last watermark, up to a new watermark taken at
  the start of the transaction;
* the whole SPECIALTY lookup (small);
* reconciliation figures for the legacy system's current state: row count, distinct NPIs, active rows and the
  row checksum defined in ``schema.py``.

It writes them as Parquet plus a manifest, and moves the watermark forward. Silver applies extracts in
watermark order and then must reproduce the same reconciliation figures, or the run fails.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from rxsentinel.legacy.schema import SCHEMA, oracle_checksum_sql

log = logging.getLogger("rxsentinel")
SOURCE = "oracle_provider"
EPOCH = "1900-01-01T00:00:00"

QUERIES = {
    "provider": f"""SELECT PROVIDER_ID, NPI, ENTITY_CD, LAST_ORG_NAME, FIRST_NAME, MIDDLE_INITIAL, CREDENTIALS,
                           SPECIALTY_ID, SPECIALTY_SRC, ACTIVE_FLAG, CREATED_TS, LAST_UPDATED_TS
                      FROM {SCHEMA}.PROVIDER WHERE LAST_UPDATED_TS > :lo AND LAST_UPDATED_TS <= :hi""",
    "provider_location": f"""SELECT PROVIDER_ID, CITY, STATE_CD, ZIP5, LAST_UPDATED_TS
                      FROM {SCHEMA}.PROVIDER_LOCATION WHERE LAST_UPDATED_TS > :lo AND LAST_UPDATED_TS <= :hi""",
    "specialty": f"SELECT SPECIALTY_ID, SPECIALTY_DESC, CREATED_TS FROM {SCHEMA}.SPECIALTY",
}


@dataclass(frozen=True)
class ExtractManifest:
    source: str
    watermark_from: str
    watermark_to: str
    rows: dict[str, int]
    reconciliation: dict[str, int]
    files: dict[str, str]
    extracted_at: str


def state_path(out_root: Path) -> Path:
    return out_root / "_state" / f"{SOURCE}.json"


def _iso(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%S")


_TS = pa.timestamp("us")
SCHEMAS = {  # explicit, so an extract with zero rows still has typed columns
    "provider": pa.schema(
        [
            ("PROVIDER_ID", pa.int64()),
            ("NPI", pa.string()),
            ("ENTITY_CD", pa.string()),
            ("LAST_ORG_NAME", pa.string()),
            ("FIRST_NAME", pa.string()),
            ("MIDDLE_INITIAL", pa.string()),
            ("CREDENTIALS", pa.string()),
            ("SPECIALTY_ID", pa.int64()),
            ("SPECIALTY_SRC", pa.string()),
            ("ACTIVE_FLAG", pa.string()),
            ("CREATED_TS", _TS),
            ("LAST_UPDATED_TS", _TS),
        ]
    ),
    "provider_location": pa.schema(
        [
            ("PROVIDER_ID", pa.int64()),
            ("CITY", pa.string()),
            ("STATE_CD", pa.string()),
            ("ZIP5", pa.string()),
            ("LAST_UPDATED_TS", _TS),
        ]
    ),
    "specialty": pa.schema([("SPECIALTY_ID", pa.int64()), ("SPECIALTY_DESC", pa.string()), ("CREATED_TS", _TS)]),
}


def _fetch_table(cur: Any, sql: str, params: dict[str, Any], schema: pa.Schema) -> pa.Table:
    cur.execute(sql, params)
    names = [d[0] for d in cur.description]
    if names != schema.names:
        raise RuntimeError(f"extract columns {names} do not match the expected {schema.names}")
    cols: list[list[Any]] = [[] for _ in names]
    while rows := cur.fetchmany(50_000):
        for r in rows:
            for i, v in enumerate(r):
                cols[i].append(int(v) if v is not None and schema.field(i).type == pa.int64() else v)
    return pa.table(cols, schema=schema)


def extract(con: Any, out_root: Path, previous_watermark: str | None) -> ExtractManifest | None:
    lo = datetime.fromisoformat(previous_watermark or EPOCH)
    cur = con.cursor()
    cur.execute("SET TRANSACTION READ ONLY")
    cur.execute(
        f"SELECT GREATEST(NVL((SELECT MAX(LAST_UPDATED_TS) FROM {SCHEMA}.PROVIDER), :lo), "
        f"NVL((SELECT MAX(LAST_UPDATED_TS) FROM {SCHEMA}.PROVIDER_LOCATION), :lo)) FROM DUAL",
        lo=lo,
    )
    hi: datetime = cur.fetchone()[0]
    if hi <= lo:
        con.rollback()
        log.info("no changes in the legacy system since %s", _iso(lo))
        return None

    tag = _iso(hi).replace(":", "")
    folder = out_root / SOURCE / f"extract={tag}"
    folder.mkdir(parents=True, exist_ok=True)
    rows, files = {}, {}
    for name, sql in QUERIES.items():
        params = {"lo": lo, "hi": hi} if ":lo" in sql else {}
        table = _fetch_table(cur, sql, params, SCHEMAS[name])
        path = folder / f"{name}.parquet"
        pq.write_table(table, path, compression="zstd")
        rows[name] = table.num_rows
        files[name] = path.relative_to(out_root).as_posix()

    cur.execute(oracle_checksum_sql())
    n, distinct_npi, active, checksum = (int(x or 0) for x in cur.fetchone())
    con.rollback()  # ends the read-only transaction

    m = ExtractManifest(
        source=SOURCE,
        watermark_from=_iso(lo),
        watermark_to=_iso(hi),
        rows=rows,
        reconciliation={"rows": n, "distinct_npi": distinct_npi, "active": active, "checksum": checksum},
        files=files,
        extracted_at=_iso(datetime.now(timezone.utc).replace(tzinfo=None)),
    )
    mpath = out_root / "_manifests" / SOURCE / f"{tag}.json"
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(json.dumps(asdict(m), indent=2))
    sp = state_path(out_root)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps({"watermark": m.watermark_to, "manifest": mpath.relative_to(out_root).as_posix()}))
    log.info("extracted %s (%s -> %s): %s", SOURCE, m.watermark_from, m.watermark_to, rows)
    return m
