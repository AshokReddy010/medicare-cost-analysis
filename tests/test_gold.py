"""Gold-layer tests on synthetic silver tables where the right answer is known: one prescriber is an extreme
opioid outlier and is excluded the following year."""

from __future__ import annotations

import random
import shutil
from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("pyspark")
pytest.importorskip("delta")
pytest.importorskip("sklearn")
if shutil.which("java") is None:
    pytest.skip("Spark needs Java", allow_module_level=True)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    import os

    root = tmp_path_factory.mktemp("gold")
    os.environ.update(RX_LOCAL="1", RX_WAREHOUSE=str(root / "wh"), RX_VOLUME_ROOT=str(root / "vol"))
    from rxsentinel.spark import gold
    from rxsentinel.spark.session import Env, get_spark

    spark = get_spark("rx-gold-tests")
    env = Env()
    env.ensure_schemas(spark)
    rnd = random.Random(1)

    py_rows, drug_rows, pay_rows = [], [], []
    npis = [f"1{n:09d}" for n in range(1, 241)]
    outlier = npis[0]
    for year in (2022, 2023):
        for i, npi in enumerate(npis):
            state = "TX" if i < 160 else "OK"  # OK has 80 peers, TX 160
            claims = rnd.randint(400, 600)
            opioid = int(claims * (0.62 if npi == outlier else rnd.uniform(0.02, 0.08)))
            la = int(opioid * (0.5 if npi == outlier else rnd.uniform(0.0, 0.1)))
            cost = claims * rnd.uniform(60, 80) * (3 if npi == outlier else 1)
            py_rows.append(
                (
                    npi,
                    year,
                    "I",
                    "Doe",
                    "A",
                    "MD",
                    "Family Practice",
                    "City",
                    state,
                    "75001",
                    1.0,
                    claims,
                    Decimal(f"{cost:.2f}"),
                    200,
                    claims * 30,
                    int(claims * 0.2),
                    int(claims * 0.8),
                    opioid,
                    la,
                    5,
                    0,
                    72.0,
                    1.1,
                )
            )
            drug_rows.append(
                (
                    npi,
                    year,
                    "Oxycontin",
                    "Oxycodone Hcl",
                    "Family Practice",
                    state,
                    opioid,
                    1.0 * opioid,
                    opioid * 30,
                    Decimal(opioid * 40),
                    20,
                    False,
                    "x",
                )
            )
        pay_rows.append(
            (
                f"P{year}",
                year,
                outlier,
                "Covered Recipient Physician",
                "TX",
                "M1",
                "Maker",
                Decimal(25000),
                date(year, 6, 1),
                1,
                "Cash",
                "Speaker fee",
                "Drug",
                "OXYCONTIN",
                None,
                "NEW",
            )
        )

    spark.createDataFrame(
        py_rows,
        """npi string, data_year int, entity_code string, last_or_org_name string,
        first_name string, credentials string, specialty string, city string, state string, zip5 string, ruca double,
        total_claims bigint, total_drug_cost decimal(18,2), total_beneficiaries bigint, total_day_supply bigint,
        brand_claims bigint, generic_claims bigint, opioid_claims bigint, opioid_la_claims bigint,
        antibiotic_claims bigint, antipsychotic_65plus_claims bigint, bene_avg_age double, bene_avg_risk_score double""",
    ).write.format("delta").saveAsTable("rx_silver.prescriber_year")
    spark.createDataFrame(
        drug_rows,
        """npi string, data_year int, brand_name string, generic_name string,
        specialty string, state string, total_claims bigint, total_30day_fills double, total_day_supply bigint,
        total_drug_cost decimal(18,2), total_beneficiaries bigint, ge65_suppressed boolean, _source_sha256 string""",
    ).write.format("delta").saveAsTable("rx_silver.prescriber_drug_year")
    spark.createDataFrame(
        pay_rows,
        """payment_id string, program_year int, npi string, recipient_type string,
        recipient_state string, manufacturer_id string, manufacturer_name string, amount_usd decimal(18,2),
        payment_date date, payments_in_total int, form string, nature string, product_type_1 string,
        product_name_1 string, product_ndc_1 string, change_type string""",
    ).write.format("delta").saveAsTable("rx_silver.payments")
    spark.createDataFrame(
        [("Oxycontin", "Oxycodone Hcl", 2023, True, True, False, False, 1000)],
        """brand_name string, generic_name string, data_year int, is_opioid boolean,
        is_opioid_long_acting boolean, is_antibiotic boolean, is_antipsychotic boolean, national_prescribers bigint""",
    ).write.format("delta").saveAsTable("rx_silver.drug_class")
    spark.createDataFrame(
        [(outlier, date(2024, 3, 1)), (npis[5], date(2020, 1, 1))], "npi string, exclusion_date date"
    ).write.format("delta").saveAsTable("rx_silver.exclusions")

    gold.run(spark, env, "t-gold")
    yield spark, outlier, npis
    spark.stop()


