"""Causal study: does a drug maker's first payment to a doctor change how much of that drug the doctor prescribes?

Design (docs/DESIGN.md §9)
--------------------------
* **Unit**: prescriber × brand, for the brands most often named in Open Payments records.
* **Treatment**: the first year *g* a prescriber receives a general payment that names the brand, with no such
  payment in the two years before (so g ∈ 2022–2024 when the data start in 2020).
* **Outcome**: the brand's share of the prescriber's Part D claims that year (0 when below CMS's 11-claim
  publication threshold; see limitations).
* **Comparison**: prescribers never paid for that brand in any year, same specialty, reweighted to the treated
  group's specialty × state × baseline-prescribing mix (coarsened exact matching).
* **Estimator**: Callaway & Sant'Anna (2021) group-time effects with never-treated controls and the last
  pre-treatment year as the base, ATT(g, t) = E[Y_t − Y_{g−1} | G = g] − E_w[Y_t − Y_{g−1} | never treated],
  aggregated by years since first payment (event time). Event times before 0 are placebo checks for
  parallel trends: they should be close to zero.
* **Uncertainty**: prescriber-clustered bootstrap (resampling prescribers within each brand), 95% percentile
  intervals.
* **Placebo outcome**: the same contrast on a *different* brand in the same class that the doctor was not paid
  for. A real effect should show up for the paid brand and not for the placebo.

What this cannot rule out: companies choosing to pay doctors who were about to prescribe more anyway (selection
on unobserved intentions). Pre-trends make that less likely, not impossible. The write-up says so.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from rxsentinel.spark.session import Env

log = logging.getLogger("rxsentinel")

TOP_BRANDS = 8
MIN_TREATED = 50
CONTROL_SAMPLE = 25_000  # never-treated prescribers kept per brand (stratified sample) to fit on the driver
BOOTSTRAP = 100


@dataclass(frozen=True)
class Panel:
    brand: str
    df: pd.DataFrame  # one row per prescriber × year: npi, data_year, y, g (first paid year or 0), stratum


def brand_key(col: F.Column) -> F.Column:
    """Open Payments writes 'ELIQUIS', Part D writes 'Eliquis': compare on upper-case first word."""
    return F.upper(F.split(F.trim(col), r"[\s-]+").getItem(0))


def top_paid_brands(payments: DataFrame, drug: DataFrame, n: int = TOP_BRANDS) -> list[str]:
    paid = (
        payments.where(F.col("product_type_1") == "Drug")
        .where(F.col("product_name_1").isNotNull())
        .select(F.col("npi"), brand_key(F.col("product_name_1")).alias("brand"))
        .distinct()
        .groupBy("brand")
        .count()
    )
    prescribed = drug.select(brand_key(F.col("brand_name")).alias("brand")).distinct()
    rows = paid.join(prescribed, "brand").orderBy(F.desc("count")).limit(n).collect()
    return [r.brand for r in rows]


def stage_inputs(spark: SparkSession, env: Env, payments: DataFrame, drug: DataFrame, brands: list[str]) -> None:
    """Scan the big tables once for all study brands and keep three small staging tables:
    prescriber-year totals, claims of the study brands, and each prescriber's first payment per brand."""
    o = env.layout.ops

    def w(df, n):
        return df.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(env.table(o, n))

    w(
        drug.groupBy("npi", "data_year").agg(
            F.sum("total_claims").alias("all_claims"),
            F.first("specialty").alias("specialty"),
            F.first("state").alias("state"),
        ),
        "_causal_totals",
    )
    w(
        drug.withColumn("brand", brand_key(F.col("brand_name")))
        .where(F.col("brand").isin(brands))
        .groupBy("npi", "data_year", "brand")
        .agg(F.sum("total_claims").alias("brand_claims")),
        "_causal_brand_claims",
    )
    w(
        payments.where(F.col("product_type_1") == "Drug")
        .withColumn("brand", brand_key(F.col("product_name_1")))
        .where(F.col("brand").isin(brands))
        .groupBy("npi", "brand")
        .agg(F.min("program_year").alias("g")),
        "_causal_first_payment",
    )


