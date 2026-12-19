"""Data quality in two layers.

1. **Row rules** (Spark SQL predicates) run while building silver. A row that breaks a rule is not dropped
   silently: it goes to ``rx_ops.quarantine`` with the table, the rule names and the original values (as JSON),
   and the rest of the table is built without it. A rule with a ``max_fail_rate`` fails the whole run if more
   than that share of rows break it — a sign the source changed, not that a few rows are dirty.

2. **Great Expectations suites** run on every finished silver and gold table: keys unique and not null, values
   in range, row counts plausible. Results are stored in ``rx_ops.quality_results`` for the run history, and a
   failed suite stops the pipeline before anything downstream reads the table.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from rxsentinel.spark.session import Env

log = logging.getLogger("rxsentinel")


class QualityError(RuntimeError):
    pass


@dataclass(frozen=True)
class Rule:
    name: str
    predicate: str  # Spark SQL; TRUE means the row passes. NULL counts as a failure.
    max_fail_rate: float | None = None
    description: str = ""


def apply_rules(
    spark: SparkSession, env: Env, df: DataFrame, table: str, rules: Sequence[Rule], run_id: str
) -> DataFrame:
    """Return the passing rows; append failing rows to the quarantine table."""
    flags = [F.coalesce(F.expr(r.predicate), F.lit(False)).alias(f"_ok_{i}") for i, r in enumerate(rules)]
    # Materialise once in a staging table (serverless compute has no cache()); the source is read only once.
    stage = env.table(env.layout.ops, f"_stage_{table}")
    df.select("*", *flags).write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(stage)
    checked = spark.table(stage)
    total = checked.count()
    if total:
        fails = checked.select(*[F.sum(F.when(~F.col(f"_ok_{i}"), 1).otherwise(0)) for i in range(len(rules))]).first()
        assert fails is not None
        for i, r in enumerate(rules):
            n = int(fails[i] or 0)
            if n:
                log.info("%s: rule %s quarantined %s of %s rows", table, r.name, f"{n:,}", f"{total:,}")
            if r.max_fail_rate is not None and n / total > r.max_fail_rate:
                raise QualityError(
                    f"{table}: rule '{r.name}' failed on {n:,}/{total:,} rows "
                    f"({n / total:.2%} > {r.max_fail_rate:.2%}): {r.description or r.predicate}"
                )
    all_ok = F.lit(True)
    for i in range(len(rules)):
        all_ok = all_ok & F.col(f"_ok_{i}")
    failed_names = F.array_compact(F.array(*[F.when(~F.col(f"_ok_{i}"), F.lit(r.name)) for i, r in enumerate(rules)]))
    base_cols = df.columns
    bad = checked.where(~all_ok).select(
        F.lit(run_id).alias("run_id"),
        F.lit(table).alias("table_name"),
        failed_names.alias("failed_rules"),
        F.to_json(F.struct(*[F.col(c).cast("string").alias(c) for c in base_cols])).alias("row_json"),
        F.current_timestamp().alias("quarantined_at"),
    )
    bad.write.format("delta").mode("append").saveAsTable(env.table(env.layout.ops, "quarantine"))
    good = checked.where(all_ok).select(*base_cols)
    return good


# --- Great Expectations ---------------------------------------------------------------------------------


@dataclass
class Suite:
    name: str
    expectations: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def expect(self, kind: str, **kwargs: Any) -> Suite:
        self.expectations.append((kind, kwargs))
        return self


def _gx_expectation(kind: str, kwargs: dict[str, Any]):
    import great_expectations.expectations as gxe

    cls_name = "".join(p.capitalize() for p in kind.split("_"))
    return getattr(gxe, cls_name)(**kwargs)


def run_suite(spark: SparkSession, env: Env, df: DataFrame, suite: Suite, run_id: str, fail: bool = True) -> dict:
    """Validate ``df`` with a Great Expectations suite; record every expectation's outcome."""
    import great_expectations as gx

    ctx = gx.get_context(mode="ephemeral")
    ds = ctx.data_sources.add_spark(name="rx", persist=False)  # serverless compute cannot cache()
    asset = ds.add_dataframe_asset(name=suite.name)
    batch_def = asset.add_batch_definition_whole_dataframe("all")
    gx_suite = ctx.suites.add(gx.ExpectationSuite(name=suite.name))
    for kind, kwargs in suite.expectations:
        gx_suite.add_expectation(_gx_expectation(kind, kwargs))
    vd = ctx.validation_definitions.add(gx.ValidationDefinition(name=suite.name, data=batch_def, suite=gx_suite))
    result = vd.run(batch_parameters={"dataframe": df})

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = []
    for r in result.results:
        cfg = r.expectation_config
        assert cfg is not None
        rows.append(
            (
                run_id,
                suite.name,
                cfg.type,
                json.dumps(cfg.kwargs, default=str),
                bool(r.success),
                json.dumps(r.result, default=str)[:4000],
                now,
            )
        )
    spark.createDataFrame(
        rows,
        "run_id string, suite string, expectation string, kwargs string, success boolean, observed string, "
        "validated_at timestamp",
    ).write.format("delta").mode("append").saveAsTable(env.table(env.layout.ops, "quality_results"))

    failed = [f"{r[2]}({r[3]})" for r in rows if not r[4]]
    log.info("GX suite %s: %d/%d expectations passed", suite.name, len(rows) - len(failed), len(rows))
    if failed and fail:
        raise QualityError(f"Great Expectations suite '{suite.name}' failed: {failed}")
    return {"suite": suite.name, "passed": len(rows) - len(failed), "failed": failed}