def test_outlier_ranks_first_with_reasons(built):
    spark, outlier, _ = built
    top = spark.sql(
        "select * from rx_gold.risk_prescriber_year where data_year = 2023 order by risk_rank limit 1"
    ).first()
    assert top.npi == outlier and top.risk_score > 99
    assert "opioid share of claims far above peers" in top.reasons
    assert len(top.reasons) <= 3


def test_peer_groups_fall_back_to_national_when_small(built):
    spark, _, npis = built
    levels = {
        r.state: r.peer_level
        for r in spark.sql("select distinct state, peer_level from rx_gold.risk_prescriber_year").collect()
    }
    assert levels == {"TX": "state", "OK": "state"}  # both have >= 30 peers
    bench = spark.sql("select * from rx_gold.agg_peer_benchmarks where peer_level = 'national'").count()
    assert bench == 2  # one specialty x two years


def test_labels_respect_time(built):
    spark, outlier, npis = built
    lab = {
        (r.npi, r.data_year): (r.excluded_after, r.excluded_before)
        for r in spark.sql(
            "select npi, data_year, excluded_after, excluded_before from rx_gold.risk_prescriber_year"
        ).collect()
    }
    assert lab[(outlier, 2023)] == (True, False)
    assert lab[(npis[5], 2023)] == (False, True)  # excluded before the feature year: not a positive


def test_validation_reports_precision_and_lift(built):
    spark, _, _ = built
    v = spark.sql(
        "select * from rx_gold.risk_validation where data_year = 2023 and score = 'combined' and k = 100"
    ).first()
    assert v.positives == 1 and v.hits == 1 and v.precision_at_k == pytest.approx(0.01)
    assert v.lift == pytest.approx(0.01 / (1 / v.prescribers))


def test_payments_flow_into_features(built):
    spark, outlier, _ = built
    f = spark.sql(
        f"select payments_usd from rx_gold.fct_prescriber_year where npi = '{outlier}' and data_year = 2023"
    ).first()
    assert f.payments_usd == pytest.approx(25000.0)
    d = spark.sql("select is_opioid, is_brand from rx_gold.fct_prescriber_drug_year limit 1").first()
    assert d.is_opioid is True and d.is_brand is True


def test_public_export_is_deidentified(built, tmp_path_factory):
    import os

    spark, outlier, _ = built
    root = os.environ["RX_VOLUME_ROOT"]
    pub = spark.read.parquet(f"{root}/exports/public/risk_prescriber_year")
    assert "npi" not in pub.columns and "first_exclusion_date" not in pub.columns
    ids = [r.prescriber_id for r in pub.select("prescriber_id").distinct().collect()]
    assert all(i.startswith("RX-") and len(i) == 13 for i in ids) and outlier not in "".join(ids)
    assert pub.groupBy("specialty", "state", "data_year").count().where("count < 11").count() == 0
    drugs = spark.read.parquet(f"{root}/exports/public/prescriber_drug_year")
    assert "npi" not in drugs.columns
    # the same prescriber gets the same pseudonym in both files, and across runs (salt is stored)
    assert set(r.prescriber_id for r in drugs.select("prescriber_id").distinct().collect()) <= set(ids)
    from rxsentinel.spark.gold import _salt
    from rxsentinel.spark.session import Env

    assert _salt(spark, Env()) == _salt(spark, Env())


def test_causal_pipeline_runs_end_to_end_on_spark(built):
    from rxsentinel.spark import causal
    from rxsentinel.spark.session import Env

    spark, _, _ = built
    es = causal.run(spark, Env(), reps=5)  # two years only: no valid cohort, so no estimates, and no error
    assert es.empty or set(es.columns) >= {"e", "att", "brand"}
    assert spark.catalog.tableExists("rx_ops._causal_totals")


def test_payments_are_scored_even_when_most_peers_received_none(built):
    spark, outlier, npis = built
    z = {
        r.npi: r.z_payments_usd
        for r in spark.sql(
            "select npi, z_payments_usd from rx_gold.risk_prescriber_year where data_year = 2023"
        ).collect()
    }
    assert z[outlier] is not None and z[outlier] > 3  # MAD is 0 here; the mean-deviation fallback still scores it
    assert z[npis[100]] is not None and z[npis[100]] <= 0
