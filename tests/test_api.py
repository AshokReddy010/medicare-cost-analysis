"""API contract tests on the synthetic public export, built through the real serving dbt project."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("fastapi")
if shutil.which("dbt") is None:
    pytest.skip("dbt not installed", allow_module_level=True)


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("serve")
    pub, db = tmp / "public", tmp / "serving.duckdb"
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "make_dev_public.py"), "--out", str(pub), "--prescribers", "1200"],
        check=True,
        capture_output=True,
    )
    env = {**os.environ, "RX_PUBLIC_DIR": str(pub), "RX_SERVING_DB": str(db), "DO_NOT_TRACK": "1"}
    r = subprocess.run(
        ["dbt", "build", "--profiles-dir", "."], cwd=ROOT / "serving", env=env, capture_output=True, text=True
    )
    assert r.returncode == 0, r.stdout[-3000:]
    os.environ["RX_SERVING_DB"] = str(db)
    import importlib

    import rxsentinel.api.app as appmod

    importlib.reload(appmod)
    from fastapi.testclient import TestClient

    return TestClient(appmod.app)


def test_health_and_meta(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["years"] == [2022, 2023, 2024]
    m = client.get("/api/meta").json()
    assert set(m["features"]) == {
        "cost_per_beneficiary",
        "brand_share",
        "opioid_share",
        "opioid_la_share",
        "day_supply_per_claim",
        "payments_usd",
    }
    assert m["reasons"] and all("far above peers" in r for r in m["reasons"])


def test_summary_numbers_are_consistent(client):
    s = client.get("/api/summary?year=2023").json()["summary"]
    assert 0 < s["prescribers_flagged"] < s["prescribers_scored"]
    assert s["flagged_cost_share"] == pytest.approx(s["flagged_drug_cost"] / s["drug_cost"])
    assert client.get("/api/summary?year=1999").status_code == 404


def test_worklist_filters_sort_and_page(client):
    first = client.get("/api/worklist?flagged_only=false&page_size=10").json()
    assert first["total"] > 100 and len(first["items"]) == 10
    ranks = [i["risk_rank"] for i in first["items"]]
    assert ranks == sorted(ranks)
    p2 = client.get("/api/worklist?flagged_only=false&page_size=10&page=2").json()
    assert {i["prescriber_id"] for i in p2["items"]}.isdisjoint({i["prescriber_id"] for i in first["items"]})
    tx = client.get("/api/worklist?flagged_only=false&state=tx&specialty=Family%20Practice").json()
    assert tx["items"] and all(i["state"] == "TX" and i["specialty"] == "Family Practice" for i in tx["items"])
    by_cost = client.get("/api/worklist?flagged_only=false&sort=cost").json()["items"]
    costs = [i["total_drug_cost"] for i in by_cost]
    assert costs == sorted(costs, reverse=True)
    flagged = client.get("/api/worklist").json()
    assert all(i["risk_score"] >= 99 for i in flagged["items"])


def test_worklist_rejects_bad_input(client):
    assert client.get("/api/worklist?sort=drop_table").status_code == 422
    assert client.get("/api/worklist?page_size=1000").status_code == 422
    assert client.get("/api/worklist?state=TEXAS").status_code == 422
    # SQL in a filter value is just a value: no rows, no error
    r = client.get("/api/worklist?specialty=x'%20or%201=1--")
    assert r.status_code == 200 and r.json()["total"] == 0


def test_dossier_distribution_and_drugs(client):
    top = client.get("/api/worklist").json()["items"][0]["prescriber_id"]
    d = client.get(f"/api/prescribers/{top}").json()
    assert d["current"]["risk_rank"] == 1 and len(d["features"]) == 6
    assert d["reasons"] and all(0 <= (f["percentile"] or 0) <= 1 for f in d["features"])
    dist = client.get(f"/api/prescribers/{top}/distribution?feature=opioid_share&bins=20").json()
    assert len(dist["bins"]) == 20 and sum(b["n"] for b in dist["bins"]) == dist["peers"]
    assert client.get(f"/api/prescribers/{top}/distribution?feature=npi").status_code == 422
    drugs = client.get(f"/api/prescribers/{top}/drugs").json()
    assert drugs["items"] and abs(sum(r["claim_share"] for r in drugs["items"]) - 1) < 1e-6
    assert client.get("/api/prescribers/RX-0000000000").status_code == 404


def test_search_and_public_payload_has_no_identifiers(client):
    top = client.get("/api/worklist").json()["items"][0]["prescriber_id"]
    hits = client.get(f"/api/search?q={top[3:9].lower()}").json()
    assert hits and hits[0]["prescriber_id"] == top
    body = client.get(f"/api/prescribers/{top}").text.lower()
    for forbidden in ('"npi"', "first_name", "last_name", '"city"', "zip"):
        assert forbidden not in body


def test_validation_and_quality(client):
    v = client.get("/api/validation").json()["rows"]
    assert {r["score"] for r in v} == {"combined", "peer_z", "isolation_forest"}
    q = client.get("/api/quality").json()["expectations"]
    assert q and all("success" in e for e in q)


def test_study_returns_event_studies(client):
    s = client.get("/api/study").json()["brands"]
    assert s and all(b["points"] for b in s)
    effects = [b["avg_post_att"] for b in s]
    assert effects == sorted(effects, reverse=True)
    assert all(-1 not in [p["event_time"] for p in b["points"]] for b in s)  # the base year is not estimated


def test_reason_text_matches_gold():
    pytest.importorskip("pyspark")
    from rxsentinel.api.app import REASON_TEXT
    from rxsentinel.spark.gold import FEATURES

    assert sorted(REASON_TEXT) == sorted(r for _, r in FEATURES.values())


def test_prescriber_lookup_matches_the_full_table(client):
    """The sorted lookup mart and the peer-group reads return exactly the rows a full scan would."""
    import duckdb

    con = duckdb.connect(os.environ["RX_SERVING_DB"], read_only=True)
    pid, years = con.execute(
        "select prescriber_id, count(*) from mart_prescriber_year group by 1 order by 2 desc, 1 limit 1"
    ).fetchall()[0]
    con.close()
    p = client.get(f"/api/prescribers/{pid}").json()
    assert len(p["history"]) == years
    assert [h["data_year"] for h in p["history"]] == sorted(h["data_year"] for h in p["history"])
    found = client.get(f"/api/search?q={pid[3:9]}").json()
    assert pid in {r["prescriber_id"] for r in found}
    d = client.get(f"/api/prescribers/{pid}/distribution?feature=brand_share").json()
    assert d["year"] == p["year"] and sum(b["n"] for b in d["bins"]) <= d["peers"]
