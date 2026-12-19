"""Legacy-system tests that need no Oracle: row cleaning, seed ordering, and — the important one — that the
Spark checksum used in silver computes exactly what the Oracle SQL computes."""

from __future__ import annotations

import hashlib
import shutil

import pytest

from rxsentinel.legacy.schema import CHECKSUM_COLUMNS, oracle_checksum_sql, spark_checksum_expr
from rxsentinel.legacy.seed import SeedOrderError, apply_year, clean_row, system_ts


def oracle_semantics_checksum(rows: list[dict[str, str | None]]) -> int:
    """What Oracle computes: '' is NULL, NVL(x, '') is '', values joined with '|', MD5, first 8 hex digits."""
    total = 0
    for r in rows:
        s = "|".join((r.get(c) or "") for c in CHECKSUM_COLUMNS)
        total += int(hashlib.md5(s.encode("utf-8")).hexdigest()[:8].upper(), 16)
    return total


ROWS = [
    {
        "NPI": "1003000126",
        "ENTITY_CD": "I",
        "LAST_ORG_NAME": "Enkeshafi",
        "FIRST_NAME": "Ardalan",
        "MIDDLE_INITIAL": None,
        "CREDENTIALS": "M.D.",
        "SPECIALTY_DESC": "Internal Medicine",
        "CITY": "Bethesda",
        "STATE_CD": "MD",
        "ZIP5": "20814",
        "ACTIVE_FLAG": "Y",
    },
    {
        "NPI": "1053753350",
        "ENTITY_CD": "I",
        "LAST_ORG_NAME": "Tadang",
        "FIRST_NAME": "Brian",
        "MIDDLE_INITIAL": "",
        "CREDENTIALS": None,
        "SPECIALTY_DESC": "Dentist",
        "CITY": "Fullerton",
        "STATE_CD": "CA",
        "ZIP5": "92832",
        "ACTIVE_FLAG": "N",
    },
    {
        "NPI": "1999999999",
        "ENTITY_CD": "O",
        "LAST_ORG_NAME": "Clínica São José",
        "FIRST_NAME": None,
        "MIDDLE_INITIAL": None,
        "CREDENTIALS": None,
        "SPECIALTY_DESC": None,
        "CITY": "San Juan",
        "STATE_CD": "PR",
        "ZIP5": "00901",
        "ACTIVE_FLAG": "Y",
    },
]


def test_oracle_sql_lists_every_checksum_column_in_order():
    sql = oracle_checksum_sql()
    positions = [sql.index(f"NVL({c}, '')") for c in CHECKSUM_COLUMNS]
    assert positions == sorted(positions)
    assert "STANDARD_HASH" in sql and "'XXXXXXXX'" in sql


@pytest.mark.skipif(shutil.which("java") is None, reason="Spark needs Java")
def test_spark_checksum_equals_oracle_semantics():
    SparkSession = pytest.importorskip("pyspark.sql").SparkSession  # noqa: N806

    spark = (
        SparkSession.builder.master("local[1]").appName("checksum").config("spark.ui.enabled", "false").getOrCreate()
    )
    try:
        df = spark.createDataFrame(ROWS, schema=", ".join(f"{c} string" for c in CHECKSUM_COLUMNS))
        got = df.selectExpr(f"{spark_checksum_expr()} AS c").collect()[0]["c"]
    finally:
        spark.stop()
    assert got == oracle_semantics_checksum(ROWS)


def test_clean_row_trims_blanks_and_cuts_to_width():
    r = clean_row(
        {
            "Prscrbr_NPI": " 1003000126 ",
            "Prscrbr_MI": "  ",
            "Prscrbr_State_Abrvtn": "MDX",
            "Prscrbr_Last_Org_Name": "x" * 300,
        }
    )
    assert r[0] == "1003000126" and r[4] is None and r[9] == "MD" and len(r[2] or "") == 200


def test_system_time_is_january_after_the_data_year():
    assert system_ts(2023).isoformat() == "2024-01-15T02:00:00"


class _Cur:
    def __init__(self, latest: int):
        self.latest = latest

    def execute(self, sql, *a, **k):
        self.sql = sql

    def fetchone(self):
        return (self.latest,)


class _Con:
    def __init__(self, latest: int):
        self.c = _Cur(latest)

    def cursor(self):
        return self.c


def test_seed_refuses_to_go_back_in_time():
    with pytest.raises(SeedOrderError, match="older"):
        apply_year(_Con(latest=2023), 2021, [])
