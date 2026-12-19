"""Spark session and table naming that work the same on Databricks and on a laptop.

On Databricks the tables are Unity Catalog three-part names (``workspace.rx_silver.payments``) and files live in
the landing volume. Locally (``RX_LOCAL=1``, used by the tests) the same code runs on Spark with Delta Lake, the
schemas become Hive databases in a temporary warehouse, and the "volume" is a local folder.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from pyspark.sql import SparkSession

from rxsentinel.uc import Layout


def is_local() -> bool:
    return os.environ.get("RX_LOCAL") == "1"


def get_spark(app: str = "rxsentinel") -> SparkSession:
    if not is_local():  # pragma: no cover - Databricks provides the session
        return SparkSession.builder.getOrCreate()
    from delta import configure_spark_with_delta_pip

    warehouse = os.environ.get("RX_WAREHOUSE", "/tmp/rx_warehouse")
    b = (
        SparkSession.builder.master("local[2]")
        .appName(app)
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
        .config("spark.sql.warehouse.dir", warehouse)
        .config("spark.ui.enabled", "false")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.ansi.enabled", "true")  # Databricks serverless runs with ANSI SQL on
        .config(
            "spark.driver.extraJavaOptions",
            # Arrow (pandas UDFs) needs these on Java 17+
            f"-Dderby.system.home={warehouse}/derby --add-opens=java.base/java.nio=ALL-UNNAMED "
            "--add-opens=java.base/sun.nio.ch=ALL-UNNAMED -Dio.netty.tryReflectionSetAccessible=true",
        )
    )
    return configure_spark_with_delta_pip(b).getOrCreate()


@dataclass(frozen=True)
class Env:
    layout: Layout = Layout()
    volume_root_override: str | None = None

    @property
    def volume_root(self) -> str:
        return self.volume_root_override or os.environ.get("RX_VOLUME_ROOT") or self.layout.volume_root

    def table(self, schema: str, name: str) -> str:
        return f"{schema}.{name}" if is_local() else self.layout.table(schema, name)

    def ensure_schemas(self, spark: SparkSession) -> None:
        if is_local():
            for s in self.layout.schemas:
                spark.sql(f"CREATE DATABASE IF NOT EXISTS {s}")

    def exists(self, spark: SparkSession, schema: str, name: str) -> bool:
        return bool(spark.catalog.tableExists(self.table(schema, name)))
