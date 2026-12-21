"""Build the CSV behind the Tableau Public dashboard from the public export.

One row per year, state and specialty: prescribers scored, prescribers flagged (risk score 99 or more), drug cost,
flagged drug cost, claims, and how many flagged prescribers cite each of four reasons. Groups with fewer than 11
prescribers are left out, the same small-cell rule as the rest of the public output.

    python scripts/build_tableau_extract.py --public C:/RxSentinel/public --out rxsentinel_prescribing.csv
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import duckdb

QUERY = """
SELECT
    data_year                                                   AS year,
    state,
    specialty,
    COUNT(*)                                                    AS prescribers,
    COUNT(*) FILTER (WHERE risk_score >= 99)                    AS flagged_prescribers,
    ROUND(SUM(total_drug_cost))                                 AS drug_cost,
    ROUND(COALESCE(SUM(total_drug_cost) FILTER (WHERE risk_score >= 99), 0)) AS flagged_drug_cost,
    SUM(total_claims)                                           AS claims,
    COUNT(*) FILTER (WHERE risk_score >= 99 AND reasons LIKE '%long-acting opioid share%')   AS flags_long_acting_opioid,
    COUNT(*) FILTER (WHERE risk_score >= 99 AND reasons LIKE '%industry payments%')          AS flags_industry_payments,
    COUNT(*) FILTER (WHERE risk_score >= 99 AND reasons LIKE '%brand-name share%')           AS flags_brand_share,
    COUNT(*) FILTER (WHERE risk_score >= 99 AND reasons LIKE '%drug cost per patient%')      AS flags_cost_per_patient
FROM read_parquet(?)
GROUP BY ALL
HAVING COUNT(*) >= ?
ORDER BY year, state, specialty
"""


def build(public: Path, out: Path, min_cell: int = 11) -> int:
    files = str(public / "risk_prescriber_year" / "*.parquet")
    with duckdb.connect() as con:
        cur = con.execute(QUERY, [files, min_cell])
        header = [d[0] for d in cur.description]
        rows = cur.fetchall()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--public", type=Path, required=True, help="folder holding risk_prescriber_year/")
    parser.add_argument("--out", type=Path, default=Path("rxsentinel_prescribing.csv"))
    parser.add_argument("--min-cell", type=int, default=11)
    args = parser.parse_args()
    n = build(args.public, args.out, args.min_cell)
    print(f"wrote {n:,} rows to {args.out}")


if __name__ == "__main__":
    main()
