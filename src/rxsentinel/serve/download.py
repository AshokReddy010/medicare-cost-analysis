"""Download the public gold export from the Unity Catalog volume (for the serving dbt project).

python -m rxsentinel.serve.download --out data/public
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

PUBLIC_TABLES = [
    "risk_prescriber_year",
    "prescriber_drug_year",
    "risk_validation",
    "agg_peer_benchmarks",
    "dim_drug",
    "agg_specialty_drug_share",
    "quality_results",
]


def main() -> None:  # pragma: no cover - needs a workspace
    from rxsentinel.uc import Layout, client, download_file

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/public"))
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    w = client()
    root = f"{Layout().volume_root}/exports/public"
    for t in PUBLIC_TABLES:
        n = 0
        for entry in w.files.list_directory_contents(f"{root}/{t}"):
            if entry.path and entry.path.endswith(".parquet"):
                download_file(entry.path, a.out / t / Path(entry.path).name, w)
                n += 1
        if not n:
            raise SystemExit(f"no parquet files for {t} under {root}")
        logging.info("%s: %d file(s)", t, n)


if __name__ == "__main__":
    main()
