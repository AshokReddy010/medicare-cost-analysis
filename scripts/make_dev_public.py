"""Generate a small SYNTHETIC dataset with exactly the schema of the public gold export.

Used by the serving dbt tests, the API tests and front-end development, so CI never needs workspace credentials
and nothing real is committed. The live app is always built from the real export (see .github/workflows/serve.yml).

    python scripts/make_dev_public.py --out data/public_dev
"""

from __future__ import annotations

import argparse
import hashlib
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

SPECIALTIES = {
    "Family Practice": (95, 0.07, 0.25),  # (cost per bene median, opioid share, brand share)
    "Internal Medicine": (110, 0.05, 0.27),
    "Nurse Practitioner": (80, 0.06, 0.24),
    "Cardiology": (240, 0.01, 0.38),
    "Psychiatry": (180, 0.01, 0.22),
    "Pain Management": (160, 0.42, 0.30),
    "Dentist": (25, 0.18, 0.08),
    "Endocrinology": (520, 0.01, 0.55),
}
STATES = ["TX", "CA", "FL", "NY", "OH", "GA", "AZ", "WA"]
YEARS = [2022, 2023, 2024]
FEATURES = [
    "cost_per_beneficiary",
    "brand_share",
    "opioid_share",
    "opioid_la_share",
    "day_supply_per_claim",
    "payments_usd",
]
REASONS = {
    "cost_per_beneficiary": "drug cost per patient far above peers",
    "brand_share": "brand-name share far above peers",
    "opioid_share": "opioid share of claims far above peers",
    "opioid_la_share": "long-acting opioid share far above peers",
    "day_supply_per_claim": "days supplied per claim far above peers",
    "payments_usd": "industry payments received far above peers",
}
DRUGS = [
    ("Eliquis", "Apixaban", False),
    ("Atorvastatin Calcium", "Atorvastatin Calcium", False),
    ("Oxycontin", "Oxycodone Hcl", True),
    ("Oxycodone-Acetaminophen", "Oxycodone Hcl/Acetaminophen", True),
    ("Jardiance", "Empagliflozin", False),
    ("Metformin Hcl", "Metformin Hcl", False),
    ("Lisinopril", "Lisinopril", False),
    ("Hydrocodone-Acetaminophen", "Hydrocodone/Acetaminophen", True),
    ("Ozempic", "Semaglutide", False),
    ("Amlodipine Besylate", "Amlodipine Besylate", False),
    ("Xarelto", "Rivaroxaban", False),
    ("Gabapentin", "Gabapentin", False),
]


def pid(i: int) -> str:
    return "RX-" + hashlib.sha256(f"dev-{i}".encode()).hexdigest()[:10].upper()


