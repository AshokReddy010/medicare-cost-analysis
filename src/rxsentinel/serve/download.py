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
OPTIONAL = ["causal_event_study", "causal_att_gt"]  # written by the causal task


EMPTY_SCHEMAS = {
    "causal_event_study": [
        ("e", "int64"),
        ("att", "float64"),
        ("n_treated", "float64"),
        ("lo", "float64"),
        ("hi", "float64"),
        ("brand", "string"),
    ],
    "causal_att_gt": [
        ("g", "int64"),
        ("t", "int64"),
        ("e", "int64"),
        ("att", "float64"),
        ("n_treated", "int64"),
        ("n_control", "int64"),
        ("treated_base_mean", "float64"),
        ("brand", "string"),
    ],
}


def write_empty(table: str, out: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([(n, pa.string() if t == "string" else pa.from_numpy_dtype(t)) for n, t in EMPTY_SCHEMAS[table]])
    (out / table).mkdir(parents=True, exist_ok=True)
    pq.write_table(schema.empty_table(), out / table / "empty.parquet")


def main() -> None:  # pragma: no cover - needs a workspace
    from rxsentinel.uc import Layout, client, download_file

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/public"))
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    w = client()
    root = f"{Layout().volume_root}/exports/public"
    from databricks.sdk.errors import NotFound

    for t in PUBLIC_TABLES + OPTIONAL:
        n = 0
        try:
            entries = list(w.files.list_directory_contents(f"{root}/{t}"))
        except NotFound:
            entries = []
        for entry in entries:
            if entry.path and entry.path.endswith(".parquet"):
                download_file(entry.path, a.out / t / Path(entry.path).name, w)
                n += 1
        if not n and t in OPTIONAL:
            logging.warning("%s not exported yet; writing an empty table so the study page says so", t)
            write_empty(t, a.out)
            continue
        if not n:
            raise SystemExit(f"no parquet files for {t} under {root}")
        logging.info("%s: %d file(s)", t, n)


if __name__ == "__main__":
    main()