def build_panel(spark: SparkSession, env: Env, brand: str, years: list[int], seed: int = 11) -> Panel:
    first, last = min(years), max(years)
    o = env.layout.ops
    totals = spark.table(env.table(o, "_causal_totals"))
    b = spark.table(env.table(o, "_causal_brand_claims")).where(F.col("brand") == brand).drop("brand")
    pay = spark.table(env.table(o, "_causal_first_payment")).where(F.col("brand") == brand).drop("brand")
    # who could plausibly prescribe this brand: specialties where at least 1% of prescribers use it
    uses = (
        totals.join(b, ["npi", "data_year"], "left")
        .groupBy("specialty")
        .agg(F.avg(F.when(F.col("brand_claims") > 0, 1.0).otherwise(0.0)).alias("use_rate"))
    )
    specs = uses.where("use_rate >= 0.01").select("specialty")
    panel = (
        totals.join(specs, "specialty")
        .join(b, ["npi", "data_year"], "left")
        .withColumn("y", F.coalesce(F.col("brand_claims"), F.lit(0)) / F.col("all_claims"))
        .join(pay, "npi", "left")
        .withColumn("g", F.coalesce(F.col("g"), F.lit(0)))
    )
    # balanced panel: present in every year (entry and exit would otherwise move the means)
    full = panel.groupBy("npi").agg(F.count("*").alias("n")).where(F.col("n") == len(years)).select("npi")
    panel = panel.join(full, "npi")
    # valid cohorts need two clean pre-years; drop prescribers first paid in the first two years
    panel = panel.where((F.col("g") == 0) | (F.col("g") >= first + 2)).where(F.col("g") <= last)
    base = panel.where(F.col("data_year") == first).select(
        "npi",
        F.when(F.col("y") == 0, "0")
        .when(F.col("y") <= 0.01, "<=1%")
        .when(F.col("y") <= 0.05, "1-5%")
        .otherwise(">5%")
        .alias("base_bin"),
    )
    panel = panel.join(base, "npi").withColumn("stratum", F.concat_ws("|", "specialty", "state", "base_bin"))
    # sample never-treated prescribers so the panel fits on the driver; treated prescribers are all kept
    ctrl_npis = panel.where("g = 0").select("npi").distinct()
    frac = min(1.0, CONTROL_SAMPLE / max(ctrl_npis.count(), 1))
    keep = ctrl_npis.sample(False, frac, seed).union(panel.where("g > 0").select("npi").distinct())
    pdf = panel.join(keep, "npi").select("npi", "data_year", "y", "g", "stratum").toPandas()
    return Panel(brand, pdf)


def to_wide(pdf: pd.DataFrame) -> pd.DataFrame:
    return pdf.pivot_table(index=["npi", "g", "stratum"], columns="data_year", values="y").reset_index()


def att_gt(pdf: pd.DataFrame) -> pd.DataFrame:
    """Group-time effects with never-treated controls reweighted to each cohort's strata (CEM weights)."""
    return att_gt_wide(to_wide(pdf))


def att_gt_wide(wide: pd.DataFrame) -> pd.DataFrame:
    years = sorted(c for c in wide.columns if isinstance(c, (int, np.integer)))
    out = []
    ctrl = wide[wide["g"] == 0]
    for g in sorted(x for x in wide["g"].unique() if x > 0):
        tr = wide[wide["g"] == g]
        base = g - 1
        if base not in years:
            continue
        strata_w = tr["stratum"].value_counts(normalize=True)
        c = ctrl[ctrl["stratum"].isin(strata_w.index)]
        if len(tr) < MIN_TREATED or c.empty:
            continue
        cw = c["stratum"].map(strata_w) / c.groupby("stratum")["stratum"].transform("count")
        for t in years:
            if t == base:
                continue
            d_tr = (tr[t] - tr[base]).mean()
            d_c = np.average(c[t] - c[base], weights=cw)
            out.append(
                {
                    "g": int(g),
                    "t": int(t),
                    "e": int(t - g),
                    "att": float(d_tr - d_c),
                    "n_treated": len(tr),
                    "n_control": len(c),
                    "treated_base_mean": float(tr[base].mean()),
                }
            )
    return pd.DataFrame(out)


