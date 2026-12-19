"""Legacy Oracle system: set up, play the legacy system's yearly loads, and extract changes.

python -m rxsentinel.legacy setup                 # ADMIN: schema, tables, read-only RX_EXTRACT login
python -m rxsentinel.legacy seed --years 2020 2021 [--from-volume | --from DIR]
python -m rxsentinel.legacy extract --out DIR [--publish]
python -m rxsentinel.legacy status
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

import pyarrow.parquet as pq

from rxsentinel.legacy import db
from rxsentinel.legacy.schema import DDL, EXTRACT_GRANTS, EXTRACT_USER, SCHEMA

log = logging.getLogger("rxsentinel")
IGNORABLE = ("ORA-00955", "ORA-01920", "ORA-01430", "ORA-01408", "ORA-02275", "ORA-02261")


def setup() -> None:  # pragma: no cover - needs a database
    con = db.admin()
    cur = con.cursor()
    for stmt in DDL:
        try:
            cur.execute(stmt)
        except Exception as e:  # noqa: BLE001 - oracledb error types vary; match on the ORA code
            if not str(e).startswith(IGNORABLE):
                raise
    pw = os.environ["ORACLE_APP_PASSWORD"].replace('"', "")
    try:
        cur.execute(f'CREATE USER {EXTRACT_USER} IDENTIFIED BY "{pw}"')
    except Exception as e:  # noqa: BLE001
        if not str(e).startswith(IGNORABLE):
            raise
        try:
            cur.execute(f'ALTER USER {EXTRACT_USER} IDENTIFIED BY "{pw}"')  # keep it in step with the secret
        except Exception as e2:  # noqa: BLE001
            if not str(e2).startswith("ORA-28007"):  # same password as before: nothing to change
                raise
    for g in EXTRACT_GRANTS:
        cur.execute(g)
    con.commit()
    log.info("legacy schema %s and read-only login %s are ready", SCHEMA, EXTRACT_USER)


def _rows(path: Path):
    for batch in pq.ParquetFile(path).iter_batches(batch_size=50_000):
        yield from batch.to_pylist()


def seed(years: list[int], source_dir: Path | None) -> None:  # pragma: no cover
    from rxsentinel.legacy.seed import apply_year

    con = db.admin()
    tmp = Path(tempfile.mkdtemp())
    for y in sorted(years):
        rel = f"partd_prescriber/year={y}/partd_prescriber_{y}.parquet"
        if source_dir:
            path = source_dir / rel
        else:
            from rxsentinel.uc import Layout, download_file

            path = download_file(f"{Layout().volume_root}/{rel}", tmp / rel)
        apply_year(con, y, _rows(path))
        if not source_dir:
            path.unlink(missing_ok=True)


def extract_cmd(out: Path, publish: bool) -> None:  # pragma: no cover
    from rxsentinel.legacy.extract import SOURCE, extract, state_path

    previous = None
    if publish:
        from rxsentinel.uc import Layout, client, ensure_layout, publish_tree

        ensure_layout()
        from databricks.sdk.errors import NotFound

        try:
            resp = client().files.download(f"{Layout().volume_root}/_state/{SOURCE}.json")
            previous = json.loads(resp.contents.read())["watermark"]
        except NotFound:
            previous = None  # first extract
    elif state_path(out).exists():
        previous = json.loads(state_path(out).read_text())["watermark"]
    m = extract(db.extractor(), out, previous)
    if m and publish:
        publish_tree(out)


def status() -> None:  # pragma: no cover
    cur = db.extractor().cursor()
    from rxsentinel.legacy.schema import oracle_checksum_sql

    cur.execute(oracle_checksum_sql())
    print(dict(zip(["rows", "distinct_npi", "active", "checksum"], cur.fetchone(), strict=True)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="rxsentinel.legacy", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup")
    s = sub.add_parser("seed")
    s.add_argument("--years", nargs="+", type=int, required=True)
    s.add_argument("--from", dest="source_dir", type=Path, help="local landing folder instead of the volume")
    e = sub.add_parser("extract")
    e.add_argument("--out", type=Path, default=Path("data/landing"))
    e.add_argument("--publish", action="store_true")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.cmd == "setup":
        setup()
    elif a.cmd == "seed":
        seed(a.years, a.source_dir)
    elif a.cmd == "extract":
        extract_cmd(a.out, a.publish)
    else:
        status()
    return 0


if __name__ == "__main__":
    sys.exit(main())
