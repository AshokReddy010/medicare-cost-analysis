"""End-to-end Spark tests on the committed fixtures (real rows, PII blanked): bronze exactly-once loading, silver
typing and quarantine, and the Oracle migration path (incremental extracts → SCD2 → reconciliation)."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest

pytest.importorskip("pyspark")
pytest.importorskip("delta")
if shutil.which("java") is None:
    pytest.skip("Spark needs Java", allow_module_level=True)

import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

from rxsentinel.legacy.extract import SCHEMAS  # noqa: E402
from rxsentinel.legacy.schema import CHECKSUM_COLUMNS  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "landing"


@pytest.fixture(scope="module")
def spark_env(tmp_path_factory):
    import os

    root = tmp_path_factory.mktemp("rx")
    vol = root / "volume"
    shutil.copytree(FIXTURES, vol)
    for m in vol.rglob("_manifests/*/*.json"):  # fixtures are marked as samples; bronze skips samples
        d = json.loads(m.read_text())
        d["sample"] = False
        m.write_text(json.dumps(d))
    os.environ.update(RX_LOCAL="1", RX_WAREHOUSE=str(root / "wh"), RX_VOLUME_ROOT=str(vol))
    from rxsentinel.spark.session import Env, get_spark

    spark = get_spark("rx-tests")
    yield spark, Env(), vol
    spark.stop()


def test_bronze_loads_each_file_once(spark_env):
    from rxsentinel.spark import bronze

    spark, env, _ = spark_env
    first = bronze.run(spark, env)
    assert all(n > 0 for n in first.values()), first
    assert bronze.run(spark, env) == {s: 0 for s in first}, "a second run must load nothing"
    audit = spark.table(env.table("rx_ops", "load_audit")).count()
    assert audit == 5


def test_silver_types_and_quarantines(spark_env):
    from rxsentinel.spark import silver

    spark, env, _ = spark_env
    silver.build_exclusions(spark, env, "t1")
    silver.build_prescriber_year(spark, env, "t1")
    silver.build_payments(spark, env, "t1")
    drug = silver.build_prescriber_drug_year(spark, env, "t1")

    assert dict(drug.dtypes)["total_drug_cost"] == "decimal(18,2)"
    assert drug.where("npi is null or generic_name is null").count() == 0
    dupes = drug.groupBy("npi", "data_year", "brand_name", "generic_name").count().where("count > 1").count()
    assert dupes == 0

    exc = spark.table(env.table("rx_silver", "exclusions"))
    assert "birth_year" in exc.columns and not {"dob", "address", "zip", "DOB"} & set(exc.columns)
    assert exc.where("npi = '0000000000'").count() == 0

    pay = spark.table(env.table("rx_silver", "payments"))
    assert pay.where("recipient_type not like 'Covered Recipient%'").count() == 0
    assert pay.where("amount_usd < 0").count() == 0


def test_npi_check_digit(spark_env):
    from rxsentinel.spark.silver import npi_is_valid

    spark, _, _ = spark_env
    rows = spark.createDataFrame([("1234567893",), ("1234567890",), ("0000000000",), ("12345",), (None,)], "npi string")
    got = [r.ok for r in rows.selectExpr(f"coalesce({npi_is_valid('npi')}, false) as ok").collect()]
    assert got == [True, False, False, False, False]


def _oracle_checksum(rows):
    total = 0
    for r in rows:
        s = "|".join((r.get(c) or "") for c in CHECKSUM_COLUMNS)
        total += int(hashlib.md5(s.encode()).hexdigest()[:8], 16)
    return total


def _write_extract(vol: Path, tag: str, wm_from: str, wm_to: str, providers, locations, specialties, current):
    folder = vol / "oracle_provider" / f"extract={tag}"
    folder.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, rows in {"provider": providers, "provider_location": locations, "specialty": specialties}.items():
        schema = SCHEMAS[name]
        table = pa.table([[r[f.name] for r in rows] for f in schema], schema=schema)
        pq.write_table(table, folder / f"{name}.parquet")
        files[name] = f"oracle_provider/extract={tag}/{name}.parquet"
    m = {
        "source": "oracle_provider",
        "watermark_from": wm_from,
        "watermark_to": wm_to,
        "rows": {"provider": len(providers), "provider_location": len(locations), "specialty": len(specialties)},
        "reconciliation": {
            "rows": len(current),
            "distinct_npi": len({c["NPI"] for c in current}),
            "active": sum(c["ACTIVE_FLAG"] == "Y" for c in current),
            "checksum": _oracle_checksum(current),
        },
        "files": files,
        "extracted_at": wm_to,
    }
    (vol / "_manifests" / "oracle_provider").mkdir(parents=True, exist_ok=True)
    (vol / "_manifests" / "oracle_provider" / f"{tag}.json").write_text(json.dumps(m))


def _prov(pid, npi, last, spec_id, active, ts):
    return {
        "PROVIDER_ID": pid,
        "NPI": npi,
        "ENTITY_CD": "I",
        "LAST_ORG_NAME": last,
        "FIRST_NAME": "A",
        "MIDDLE_INITIAL": None,
        "CREDENTIALS": "MD",
        "SPECIALTY_ID": spec_id,
        "SPECIALTY_SRC": "Claim-Specialty",
        "ACTIVE_FLAG": active,
        "CREATED_TS": datetime(2021, 1, 15, 2),
        "LAST_UPDATED_TS": ts,
    }


def test_legacy_migration_scd2_and_reconciliation(spark_env):
    from rxsentinel.spark import silver
    from rxsentinel.spark.quality import QualityError

    spark, env, vol = spark_env
    t1, t2 = datetime(2021, 1, 15, 2), datetime(2022, 1, 15, 2)
    spec = [
        {"SPECIALTY_ID": 1, "SPECIALTY_DESC": "Internal Medicine", "CREATED_TS": t1},
        {"SPECIALTY_ID": 2, "SPECIALTY_DESC": "Cardiology", "CREATED_TS": t2},
    ]

    def cur(npi, last, spec_desc, city, active):
        return {
            "NPI": npi,
            "ENTITY_CD": "I",
            "LAST_ORG_NAME": last,
            "FIRST_NAME": "A",
            "MIDDLE_INITIAL": None,
            "CREDENTIALS": "MD",
            "SPECIALTY_DESC": spec_desc,
            "CITY": city,
            "STATE_CD": "TX",
            "ZIP5": "78701",
            "ACTIVE_FLAG": active,
        }

    # extract 1: two providers appear
    _write_extract(
        vol,
        "2021-01-15T020000",
        "1900-01-01T00:00:00",
        "2021-01-15T02:00:00",
        [_prov(1, "1234567893", "Smith", 1, "Y", t1), _prov(2, "1003000126", "Jones", 1, "Y", t1)],
        [
            {"PROVIDER_ID": 1, "CITY": "Austin", "STATE_CD": "TX", "ZIP5": "78701", "LAST_UPDATED_TS": t1},
            {"PROVIDER_ID": 2, "CITY": "Austin", "STATE_CD": "TX", "ZIP5": "78701", "LAST_UPDATED_TS": t1},
        ],
        spec[:1],
        [
            cur("1234567893", "Smith", "Internal Medicine", "Austin", "Y"),
            cur("1003000126", "Jones", "Internal Medicine", "Austin", "Y"),
        ],
    )
    assert silver.apply_legacy_extracts(spark, env) == 1

    # extract 2: provider 1 changes specialty and city; provider 2 is soft-deleted
    _write_extract(
        vol,
        "2022-01-15T020000",
        "2021-01-15T02:00:00",
        "2022-01-15T02:00:00",
        [_prov(1, "1234567893", "Smith", 2, "Y", t2), _prov(2, "1003000126", "Jones", 1, "N", t2)],
        [{"PROVIDER_ID": 1, "CITY": "Dallas", "STATE_CD": "TX", "ZIP5": "78701", "LAST_UPDATED_TS": t2}],
        spec,
        [
            cur("1234567893", "Smith", "Cardiology", "Dallas", "Y"),
            cur("1003000126", "Jones", "Internal Medicine", "Austin", "N"),
        ],
    )
    assert silver.apply_legacy_extracts(spark, env) == 1
    assert silver.apply_legacy_extracts(spark, env) == 0, "applied extracts are not re-applied"

    h = spark.table(env.table("rx_silver", "provider_history"))
    smith = h.where("npi = '1234567893'").orderBy("valid_from").collect()
    assert [(r.specialty_desc, r.city, r.is_current) for r in smith] == [
        ("Internal Medicine", "Austin", False),
        ("Cardiology", "Dallas", True),
    ]
    assert smith[0].valid_to == smith[1].valid_from
    assert h.where("is_current").count() == 2

    # a tampered manifest must fail reconciliation
    with pytest.raises(QualityError, match="does not reconcile"):
        silver.reconcile(spark, env, {"rows": 2, "distinct_npi": 2, "active": 1, "checksum": 1})


def test_great_expectations_suite_records_results_and_fails_loudly(spark_env):
    from rxsentinel.spark.quality import QualityError, Suite, run_suite

    spark, env, _ = spark_env
    drug = spark.table(env.table("rx_silver", "prescriber_drug_year"))
    ok = (
        Suite("silver_prescriber_drug_year")
        .expect("expect_column_values_to_not_be_null", column="npi")
        .expect("expect_column_values_to_be_between", column="total_claims", min_value=1)
        .expect("expect_compound_columns_to_be_unique", column_list=["npi", "data_year", "brand_name", "generic_name"])
    )
    res = run_suite(spark, env, drug, ok, "t1")
    assert res["failed"] == [] and res["passed"] == 3

    bad = Suite("deliberately_failing").expect("expect_column_values_to_be_between", column="total_claims", max_value=0)
    with pytest.raises(QualityError, match="deliberately_failing"):
        run_suite(spark, env, drug, bad, "t1")
    results = spark.table(env.table("rx_ops", "quality_results"))
    assert results.where("not success").count() == 1 and results.count() == 4


def test_numbers_cast_safely(spark_env):
    from rxsentinel.spark.silver import num

    spark, _, _ = spark_env
    df = spark.createDataFrame([("9533.0",), ("12",), ("*",), ("",), ("4.5",), ("abc",)], "v string")
    got = [tuple(r) for r in df.select(num("v", "bigint").alias("i"), num("v", "decimal(18,2)").alias("d")).collect()]
    assert [g[0] for g in got] == [9533, 12, None, None, None, None]
    assert [None if g[1] is None else float(g[1]) for g in got] == [9533.0, 12.0, None, None, 4.5, None]


def test_silver_rebuilds_only_when_bronze_changes(spark_env, caplog):
    from rxsentinel.spark import silver

    spark, env, _ = spark_env
    silver.run(spark, env, "r1", force=True)
    caplog.set_level("INFO")
    silver.run(spark, env, "r2")
    assert "bronze unchanged" in caplog.text
    states = spark.table(env.table("rx_ops", "silver_state")).count()
    assert states == 1  # the skipped run did not record a new build
