"""CMS-HCC V28 in SQL, checked against CMS's own Python software on beneficiaries built for each model rule.

The real-data reconciliation (CI, 400 synthetic beneficiaries) has no new enrollees and few rare combinations,
so these hand-built cases cover what it cannot: the new-enrollee path including the age-64 rule, the heart
failure HCC 223 rule, Medicare Code Editor and sex edits, hierarchies, the 10+ HCC count and the disabled
interactions. Every case must match CMS on all nine segment scores.
"""

from __future__ import annotations

import csv
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import duckdb
import pytest

from rxsentinel.claims.land import land
from rxsentinel.claims.reconcile import cms_inputs, compare, run_cms
from rxsentinel.claims.reference import build_seeds
from tests.claims_fixtures import bene, code_for, code_with_mce_age_zero, code_with_sex_edit, write_rif

ROOT = Path(__file__).parents[1]
PROJECT = ROOT / "claims"
PACKAGE = PROJECT / "reference" / "CMS_HCC_v28_2026_T_package_v3.zip"

pytestmark = pytest.mark.skipif(
    shutil.which("dbt") is None and not (Path(sys.prefix) / "bin" / "dbt").exists(), reason="dbt not installed"
)


def _hierarchy() -> dict[int, set[int]]:
    out: dict[int, set[int]] = {}
    with (PROJECT / "seeds" / "cms_hcc_v28" / "hierarchy.csv").open() as f:
        for r in csv.DictReader(f):
            out.setdefault(int(r["hcc"]), set())
            if r["excluded_hcc"]:
                out[int(r["hcc"])].add(int(r["excluded_hcc"]))
    return out


def _independent_hccs(n: int) -> list[int]:
    """n payment HCCs where none excludes another, each with an edit-free code."""
    h = _hierarchy()
    chosen: list[int] = []
    for hcc in sorted(h):
        if hcc == 223 or any(hcc in h[c] or c in h[hcc] for c in chosen):
            continue
        try:
            code_for(hcc)
        except LookupError:
            continue
        chosen.append(hcc)
        if len(chosen) == n:
            return chosen
    raise LookupError("not enough independent HCCs")


