"""The payments study end to end on Spark: staged inputs, one-pass panels, estimates and the public export, on
synthetic silver tables with a known effect."""

from __future__ import annotations

import random
import shutil
from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("pyspark")
pytest.importorskip("delta")
if shutil.which("java") is None:
    pytest.skip("Spark needs Java", allow_module_level=True)


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    import os

    root = tmp_path_factory.mktemp("causal")
    os.environ.update(RX_LOCAL="1", RX_WAREHOUSE=str(root / "wh"), RX_VOLUME_ROOT=str(root / "vol"))
    from rxsentinel.spark import causal
    from rxsentinel.spark.session import Env, get_spark

    spark = get_spark("rx-causal-tests")
    env = Env()
    env.ensure_schemas(spark)
    rnd = random.Random(5)
    drug, pay = [], []
    for i in range(900):
        npi = f"1{i:09d}"
        treated = i < 300
        g = 2022 if i % 2 else 2023
        spec, state = "Cardiology", "TX" if i % 3 else "CA"
        level = rnd.uniform(0.05, 0.15)
        for year in range(2020, 2025):
            if i % 10 == 0 and year >= 2022:
                state = "NM"  # some doctors move: they must stay one unit in the panel
            if i % 15 == 0 and year >= 2023:
                spec = "Internal Medicine"  # some are re-classified to a specialty where the brand is not eligible
            total = 400
            share = level + 0.005 * (year - 2020) + (0.06 if treated and year >= g else 0.0) + rnd.gauss(0, 0.005)
            eliquis = max(0, int(total * share))
            drug.append((npi, year, "Eliquis", "Apixaban", spec, state, eliquis))
            drug.append((npi, year, "Metoprolol", "Metoprolol", spec, state, total - eliquis))
        if treated:
            pay.append(
                (
                    f"P{i}",
                    g,
                    npi,
                    "Covered Recipient Physician",
                    state,
                    "M1",
                    "Maker",
                    Decimal(150),
                    date(g, 5, 1),
                    1,
                    "In-kind",
                    "Food and Beverage",
                    "Drug",
                    "ELIQUIS",
                    None,
                    "NEW",
                )
            )
    spark.createDataFrame(
        drug,
        "npi string, data_year int, brand_name string, generic_name string, specialty string, "
        "state string, total_claims bigint",
    ).write.format("delta").saveAsTable("rx_silver.prescriber_drug_year")
    spark.createDataFrame(
        pay,
        """payment_id string, program_year int, npi string, recipient_type string,
        recipient_state string, manufacturer_id string, manufacturer_name string, amount_usd decimal(18,2),
        payment_date date, payments_in_total int, form string, nature string, product_type_1 string,
        product_name_1 string, product_ndc_1 string, change_type string""",
    ).write.format("delta").saveAsTable("rx_silver.payments")
    es = causal.run(spark, env, reps=50)
    yield spark, env, es
    spark.stop()


def test_recovers_the_planted_effect(result):
    _, _, es = result
    e = es[es.brand == "ELIQUIS"].set_index("e")
    assert e.loc[0, "att"] == pytest.approx(0.06, abs=0.01)
    assert e.loc[0, "lo"] > 0
    assert all(abs(e.loc[k, "att"]) < 0.01 for k in e.index if k < -1)


def test_writes_the_public_export(result):
    spark, env, _ = result
    out = spark.read.parquet(f"{env.volume_root}/exports/public/causal_event_study")
    assert {"brand", "e", "att", "lo", "hi"} <= set(out.columns) and out.count() > 0
