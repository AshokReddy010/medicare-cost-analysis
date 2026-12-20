"""Reconcile the SQL risk scores with CMS's own CMS-HCC V28 software.

The dbt models re-implement the model in SQL. This module runs the official CMS Python package on the same
beneficiaries and diagnoses and compares all nine segment scores, beneficiary by beneficiary. Any difference
fails the check. The CMS code is run unmodified: only its inputs and the age cutoff date (a run parameter in its
config) are supplied.

The CMS package scores one beneficiary at a time in pandas loops, which takes minutes per few hundred people, so
the comparison runs on a deterministic sample: the beneficiaries with the most HCCs (where hierarchies, counts
and interactions all matter) plus a hash-ordered spread of everyone else.

    python -m rxsentinel.claims.reconcile --db data/claims/claims.duckdb --package <CMS_HCC_v28 package zip>
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import os
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd

SCORE_COLUMNS = {
    "SCORE_COMMUNITY_NA": "score_community_na",
    "SCORE_COMMUNITY_PBA": "score_community_pba",
    "SCORE_COMMUNITY_FBA": "score_community_fba",
    "SCORE_COMMUNITY_ND": "score_community_nd",
    "SCORE_COMMUNITY_PBD": "score_community_pbd",
    "SCORE_COMMUNITY_FBD": "score_community_fbd",
    "SCORE_INSTITUTIONAL": "score_institutional",
    "SCORE_NE": "score_ne",
    "SCORE_NE_SNP": "score_ne_snp",
}


def sample_ids(con: duckdb.DuckDBPyConnection, n_top: int, n_spread: int) -> list[str]:
    top = [
        r[0]
        for r in con.execute(
            "select bene_id from mart_risk_score order by hcc_count desc, bene_id limit ?", [n_top]
        ).fetchall()
    ]
    spread = [
        r[0]
        for r in con.execute(
            "select bene_id from mart_risk_score where bene_id not in (select unnest(?)) order by hash(bene_id) limit ?",
            [top, n_spread],
        ).fetchall()
    ]
    return top + spread


def cms_inputs(con: duckdb.DuckDBPyConnection, ids: list[str], year: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    benes = con.execute(
        """select bene_id as ID, strftime(birth_date, '%m/%d/%Y') as DOB, sex as SEX, orec as OREC,
                  0 as LTIMCAID, medicaid as NEMCAID
           from int_hcc_population where bene_id in (select unnest(?)) order by bene_id""",
        [ids],
    ).df()
    dx = con.execute(
        """select distinct bene_id as ID, icd10 as ICD10 from stg_claim_diagnosis
           where claim_type in ('inpatient', 'outpatient', 'carrier') and year(from_date) = ?
             and bene_id in (select unnest(?)) order by 1, 2""",
        [year, ids],
    ).df()
    return benes, dx


def run_cms(package_zip: Path, benes: pd.DataFrame, dx: pd.DataFrame, cutoff: datetime) -> pd.DataFrame:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(package_zip) as z:
            z.extractall(root)
        pkg = root / "software" / "CMS_HCC_v28"
        user = pkg / "data" / "input" / "user_defined"
        benes.to_csv(user / "beneficiaries.csv", index=False)
        dx.to_csv(user / "diagnoses.csv", index=False)
        (pkg / "data" / "output").mkdir(parents=True, exist_ok=True)
        (pkg / "logs").mkdir(parents=True, exist_ok=True)

        sys.path.insert(0, str(root / "software"))
        cwd = os.getcwd()
        try:
            os.chdir(root)  # the CMS config builds its file paths relative to the working directory
            for name in [m for m in sys.modules if m.startswith(("CMS_HCC_v28", "common"))]:
                del sys.modules[name]
            config = importlib.import_module("CMS_HCC_v28.config")
            transform = importlib.import_module("CMS_HCC_v28.transform")
            run_spec = dict(config.run_spec, cutoff_date=cutoff)
            with open(os.devnull, "w") as devnull, contextlib.redirect_stdout(devnull):
                transform.transform_bene_hcc(run_spec, config.main_filepaths)
            return pd.read_csv(config.main_filepaths["score_output_filepath"], dtype={"ID": str})
        finally:
            os.chdir(cwd)
            sys.path.remove(str(root / "software"))


def compare(ours: pd.DataFrame, cms: pd.DataFrame) -> pd.DataFrame:
    m = ours.merge(cms[["ID", *SCORE_COLUMNS]], left_on="bene_id", right_on="ID", how="outer", indicator=True)
    rows: list[dict[str, object]] = []
    for cms_col, our_col in SCORE_COLUMNS.items():
        diff = (m[our_col].astype(float) - m[cms_col].astype(float)).abs()
        bad = m[(diff > 0.0005) | diff.isna()]
        rows.extend(
            {
                "bene_id": r.bene_id if pd.notna(r.bene_id) else r.ID,
                "segment": cms_col,
                "ours": r[our_col],
                "cms": r[cms_col],
            }
            for _, r in bad.iterrows()
        )
    return pd.DataFrame(rows, columns=["bene_id", "segment", "ours", "cms"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--package", required=True, help="CMS_HCC_v28_2026_T_package zip")
    ap.add_argument("--top", type=int, default=150)
    ap.add_argument("--spread", type=int, default=250)
    ap.add_argument("--year", type=int, default=2022)
    ap.add_argument("--cutoff", default="2023-02-01")
    ap.add_argument("--report", default="data/claims/hcc_reconciliation.json")
    a = ap.parse_args()

    con = duckdb.connect(a.db, read_only=True)
    ids = sample_ids(con, a.top, a.spread)
    benes, dx = cms_inputs(con, ids, a.year)
    ours = con.execute("select * from mart_risk_score where bene_id in (select unnest(?))", [ids]).df()
    started = datetime.now()
    cms = run_cms(Path(a.package), benes, dx, datetime.fromisoformat(a.cutoff))
    seconds = (datetime.now() - started).total_seconds()
    diffs = compare(ours, cms)

    report = {
        "beneficiaries": len(ids),
        "diagnoses": len(dx),
        "segments_compared": len(SCORE_COLUMNS),
        "scores_compared": len(ids) * len(SCORE_COLUMNS),
        "mismatches": len(diffs),
        "cms_software_seconds": round(seconds, 1),
        "max_hccs_in_sample": int(ours["hcc_count"].max()),
        "examples": diffs.head(20).to_dict(orient="records"),
    }
    Path(a.report).parent.mkdir(parents=True, exist_ok=True)
    Path(a.report).write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps({k: v for k, v in report.items() if k != "examples"}))
    if len(diffs):
        print(diffs.head(20).to_string())
        raise SystemExit(1)


if __name__ == "__main__":
    main()
