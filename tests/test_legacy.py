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


class _FakeOracle:
    """Answers just enough SQL for extract() and apply_year(), recording every statement."""

    def __init__(self, hi=None, provider_rows=None, latest_year=0):
        from datetime import datetime as dt

        self.hi = hi or dt(2022, 1, 15, 2)
        self.provider_rows = provider_rows or []
        self.latest_year = latest_year
        self.sql: list[str] = []
        self.committed = self.rolled_back = 0
        self.description = None
        self._result: list = []
        self.rowcount = 0
        self._provider_count = iter([10, 12])

    def cursor(self):
        return self

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rolled_back += 1

    def execute(self, sql, *args, **kw):
        self.sql.append(" ".join(sql.split()))
        s = self.sql[-1]
        self.description, self._result = None, []
        if s.startswith("SELECT GREATEST"):
            self._result = [(self.hi,)]
        elif "FROM RX_LEGACY.PROVIDER WHERE" in s:
            cols = [
                "PROVIDER_ID",
                "NPI",
                "ENTITY_CD",
                "LAST_ORG_NAME",
                "FIRST_NAME",
                "MIDDLE_INITIAL",
                "CREDENTIALS",
                "SPECIALTY_ID",
                "SPECIALTY_SRC",
                "ACTIVE_FLAG",
                "CREATED_TS",
                "LAST_UPDATED_TS",
            ]
            self.description = [(c,) for c in cols]
            self._result = list(self.provider_rows)
        elif "FROM RX_LEGACY.PROVIDER_LOCATION WHERE" in s:
            self.description = [(c,) for c in ["PROVIDER_ID", "CITY", "STATE_CD", "ZIP5", "LAST_UPDATED_TS"]]
        elif "FROM RX_LEGACY.SPECIALTY" in s and s.startswith("SELECT SPECIALTY_ID"):
            self.description = [(c,) for c in ["SPECIALTY_ID", "SPECIALTY_DESC", "CREATED_TS"]]
        elif "STANDARD_HASH" in s:
            self._result = [(2, 2, 1, 12345)]
        elif "MAX(DATA_YEAR)" in s:
            self._result = [(self.latest_year,)]
        elif s.startswith("SELECT COUNT(*) FROM RX_LEGACY.PROVIDER"):
            self._result = [(next(self._provider_count),)]
        elif s.startswith("MERGE INTO RX_LEGACY.PROVIDER t"):
            self.rowcount = 5
        elif s.startswith("UPDATE RX_LEGACY.PROVIDER"):
            self.rowcount = 1
        elif s.startswith("MERGE INTO RX_LEGACY.PROVIDER_LOCATION"):
            self.rowcount = 4

    def executemany(self, sql, rows):
        self.sql.append(f"EXECUTEMANY {len(rows)}")

    def fetchone(self):
        return self._result[0]

    def fetchmany(self, n):
        out, self._result = self._result[:n], self._result[n:]
        return out


def test_extract_writes_typed_files_manifest_and_watermark(tmp_path):
    import json
    from datetime import datetime as dt

    import pyarrow.parquet as pq

    from rxsentinel.legacy.extract import extract, state_path

    row = (
        1,
        "1234567893",
        "I",
        "Smith",
        "A",
        None,
        "MD",
        3,
        "Claim-Specialty",
        "Y",
        dt(2021, 1, 15, 2),
        dt(2022, 1, 15, 2),
    )
    con = _FakeOracle(provider_rows=[row])
    m = extract(con, tmp_path, "2021-01-15T02:00:00")
    assert m is not None and m.watermark_to == "2022-01-15T02:00:00"
    assert m.rows == {"provider": 1, "provider_location": 0, "specialty": 0}
    assert m.reconciliation == {"rows": 2, "distinct_npi": 2, "active": 1, "checksum": 12345}
    assert con.sql[0] == "SET TRANSACTION READ ONLY" and con.rolled_back == 1
    empty = pq.read_table(tmp_path / m.files["provider_location"])
    assert empty.num_rows == 0 and str(empty.schema.field("LAST_UPDATED_TS").type) == "timestamp[us]"
    assert json.loads(state_path(tmp_path).read_text())["watermark"] == "2022-01-15T02:00:00"


def test_extract_with_no_changes_writes_nothing(tmp_path):
    from datetime import datetime as dt

    from rxsentinel.legacy.extract import extract

    assert extract(_FakeOracle(hi=dt(2021, 1, 15, 2)), tmp_path, "2021-01-15T02:00:00") is None
    assert not any(tmp_path.iterdir())


def test_apply_year_stages_merges_and_commits_once():
    con = _FakeOracle(latest_year=2021)
    rows = [
        {"Prscrbr_NPI": "1234567893"},
        {"Prscrbr_NPI": "1234567893"},
        {"Prscrbr_NPI": ""},
        {"Prscrbr_NPI": "1003000126"},
    ]
    counts = apply_year(con, 2022, rows, batch=1)
    assert counts == {"staged": 2, "inserted": 2, "updated": 3, "deactivated": 1, "locations_changed": 4}
    assert con.committed == 1
    assert sum(s.startswith("EXECUTEMANY") for s in con.sql) == 2  # duplicate and blank NPIs never staged


def test_legacy_cli_requires_a_command():
    from rxsentinel.legacy.__main__ import main

    with pytest.raises(SystemExit):
        main([])


def test_governance_statements_cover_every_role_and_protected_column():
    from rxsentinel.spark.governance import ANALYSTS, ENGINEERS, INVESTIGATORS, statements
    from rxsentinel.uc import Layout

    pytest.importorskip("pyspark")
    from rxsentinel.spark.session import Env

    sql = "\n".join(statements(Env(layout=Layout(catalog="workspace"))))
    for col in (
        "provider_history ALTER COLUMN last_org_name",
        "exclusions ALTER COLUMN last_name",
        "dim_prescriber ALTER COLUMN first_name",
    ):
        assert col in sql
    assert "risk_prescriber_year SET ROW FILTER" in sql
    assert f"SCHEMA workspace.rx_gold TO `{ANALYSTS}`" in sql
    assert f"SCHEMA workspace.rx_silver TO `{ANALYSTS}`" not in sql  # analysts never see silver
    assert f"SCHEMA workspace.rx_silver TO `{INVESTIGATORS}`" in sql
    assert sql.count(f"TO `{ENGINEERS}`") == 6