def _dbt(*args: str, env: dict[str, str]) -> None:
    exe = shutil.which("dbt") or str(Path(sys.prefix) / "bin" / "dbt")
    r = subprocess.run(
        [exe, *args, "--profiles-dir", str(PROJECT), "--project-dir", str(PROJECT)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory) -> Path:
    tmp = tmp_path_factory.mktemp("claims")
    sex_code, sex_cc = code_with_sex_edit(2)  # a female-only diagnosis, given to a man
    mce_code, mce_cc = code_with_mce_age_zero()  # a newborn-only diagnosis, given to an adult
    benes = [
        bene("-1", "10-Jun-1952", 2, 0),  # aged, non-dual: hierarchy + interaction
        bene("-2", "10-Jun-1972", 1, 1, dual="02"),  # disabled, full dual
        bene("-3", "10-Jun-1957", 2, 0, part_b_months=6, dual="01"),  # new enrollee, partial dual
        bene("-4", "10-Jan-1959", 1, 0, part_b_months=3),  # new enrollee, 64 on the cutoff, aged in
        bene("-5", "10-Jun-1948", 1, 0),  # 10+ payment HCCs
        bene("-6", "10-Jun-1950", 1, 0),  # edits: both codes must be ignored
        bene("-7", "10-Jun-1950", 2, 1, dual="04"),  # originally disabled woman, now aged
        bene("-8", "10-Jun-1990", 1, 1),  # HCC 223 alone: dropped
    ]
    dx = {
        "-1": [code_for(17), code_for(18), code_for(37), code_for(224)],
        "-2": [code_for(222), code_for(280), code_for(180)],
        "-3": [code_for(37)],
        "-4": [code_for(19)],
        "-5": [code_for(h) for h in _independent_hccs(11)],
        "-6": [sex_code, mce_code],
        "-7": [code_for(22), code_for(226), code_for(327)],
        "-8": [code_for(223), code_for(280)],
    }
    raw = tmp / "raw"
    write_rif(raw, benes, dx)
    land(raw, tmp / "landing")
    env = {
        **os.environ,
        "RX_CLAIMS_LANDING": str(tmp / "landing"),
        "RX_CLAIMS_DB": str(tmp / "claims.duckdb"),
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
    }
    _dbt("build", env=env)
    (tmp / "edits.txt").write_text(f"{sex_cc} {mce_cc}")
    return tmp


def scores(db: Path) -> dict[str, dict]:
    con = duckdb.connect(str(db), read_only=True)
    df = con.execute("select * from mart_risk_score").df()
    return {r["bene_id"]: r for r in df.to_dict(orient="records")}


@pytest.mark.skipif(sys.version_info < (3, 12), reason="CMS's software uses Python 3.12 f-string syntax")
def test_matches_cms_software_on_every_rule(warehouse):
    con = duckdb.connect(str(warehouse / "claims.duckdb"), read_only=True)
    ids = [r[0] for r in con.execute("select bene_id from mart_risk_score").fetchall()]
    benes, dx = cms_inputs(con, ids, 2022)
    ours = con.execute("select * from mart_risk_score").df()
    cms = run_cms(PACKAGE, benes, dx, datetime(2023, 2, 1))
    diffs = compare(ours, cms)
    assert diffs.empty, diffs.to_string()


def test_rules_have_their_intended_effect(warehouse):
    s = scores(warehouse / "claims.duckdb")
    assert s["-1"]["hccs"] == "HCC17 HCC37 HCC224"  # 17 outranks 18
    assert s["-2"]["segment"] == "COMMUNITY_FBD"
    assert s["-3"]["segment"] == "NE" and s["-4"]["segment"] == "NE"
    assert s["-5"]["hcc_count"] == 11
    sex_cc, mce_cc = (int(x) for x in (warehouse / "edits.txt").read_text().split())
    held = set((s["-6"]["hccs"] or "").split())
    assert f"HCC{sex_cc}" not in held and f"HCC{mce_cc}" not in held  # female-only and newborn-only CCs edited out
    assert s["-8"]["hccs"] == "HCC280"  # HCC 223 needs another heart failure HCC


def test_seeds_match_the_cms_package(tmp_path):
    for p in build_seeds(PACKAGE, tmp_path):
        committed = PROJECT / "seeds" / "cms_hcc_v28" / p.name
        assert p.read_text() == committed.read_text(), f"{p.name} drifted from the CMS package"


@pytest.mark.skipif(sys.version_info < (3, 12), reason="CMS's software uses Python 3.12 f-string syntax")
def test_reconcile_command_reports_zero_mismatches(warehouse, monkeypatch, tmp_path):
    from rxsentinel.claims import reconcile

    report = tmp_path / "report.json"
    argv = [
        "reconcile",
        "--db",
        str(warehouse / "claims.duckdb"),
        "--package",
        str(PACKAGE),
        "--top",
        "3",
        "--spread",
        "5",
        "--report",
        str(report),
    ]
    monkeypatch.setattr(sys, "argv", argv)
    reconcile.main()
    import json

    r = json.loads(report.read_text())
    assert r["mismatches"] == 0 and r["beneficiaries"] == 8 and r["scores_compared"] == 72


def test_cli_seeds_check_and_land(tmp_path):
    from rxsentinel.claims.__main__ import main

    assert main(["seeds", "--check"]) == 0
    write_rif(tmp_path / "raw", [bene("-1", "10-Jun-1950", 1, 0)], {"-1": ["I10"]})
    assert main(["land", "--raw", str(tmp_path / "raw"), "--out", str(tmp_path / "landing")]) == 0
    assert (tmp_path / "landing" / "_manifest.json").exists()
