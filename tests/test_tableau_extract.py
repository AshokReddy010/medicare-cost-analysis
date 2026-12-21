"""The Tableau extract: grouping, the flag rule, reason counts and the small-cell rule."""

import csv
import importlib.util
from pathlib import Path

import duckdb

SPEC = importlib.util.spec_from_file_location(
    "build_tableau_extract", Path(__file__).resolve().parents[1] / "scripts" / "build_tableau_extract.py"
)
extract = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(extract)


def _write_public(root: Path) -> Path:
    folder = root / "risk_prescriber_year"
    folder.mkdir(parents=True)
    rows = []
    # 12 Texas family-practice prescribers in 2024, two of them flagged
    for i in range(12):
        flagged = i < 2
        reasons = (
            "long-acting opioid share far above peers; industry payments received far above peers"
            if i == 0
            else "drug cost per patient far above peers"
            if i == 1
            else "brand-name share far above peers"
        )
        rows.append((f"RX-{i}", 2024, "TX", "Family Practice", 99.5 if flagged else 40.0, 100.4, 10, reasons))
    # 5 Vermont dentists: below the small-cell threshold, so left out
    for i in range(5):
        rows.append((f"RX-VT-{i}", 2024, "VT", "Dentist", 99.9, 50.0, 3, "brand-name share far above peers"))
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE r (prescriber_id VARCHAR, data_year INT, state VARCHAR, specialty VARCHAR, risk_score DOUBLE,"
        " total_drug_cost DOUBLE, total_claims BIGINT, reasons VARCHAR)"
    )
    con.executemany("INSERT INTO r VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    con.execute(f"COPY r TO '{(folder / 'part-0.parquet').as_posix()}' (FORMAT PARQUET)")
    return root


def test_groups_flags_and_reasons(tmp_path):
    public = _write_public(tmp_path / "public")
    out = tmp_path / "extract.csv"
    assert extract.build(public, out) == 1
    (row,) = list(csv.DictReader(out.open()))
    assert (row["year"], row["state"], row["specialty"]) == ("2024", "TX", "Family Practice")
    assert row["prescribers"] == "12"
    assert row["flagged_prescribers"] == "2"
    assert float(row["drug_cost"]) == round(12 * 100.4)
    assert float(row["flagged_drug_cost"]) == round(2 * 100.4)
    assert row["claims"] == "120"
    # only flagged prescribers count towards the reasons; the unflagged brand-share rows do not
    assert (row["flags_long_acting_opioid"], row["flags_industry_payments"]) == ("1", "1")
    assert (row["flags_cost_per_patient"], row["flags_brand_share"]) == ("1", "0")


def test_small_cells_are_left_out(tmp_path):
    public = _write_public(tmp_path / "public")
    out = tmp_path / "extract.csv"
    extract.build(public, out, min_cell=11)
    states = {r["state"] for r in csv.DictReader(out.open())}
    assert "VT" not in states
