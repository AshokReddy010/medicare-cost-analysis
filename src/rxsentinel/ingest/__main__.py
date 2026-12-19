"""Command line for landing sources.

python -m rxsentinel.ingest --list
python -m rxsentinel.ingest --source partd_prescriber --years 2024 --out data/landing
python -m rxsentinel.ingest --source leie_exclusions --sample-bytes 2000000      # small local copy
python -m rxsentinel.ingest --source open_payments_general --years 2024 --publish # to Unity Catalog
"""

from __future__ import annotations

import argparse
import logging
import shutil
import sys
import tempfile
from pathlib import Path

from rxsentinel.contracts import load_contracts
from rxsentinel.ingest.discover import discover
from rxsentinel.ingest.land import land


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="rxsentinel.ingest", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--source", action="append", help="source name (repeatable); default: all")
    ap.add_argument("--years", nargs="*", help="limit to these years (default: the contract's years)")
    ap.add_argument("--out", type=Path, default=Path("data/landing"))
    ap.add_argument("--work", type=Path, help="scratch folder for the CSV (default: a temp dir)")
    ap.add_argument("--sample-bytes", type=int, help="fetch only the first N bytes of each file")
    ap.add_argument("--force", action="store_true", help="re-land even if the manifest says it is done")
    ap.add_argument("--publish", action="store_true", help="upload the landed tree to the Unity Catalog volume")
    ap.add_argument("--list", action="store_true", help="print the resolved URLs and exit")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    contracts = load_contracts()
    names = a.source or list(contracts)
    unknown = [n for n in names if n not in contracts]
    if unknown:
        ap.error(f"unknown source(s): {unknown}; choose from {list(contracts)}")

    if a.publish and not a.list:
        from rxsentinel.uc import ensure_layout

        ensure_layout()
    work = a.work or Path(tempfile.mkdtemp(prefix="rx_ingest_"))
    try:
        for name in names:
            c = contracts[name]
            urls = discover(c)
            if a.years:
                urls = {y: u for y, u in urls.items() if str(y) in a.years}
            for year, url in urls.items():
                if a.list:
                    print(f"{name}\t{year}\t{url}")
                    continue
                if a.publish and not a.force and not a.sample_bytes:
                    from rxsentinel.uc import remote_manifest

                    old = remote_manifest(name, year)
                    if old and old.get("url") == url and not old.get("sample"):
                        logging.info("%s %s is already in Unity Catalog from the same URL; skipping", name, year)
                        continue
                land(c, year, url, work, a.out, sample_bytes=a.sample_bytes, force=a.force)
        if a.publish and not a.list and a.out.exists():
            from rxsentinel.uc import publish_tree

            publish_tree(a.out)
    finally:
        if not a.work:
            shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
