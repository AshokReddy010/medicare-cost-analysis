"""The causal estimator recovers a known effect on synthetic data and shows no effect before treatment."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("pyspark")
from rxsentinel.spark.causal import Panel, att_gt, estimate, event_study  # noqa: E402


def synthetic(effect: float, n_treated=400, n_control=3000, years=(2020, 2021, 2022, 2023, 2024), seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n_treated + n_control):
        treated = i < n_treated
        g = (2022 if i % 2 else 2023) if treated else 0
        stratum = "Cardiology|TX|1-5%" if i % 3 else "Cardiology|CA|0"
        level = rng.normal(0.03 if treated else 0.02, 0.005)  # treated start higher: levels may differ, trends not
        for t in years:
            y = level + 0.002 * (t - 2020) + rng.normal(0, 0.002)
            if treated and t >= g:
                y += effect * (1 + 0.5 * (t - g))
            rows.append({"npi": f"P{i}", "data_year": t, "y": y, "g": g, "stratum": stratum})
    return pd.DataFrame(rows)


def test_recovers_injected_effect_and_flat_pretrends():
    gt = att_gt(synthetic(0.01))
    es = event_study(gt).set_index("e")["att"]
    assert es.loc[0] == pytest.approx(0.01, abs=0.001)
    assert es.loc[1] == pytest.approx(0.015, abs=0.0015)
    assert all(abs(es.loc[e]) < 0.001 for e in es.index if e < -1)  # placebo pre-periods


def test_no_effect_means_interval_covers_zero():
    gt, es = estimate(Panel("X", synthetic(0.0, n_treated=150, n_control=600)), reps=60)
    row = es.set_index("e").loc[0]
    assert row["lo"] < 0 < row["hi"]


def test_small_cohorts_are_skipped():
    assert att_gt(synthetic(0.01, n_treated=20)).empty


def test_bootstrap_is_fast_on_a_large_panel():
    import time

    from rxsentinel.spark.causal import bootstrap

    big = synthetic(0.01, n_treated=4000, n_control=20000)
    t = time.time()
    ci = bootstrap(big, reps=300).set_index("e")
    assert time.time() - t < 30
    assert ci.loc[0, "lo"] < 0.01 < ci.loc[0, "hi"]
