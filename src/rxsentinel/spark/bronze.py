"""Bronze: append landed files to Delta, exactly once.

Every landed file has a manifest. A file is loaded when its checksum is not yet in ``rx_ops.load_audit``; the
append and the audit row are written in the same run, and the audit write happens only after the append
succeeds, so a failed run is simply retried. Columns stay text; new source columns are added to the table
(schema evolution) instead of failing, because the contract has already decided whether a file is acceptable.

A re-published year (CMS re-issues files) is loaded again with a new checksum. Silver keeps only the newest
load of each source-year, so bronze can keep the full history of what was received.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from rxsentinel.spark.session import Env

log = logging.getLogger("rxsentinel")

FILE_SOURCES = [
    "partd_prescriber_drug",
    "partd_prescriber",
    "partd_geo_drug",
    "open_payments_general",
    "leie_exclusions",
]
AUDIT = "load_audit"


def _manifests(spark: SparkSession, env: Env, source: str) -> list[dict]:
    path = f"{env.volume_root}/_manifests/{source}"
    try:
        rows = spark.read.text(f"{path}/*.json", wholetext=True).collect()
    except Exception as e:  # noqa: BLE001 - "path does not exist" differs by platform
        if "PATH_NOT_FOUND" in str(e) or "does not exist" in str(e):
            return []
        raise
    return [json.loads(r.value) for r in rows]


def _audit_df(spark: SparkSession, env: Env) -> DataFrame | None:
    if not env.exists(spark, env.layout.ops, AUDIT):
        return None
    return spark.table(env.table(env.layout.ops, AUDIT))


def pending(spark: SparkSession, env: Env, source: str) -> list[dict]:
    manifests = [m for m in _manifests(spark, env, source) if not m.get("sample")]
    audit = _audit_df(spark, env)
    done = (
        set()
        if audit is None
        else {
            r.sha for r in audit.where(F.col("source") == source).select(F.col("source_sha256").alias("sha")).collect()
        }
    )
    return sorted((m for m in manifests if m["source_sha256"] not in done), key=lambda m: str(m["year"]))


def load_source(spark: SparkSession, env: Env, source: str) -> int:
    env.ensure_schemas(spark)
    target = env.table(env.layout.bronze, source)
    loaded = 0
    for m in pending(spark, env, source):
        df = spark.read.parquet(f"{env.volume_root}/{m['parquet_path']}")
        n = df.count()
        if n != m["rows"]:
            raise RuntimeError(f"{source} {m['year']}: manifest says {m['rows']} rows, file has {n}")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        (
            df.withColumn("_bronze_loaded_at", F.lit(now).cast("timestamp"))
            .write.format("delta")
            .mode("append")
            .option("mergeSchema", "true")
            .saveAsTable(target)
        )
        audit_row = spark.createDataFrame(
            [(source, str(m["year"]), m["source_sha256"], m["url"], int(m["rows"]), now)],
            "source string, year string, source_sha256 string, url string, rows long, loaded_at timestamp",
        )
        audit_row.write.format("delta").mode("append").saveAsTable(env.table(env.layout.ops, AUDIT))
        log.info("bronze %s %s: appended %s rows", source, m["year"], f"{n:,}")
        loaded += n
    return loaded


def latest_load(spark: SparkSession, env: Env, source: str) -> DataFrame:
    """Bronze rows from the newest load of each source-year (what silver reads)."""
    df = spark.table(env.table(env.layout.bronze, source))
    newest = df.groupBy("_source_year").agg(F.max("_bronze_loaded_at").alias("_newest"))
    return df.join(newest, "_source_year").where(F.col("_bronze_loaded_at") == F.col("_newest")).drop("_newest")


def run(spark: SparkSession, env: Env | None = None, sources: list[str] | None = None) -> dict[str, int]:
    env = env or Env()
    return {s: load_source(spark, env, s) for s in (sources or FILE_SOURCES)}