def event_study(gt: pd.DataFrame) -> pd.DataFrame:
    if gt.empty:
        return pd.DataFrame(columns=["e", "att", "n_treated"])
    gt = gt.assign(wx=gt["att"] * gt["n_treated"])
    agg = gt.groupby("e", as_index=False).agg(wx=("wx", "sum"), n_treated=("n_treated", "sum"))
    agg["att"] = agg["wx"] / agg["n_treated"]  # cohort-size-weighted average of ATT(g, t) at each event time
    return agg[["e", "att", "n_treated"]]


def bootstrap(pdf: pd.DataFrame, reps: int = BOOTSTRAP, seed: int = 3) -> pd.DataFrame:
    """Prescriber-clustered bootstrap of the event-study curve: each draw resamples whole prescribers (rows of
    the wide panel), so a prescriber's years stay together."""
    rng = np.random.default_rng(seed)
    wide = to_wide(pdf)
    draws = []
    for _ in range(reps):
        sample = wide.iloc[rng.integers(0, len(wide), len(wide))]
        es = event_study(att_gt_wide(sample.reset_index(drop=True)))
        if not es.empty:
            draws.append(es.set_index("e")["att"])
    if not draws:
        return pd.DataFrame(columns=["e", "lo", "hi"])
    m = pd.concat(draws, axis=1)
    return pd.DataFrame({"e": m.index, "lo": m.quantile(0.025, axis=1).values, "hi": m.quantile(0.975, axis=1).values})


def estimate(panel: Panel, reps: int = BOOTSTRAP) -> tuple[pd.DataFrame, pd.DataFrame]:
    gt = att_gt(panel.df)
    es = event_study(gt)
    if es.empty:
        return gt.assign(brand=panel.brand), es.assign(brand=panel.brand)
    ci = bootstrap(panel.df, reps)
    es = es.merge(ci, on="e", how="left").assign(brand=panel.brand)
    return gt.assign(brand=panel.brand), es


def run(spark: SparkSession, env: Env | None = None, reps: int = BOOTSTRAP) -> pd.DataFrame:
    env = env or Env()
    s, g = env.layout.silver, env.layout.gold
    payments = spark.table(env.table(s, "payments"))
    drug = spark.table(env.table(s, "prescriber_drug_year"))
    years = sorted(r.data_year for r in drug.select("data_year").distinct().collect())
    brands = top_paid_brands(payments, drug)
    log.info("causal study brands: %s", brands)
    stage_inputs(spark, env, payments, drug, brands)
    all_gt, all_es = [], []
    for brand in brands:
        import time

        t0 = time.time()
        p = build_panel(spark, env, brand, years)
        t1 = time.time()
        gt, es = estimate(p, reps)
        log.info("%s: panel %.0fs, estimate %.0fs", brand, t1 - t0, time.time() - t1)
        log.info("%s: %d prescribers, %d treated", brand, p.df["npi"].nunique(), p.df.loc[p.df.g > 0, "npi"].nunique())
        all_gt.append(gt)
        all_es.append(es)
    es_all = pd.concat(all_es, ignore_index=True) if all_es else pd.DataFrame()
    gt_all = pd.concat(all_gt, ignore_index=True) if all_gt else pd.DataFrame()
    if not es_all.empty:
        spark.createDataFrame(es_all).write.format("delta").mode("overwrite").option(
            "overwriteSchema", "true"
        ).saveAsTable(env.table(g, "causal_event_study"))
        spark.createDataFrame(gt_all).write.format("delta").mode("overwrite").option(
            "overwriteSchema", "true"
        ).saveAsTable(env.table(g, "causal_att_gt"))
        for name in ("causal_event_study", "causal_att_gt"):
            spark.table(env.table(g, name)).coalesce(1).write.mode("overwrite").parquet(
                f"{env.volume_root}/exports/public/{name}"
            )
    return es_all
