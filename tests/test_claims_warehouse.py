"""The claims warehouse end to end on hand-built RIF files: landing contracts, adherence populations and
exclusions, PMPM, and the FHIR export's references.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import duckdb
import pytest

from rxsentinel.claims.fhir import export
from rxsentinel.claims.land import ChecksumError, ContractError, land, verify
from tests.claims_fixtures import bene, fill, write_rif
from tests.test_claims_hcc import _dbt

ATORVASTATIN = "00093505810"
METFORMIN = "00087092105"
INSULIN = "00002751001"
LISINOPRIL = "00006010607"
ENTRESTO = "00078065967"


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory) -> Path:
    tmp = tmp_path_factory.mktemp("claims_wh")
    ids = ["-11", "-12", "-13", "-14", "-15", "-16", "-17", "-18"]
    benes = [bene(i, "10-Jun-1950", 1, 0) for i in ids if i != "-18"] + [bene("-18", "10-Jun-1950", 1, 0, esrd=True)]
    pde = [
        fill("-1", "-11", "01-Jan-2022", ATORVASTATIN, 30),
        fill("-2", "-11", "01-Mar-2022", ATORVASTATIN, 30),
        fill("-3", "-12", "01-Jan-2022", METFORMIN, 90),
        fill("-4", "-12", "01-Apr-2022", METFORMIN, 90),
        fill("-5", "-12", "01-May-2022", INSULIN, 30),
        fill("-6", "-13", "01-Jan-2022", LISINOPRIL, 90),
        fill("-7", "-13", "01-Apr-2022", LISINOPRIL, 90),
        fill("-8", "-13", "01-Jun-2022", ENTRESTO, 30),
        fill("-9", "-14", "01-Jan-2022", ATORVASTATIN, 90),
        fill("-10", "-15", "01-Nov-2022", ATORVASTATIN, 30),
        fill("-11", "-15", "15-Nov-2022", ATORVASTATIN, 30),
        fill("-12", "-16", "01-Jan-2022", ATORVASTATIN, 90),
        fill("-13", "-16", "01-Apr-2022", ATORVASTATIN, 90),
        # -17 fills 90 days twice and spends 10 days in hospital in between: those days leave the denominator
        fill("-14", "-17", "01-Jan-2022", ATORVASTATIN, 180),
        fill("-15", "-17", "01-Jul-2022", ATORVASTATIN, 180),
        fill("-16", "-18", "01-Jan-2022", ATORVASTATIN, 90),
        fill("-17", "-18", "01-Apr-2022", ATORVASTATIN, 90),
    ]
    stays = [{"bene_id": "-17", "start": "01-Feb-2022", "end": "10-Feb-2022"}]
    write_rif(tmp / "raw", benes, {i: ["I10"] for i in ids}, pde=pde, stays=stays, hospice=["-16"])
    land(tmp / "raw", tmp / "landing")
    env = {
        **os.environ,
        "RX_CLAIMS_LANDING": str(tmp / "landing"),
        "RX_CLAIMS_DB": str(tmp / "claims.duckdb"),
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
    }
    _dbt("build", env=env)
    return tmp


def adherence(db: Path) -> dict[tuple[str, str], dict]:
    df = duckdb.connect(str(db), read_only=True).execute("select * from mart_adherence").df()
    return {(r["bene_id"], r["measure"]): r for r in df.to_dict(orient="records")}


def test_adherence_population_and_exclusions(warehouse):
    a = adherence(warehouse / "claims.duckdb")
    assert a[("-11", "statins")]["status"] == "eligible"
    assert a[("-12", "diabetes")]["status"] == "insulin use"
    assert a[("-13", "ras")]["status"] == "sacubitril/valsartan use"
    assert a[("-14", "statins")]["status"] == "fewer than two fills"
    assert a[("-15", "statins")]["status"] == "treatment period under 91 days"
    assert a[("-16", "statins")]["status"] == "hospice"
    assert a[("-18", "statins")]["status"] == "ESRD or dialysis"


def test_pdc_values(warehouse):
    a = adherence(warehouse / "claims.duckdb")
    # two 30-day fills over a 365-day treatment period
    assert a[("-11", "statins")]["covered_days"] == 60 and a[("-11", "statins")]["pdc"] == round(60 / 365, 4)
    assert not a[("-11", "statins")]["adherent"]
    # a full year of supply; the 10 hospital days leave the denominator and the supply carries past them
    r = a[("-17", "statins")]
    assert r["adjusted_period_days"] == 355 and r["covered_days"] == 355 and r["adherent"]


def test_every_dbt_test_passed_and_marts_exist(warehouse):
    con = duckdb.connect(str(warehouse / "claims.duckdb"), read_only=True)
    assert con.execute("select count(*) from mart_member_year").fetchone()[0] == 8
    assert con.execute("select count(*) from mart_pmpm").fetchone()[0] >= 1


def test_fhir_export_references_resolve(warehouse, tmp_path):
    counts = export(
        warehouse / "claims.duckdb", warehouse / "landing", tmp_path, members=50, year_from=2022, year_to=2022
    )
    assert counts["Patient"] == 8 and counts["ExplanationOfBenefit"] > 0

    def load(name):
        return [json.loads(line) for line in (tmp_path / f"{name}.ndjson").read_text().splitlines()]

    patients = {f"Patient/{p['id']}" for p in load("Patient")}
    coverages = {f"Coverage/{c['id']}" for c in load("Coverage")}
    for e in load("ExplanationOfBenefit"):
        assert e["patient"]["reference"] in patients
        assert all(i["coverage"]["reference"] in coverages for i in e["insurance"])
        assert e["status"] == "active" and e["outcome"] == "complete"
        for d in e.get("diagnosis", []):
            code = d["diagnosisCodeableConcept"]["coding"][0]["code"]
            assert "." in code or len(code) == 3  # ICD-10-CM in published form
    pharmacy = [e for e in load("ExplanationOfBenefit") if e["type"]["coding"][0]["code"] == "pharmacy"]
    assert pharmacy and all(e["item"][0]["productOrService"]["coding"][0]["system"].endswith("/ndc") for e in pharmacy)


def test_checksum_mismatch_stops_the_build(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("changed")
    with pytest.raises(ChecksumError):
        verify(p, "0" * 64)


def test_missing_required_column_stops_landing(tmp_path):
    write_rif(tmp_path / "raw", [bene("-1", "10-Jun-1950", 1, 0)], {})
    pde = tmp_path / "raw" / "pde.csv"
    header, *rest = pde.read_text().splitlines()
    pde.write_text("\n".join([header.replace("DAYS_SUPLY_NUM", "DAYS_SUPPLY"), *rest]) + "\n")
    with pytest.raises(ContractError, match="DAYS_SUPLY_NUM"):
        land(tmp_path / "raw", tmp_path / "landing")


def test_fhir_command(warehouse, tmp_path, monkeypatch, capsys):
    import sys

    from rxsentinel.claims import fhir

    argv = [
        "fhir",
        "--db",
        str(warehouse / "claims.duckdb"),
        "--landing",
        str(warehouse / "landing"),
        "--out",
        str(tmp_path),
        "--members",
        "3",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    fhir.main()
    assert json.loads(capsys.readouterr().out)["Patient"] == 3
    assert json.loads((tmp_path / "_export.json").read_text())["members"] == 3
