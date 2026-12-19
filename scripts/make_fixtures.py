"""Build the small committed test fixtures from the real sources.

Lands the first ~400 KB of one year of each source, then blanks every column the contract marks as PII (dates
of birth, street addresses) before writing to tests/fixtures/landing. The fixtures are therefore real rows with
real quirks, but nothing sensitive is committed to the repository.

    python scripts/make_fixtures.py
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import duckdb

from rxsentinel.contracts import load_contracts
from rxsentinel.ingest.discover import discover
from rxsentinel.ingest.land import land

YEAR = {
    "partd_prescriber_drug": 2024,
    "partd_geo_drug": 2024,
    "partd_prescriber": 2024,
    "open_payments_general": 2024,
    "leie_exclusions": "snapshot",
}
OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "landing"


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    tmp = Path(tempfile.mkdtemp())
    try:
        for name, c in load_contracts().items():
            year = YEAR[name]
            m = land(c, year, discover(c)[year], tmp / "work", tmp / "out", sample_bytes=400_000)
            src = tmp / "out" / m.parquet_path
            dst = OUT / m.parquet_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            cols = duckdb.sql(f"select * from read_parquet('{src}') limit 0").columns
            pii = {p.lower() for p in c.pii_columns}
            select = ", ".join(f'NULL::VARCHAR AS "{col}"' if col.lower() in pii else f'"{col}"' for col in cols)
            duckdb.sql(
                f"COPY (SELECT {select} FROM read_parquet('{src}')) TO '{dst}' (FORMAT parquet, COMPRESSION zstd)"
            )
            manifest = json.loads(m.to_json())
            manifest["parquet_bytes"] = dst.stat().st_size
            manifest["fixture_note"] = f"first ~400 KB of the source; PII columns blanked: {sorted(c.pii_columns)}"
            mp = OUT / "_manifests" / name / f"{year}.json"
            mp.parent.mkdir(parents=True, exist_ok=True)
            mp.write_text(json.dumps(manifest, indent=2) + "\n")
            print(f"{name} {year}: {m.rows} rows -> {dst.relative_to(OUT.parents[2])}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