def robust_z(x: pd.Series) -> pd.Series:
    med = x.median()
    mad = (x - med).abs().median()
    return (x - med) / (1.4826 * mad) if mad else x * 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/public_dev"))
    ap.add_argument("--prescribers", type=int, default=2400)
    a = ap.parse_args()
    rng = np.random.default_rng(42)
    n = a.prescribers
    base = pd.DataFrame(
        {
            "i": range(n),
            "specialty": rng.choice(list(SPECIALTIES), n, p=[0.22, 0.2, 0.18, 0.1, 0.08, 0.06, 0.1, 0.06]),
            "state": rng.choice(STATES, n),
            "outlier": rng.random(n) < 0.02,
        }
    )
    rows = []
    for year in YEARS:
        for r in base.itertuples():
            cost_med, op_med, br_med = SPECIALTIES[r.specialty]
            k = 3.0 if r.outlier else 1.0
            claims = int(rng.lognormal(6.3, 0.6))
            benes = max(11, int(claims / rng.uniform(4, 9)))
            cpb = (
                cost_med
                * rng.lognormal(0, 0.35)
                * (2.5 if r.outlier and rng.random() < 0.6 else 1)
                * (1 + (year - 2022) * 0.04)
            )
            op = min(0.95, max(0, rng.normal(op_med, op_med * 0.35)) * (k if rng.random() < 0.7 else 1))
            rows.append(
                {
                    "prescriber_id": pid(r.i),
                    "data_year": year,
                    "specialty": r.specialty,
                    "state": r.state,
                    "total_claims": claims,
                    "total_beneficiaries": benes,
                    "total_drug_cost": cpb * benes,
                    "cost_per_beneficiary": cpb,
                    "brand_share": min(1, max(0, rng.normal(br_med, 0.08) * (1.6 if r.outlier else 1))),
                    "opioid_share": op,
                    "opioid_la_share": op * rng.uniform(0, 0.25 if not r.outlier else 0.6),
                    "day_supply_per_claim": rng.normal(42, 9) * (1.4 if r.outlier else 1),
                    "payments_usd": float(
                        rng.choice([0, 0, 0, rng.lognormal(5, 1.2), rng.lognormal(8, 1.0) if r.outlier else 50])
                    ),
                    "outlier": r.outlier,
                }
            )
    df = pd.DataFrame(rows)
    out = []
    for (_, _, _), g in df.groupby(["specialty", "state", "data_year"]):
        if len(g) < 11:  # same small-cell suppression as the real export
            continue
        g = g.copy()
        level = "state" if len(g) >= 30 else "national"
        g["peer_level"], g["peer_count"] = level, len(g)
        for f in FEATURES:
            g[f"z_{f}"] = robust_z(g[f]).astype(float)
        out.append(g)
    df = pd.concat(out)
    w = {
        "cost_per_beneficiary": 1,
        "brand_share": 1,
        "opioid_share": 1.5,
        "opioid_la_share": 1.5,
        "day_supply_per_claim": 0.5,
        "payments_usd": 1,
    }
    contrib = pd.DataFrame({f: df[f"z_{f}"].clip(0, 10) * w[f] for f in FEATURES})
    df["z_score"] = contrib.sum(axis=1) / sum(w.values())
    df["iforest_score"] = 0.4 + 0.25 * np.tanh(contrib.max(axis=1) / 4) + rng.normal(0, 0.02, len(df))
    df["reasons"] = contrib.apply(
        lambda r: "; ".join(REASONS[f] for f in r[r > 0.5].sort_values(ascending=False).index[:3]), axis=1
    )
    g = df.groupby("data_year")
    df["risk_score"] = ((g["z_score"].rank(pct=True) + g["iforest_score"].rank(pct=True)) / 2 * 100).round(2)
    df["risk_rank"] = g["risk_score"].rank(ascending=False, method="first").astype(int)
    df["excluded_after"] = df["outlier"] & (rng.random(len(df)) < 0.25) & (df["data_year"] < 2024)
    df["excluded_before"] = False
    df = df.drop(columns=["i", "outlier"], errors="ignore").drop(columns=["outlier"], errors="ignore")
    risk_dir = a.out / "risk_prescriber_year"
    risk_dir.mkdir(parents=True, exist_ok=True)
    df.drop(columns=[c for c in ["outlier"] if c in df]).to_parquet(risk_dir / "part-0.parquet", index=False)

    drows = []
    top = df[df["risk_rank"] <= 300]
    for r in top.itertuples():
        for brand, generic, opioid in DRUGS:
            if rng.random() < 0.55:
                c = int(rng.lognormal(3.5, 0.8) * (3 if opioid and r.opioid_share > 0.2 else 1))
                drows.append(
                    {
                        "prescriber_id": r.prescriber_id,
                        "data_year": r.data_year,
                        "brand_name": brand,
                        "generic_name": generic,
                        "specialty": r.specialty,
                        "state": r.state,
                        "total_claims": c,
                        "total_30day_fills": c * 1.1,
                        "total_day_supply": c * 30,
                        "total_drug_cost": c * rng.uniform(5, 400),
                        "total_beneficiaries": max(11, c // 4),
                        "ge65_suppressed": False,
                        "is_opioid": opioid,
                        "is_opioid_long_acting": brand == "Oxycontin",
                        "is_antibiotic": False,
                        "is_antipsychotic": False,
                        "is_brand": brand.split()[0] != generic.split()[0],
                    }
                )
    ddir = a.out / "prescriber_drug_year"
    ddir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(drows).to_parquet(ddir / "part-0.parquet", index=False)

    srows = []
    for spec in SPECIALTIES:
        for year in YEARS:
            shares = rng.dirichlet(np.ones(len(DRUGS)))
            for (brand, generic, _), sh in zip(DRUGS, shares, strict=True):
                srows.append(
                    {
                        "specialty": spec,
                        "data_year": year,
                        "brand_name": brand,
                        "generic_name": generic,
                        "claims": int(sh * 1e5),
                        "prescribers": int(50 + sh * 2000),
                        "drug_cost": sh * 1e7,
                        "specialty_claims": 100000,
                        "specialty_prescribers": 3000,
                        "claim_share": float(sh),
                        "prescriber_share": float(min(1, sh * 4)),
                    }
                )
    sdir = a.out / "agg_specialty_drug_share"
    sdir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(srows).to_parquet(sdir / "part-0.parquet", index=False)

    vrows = []
    for year in YEARS:
        y = df[df["data_year"] == year]
        base_rate = y["excluded_after"].mean()
        for score in ("combined", "peer_z", "isolation_forest"):
            col = {"combined": "risk_score", "peer_z": "z_score", "isolation_forest": "iforest_score"}[score]
            for k in (100, 1000):
                hits = int(y.nlargest(k, col)["excluded_after"].sum())
                p = hits / min(k, len(y))
                vrows.append(
                    {
                        "data_year": year,
                        "score": score,
                        "k": k,
                        "prescribers": len(y),
                        "positives": int(y["excluded_after"].sum()),
                        "base_rate": base_rate,
                        "hits": hits,
                        "precision_at_k": p,
                        "lift": p / base_rate if base_rate else None,
                        "validated_at": datetime(2026, 12, 19),
                    }
                )
    vdir = a.out / "risk_validation"
    vdir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(vrows).to_parquet(vdir / "part-0.parquet", index=False)

    qdir = a.out / "quality_results"
    qdir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        [
            {
                "run_id": "dev",
                "suite": "gold_risk_prescriber_year",
                "expectation": e,
                "kwargs": "{}",
                "success": True,
                "observed": "{}",
                "validated_at": datetime(2026, 12, 19),
            }
            for e in (
                "expect_compound_columns_to_be_unique",
                "expect_column_values_to_be_between",
                "expect_column_values_to_not_be_null",
            )
        ]
    ).to_parquet(qdir / "part-0.parquet", index=False)
    erows, grows = [], []
    for brand, eff in (("ELIQUIS", 0.004), ("JARDIANCE", 0.006), ("OZEMPIC", 0.009), ("XARELTO", 0.0)):
        for e in (-4, -3, -2, 0, 1, 2):
            att = eff * (1 + 0.4 * e) if e >= 0 else rng.normal(0, 0.0004)
            half = 0.0015 + 0.0004 * abs(e)
            erows.append(
                {
                    "e": e,
                    "att": att,
                    "n_treated": float(rng.integers(300, 2500)),
                    "lo": att - half,
                    "hi": att + half,
                    "brand": brand,
                }
            )
        for g in (2022, 2023, 2024):
            for t in range(2020, 2025):
                if t != g - 1:
                    grows.append(
                        {
                            "g": g,
                            "t": t,
                            "e": t - g,
                            "att": eff if t >= g else 0.0,
                            "n_treated": 400,
                            "n_control": 20000,
                            "treated_base_mean": 0.02,
                            "brand": brand,
                        }
                    )
    for name, data in (("causal_event_study", erows), ("causal_att_gt", grows)):
        d = a.out / name
        d.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(data).to_parquet(d / "part-0.parquet", index=False)

    print(f"synthetic public export: {len(df)} prescriber-years, {len(drows)} drug rows -> {a.out}")


if __name__ == "__main__":
    main()
