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
BOOTSTRAP = 300  # vectorised: seconds per brand
TREATED_SAMPLE = 40_000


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


def build_wide(spark: SparkSession, env: Env, brands: list[str], years: list[int], seed: int = 11) -> pd.DataFrame:
    """All brands' panels in one Spark pass, already one row per brand × prescriber with a column per year.

    Eligible prescribers are in specialties where at least 1% use the brand; the panel is balanced (present every
    year); cohorts need two clean pre-years; never-treated controls and very large treated groups are sampled
    deterministically (hash of NPI) so the result fits on the driver."""
    first, last = min(years), max(years)
    o = env.layout.ops
    totals = spark.table(env.table(o, "_causal_totals"))
    bc = spark.table(env.table(o, "_causal_brand_claims"))
    pay = spark.table(env.table(o, "_causal_first_payment"))
    full = totals.groupBy("npi").agg(F.count("*").alias("n")).where(F.col("n") == len(years)).select("npi")
    # every doctor keeps their first-year specialty and state in all years: eligibility, strata and the balanced
    # panel then agree, and doctors who move or are re-classified are not dropped from some years
    first_attrs = totals.where(F.col("data_year") == first).select("npi", "specialty", "state")
    t = totals.drop("specialty", "state").join(full, "npi").join(first_attrs, "npi")
    spec_n = t.where(F.col("data_year") == first).groupBy("specialty").agg(F.count("*").alias("spec_n"))
    users = (
        bc.join(t.select("npi", "data_year", "specialty"), ["npi", "data_year"])
        .where(F.col("data_year") == first)
        .groupBy("brand", "specialty")
        .agg(F.countDistinct("npi").alias("users"))
    )
    eligible = (
        users.join(spec_n, "specialty").where(F.col("users") / F.col("spec_n") >= 0.01).select("brand", "specialty")
    )
    panel = (
        t.join(eligible, "specialty")
        .join(bc, ["npi", "data_year", "brand"], "left")
        .withColumn("y", F.coalesce(F.col("brand_claims"), F.lit(0)) / F.col("all_claims"))
        .join(pay, ["npi", "brand"], "left")
        .withColumn("g", F.coalesce(F.col("g"), F.lit(0)))
        .where((F.col("g") == 0) | ((F.col("g") >= first + 2) & (F.col("g") <= last)))
    )
    # baseline prescribing (first year), coarsened for matching
    # specialty and state are fixed at the first year: doctors who move or are re-classified would otherwise be split
    # across strata and leave gaps in their row of years
    base = panel.where(F.col("data_year") == first).select(
        "brand",
        "npi",
        F.col("specialty").alias("base_specialty"),
        F.col("state").alias("base_state"),
        F.when(F.col("y") == 0, "0")
        .when(F.col("y") <= 0.01, "<=1%")
        .when(F.col("y") <= 0.05, "1-5%")
        .otherwise(">5%")
        .alias("base_bin"),
    )
    panel = panel.join(base, ["brand", "npi"]).withColumn(
        "stratum", F.concat_ws("|", "base_specialty", "base_state", "base_bin")
    )
    units = panel.select("brand", "npi", "g").distinct()
    counts = {
        (r.brand, r.treated): r.n
        for r in units.groupBy("brand", (F.col("g") > 0).alias("treated"))
        .count()
        .withColumnRenamed("count", "n")
        .collect()
    }
    keep = F.lit(False)
    for b in brands:
        for treated, cap in ((False, CONTROL_SAMPLE), (True, TREATED_SAMPLE)):
            n = counts.get((b, treated), 0)
            frac = min(1.0, cap / n) if n else 0.0
            cond = (F.col("brand") == b) & ((F.col("g") > 0) if treated else (F.col("g") == 0))
            keep = keep | (cond & ((F.abs(F.hash("npi", F.lit(seed))) % 1_000_000) < int(frac * 1_000_000)))
    # long format to the driver, reshaped with pandas: on Databricks (Spark Connect) the Spark pivot returned empty
    # year columns, so the study silently estimated zeros
    long = panel.where(keep).select(
        "brand",
        "npi",
        F.col("data_year").cast("int").alias("data_year"),
        F.col("y").cast("double").alias("y"),
        F.col("g").cast("int").alias("g"),
        "stratum",
    )
    pdf = pd.DataFrame(long.collect(), columns=["brand", "npi", "data_year", "y", "g", "stratum"])
    if pdf.empty:
        return pd.DataFrame(columns=["brand", "npi", "g", "stratum", *[f"y{y}" for y in years]])
    wide = pdf.pivot_table(index=["brand", "npi", "g", "stratum"], columns="data_year", values="y").reset_index()
    wide.columns = [f"y{c}" if isinstance(c, (int, np.integer)) else c for c in wide.columns]
    missing = int(wide[[f"y{y}" for y in years]].isna().sum().sum())
    if missing:
        raise ValueError(f"payments study panel has {missing} missing outcome values; it must be balanced")
    return wide


def to_wide(pdf: pd.DataFrame) -> pd.DataFrame:
    """Long (npi, data_year, y, g, stratum) -> one row per prescriber with y<year> columns."""
    w = pdf.pivot_table(index=["npi", "g", "stratum"], columns="data_year", values="y").reset_index()
    w.columns = [f"y{c}" if isinstance(c, (int, np.integer)) else c for c in w.columns]
    return w


def _years(wide: pd.DataFrame) -> list[int]:
    return sorted(int(c[1:]) for c in wide.columns if isinstance(c, str) and c.startswith("y") and c[1:].isdigit())


def _cohorts(wide: pd.DataFrame) -> list[dict]:
    """Per cohort: treated and control outcome matrices (rows = prescribers, cols = years) and control strata."""
    years = _years(wide)
    y = wide[[f"y{t}" for t in years]].to_numpy(dtype=float)
    g = wide["g"].to_numpy()
    strata = wide["stratum"].astype("category")
    codes = strata.cat.codes.to_numpy()
    ctrl = g == 0
    out = []
    for gg in sorted(x for x in np.unique(g) if x > 0):
        if gg - 1 not in years:
            continue
        tr = g == gg
        tr_codes = codes[tr]
        share = np.bincount(tr_codes, minlength=len(strata.cat.categories)) / max(tr.sum(), 1)
        cmask = ctrl & (share[codes] > 0)
        if tr.sum() < MIN_TREATED or not cmask.any():
            continue
        out.append(
            {
                "g": int(gg),
                "base": years.index(gg - 1),
                "years": years,
                "y_tr": y[tr],
                "y_c": y[cmask],
                "c_codes": codes[cmask],
                "share": share,
            }
        )
    return out


def _att(c: dict, tr_idx: np.ndarray | None = None, c_idx: np.ndarray | None = None) -> np.ndarray:
    """ATT(g, t) for every year t of one cohort; controls reweighted to the treated strata (CEM weights)."""
    y_tr = c["y_tr"] if tr_idx is None else c["y_tr"][tr_idx]
    y_c = c["y_c"] if c_idx is None else c["y_c"][c_idx]
    codes = c["c_codes"] if c_idx is None else c["c_codes"][c_idx]
    b = c["base"]
    n_s = np.bincount(codes, minlength=len(c["share"]))
    w = np.where(n_s[codes] > 0, c["share"][codes] / np.maximum(n_s[codes], 1), 0.0)
    if np.isnan(y_tr).any() or np.isnan(y_c).any():
        raise ValueError("missing outcome values in the payments study panel")
    d_tr = (y_tr - y_tr[:, [b]]).mean(axis=0)
    d_c = ((y_c - y_c[:, [b]]) * w[:, None]).sum(axis=0) / max(w.sum(), 1e-12)
    return d_tr - d_c


def att_gt_wide(wide: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for c in _cohorts(wide):
        att = _att(c)
        for i, t in enumerate(c["years"]):
            if i == c["base"]:
                continue
            rows.append(
                {
                    "g": c["g"],
                    "t": t,
                    "e": t - c["g"],
                    "att": float(att[i]),
                    "n_treated": len(c["y_tr"]),
                    "n_control": len(c["y_c"]),
                    "treated_base_mean": float(c["y_tr"][:, c["base"]].mean()),
                }
            )
    return pd.DataFrame(rows)


def att_gt(pdf: pd.DataFrame) -> pd.DataFrame:
    """Group-time effects with never-treated controls reweighted to each cohort's strata (CEM weights)."""
    return att_gt_wide(to_wide(pdf))


def event_study(gt: pd.DataFrame) -> pd.DataFrame:
    if gt.empty:
        return pd.DataFrame(columns=["e", "att", "n_treated"])
    gt = gt.assign(wx=gt["att"] * gt["n_treated"])
    agg = gt.groupby("e", as_index=False).agg(wx=("wx", "sum"), n_treated=("n_treated", "sum"))
    agg["att"] = agg["wx"] / agg["n_treated"]  # cohort-size-weighted average of ATT(g, t) at each event time
    return agg[["e", "att", "n_treated"]]


def bootstrap_wide(wide: pd.DataFrame, reps: int = BOOTSTRAP, seed: int = 3) -> pd.DataFrame:
    """Prescriber-clustered bootstrap (resampling treated prescribers within each cohort and control prescribers),
    vectorised with NumPy: hundreds of replicates take seconds."""
    rng = np.random.default_rng(seed)
    cohorts = _cohorts(wide)
    if not cohorts:
        return pd.DataFrame(columns=["e", "lo", "hi"])
    draws: dict[int, list[float]] = {}
    for _ in range(reps):
        num: dict[int, float] = {}
        den: dict[int, float] = {}
        for c in cohorts:
            n_t, n_c = len(c["y_tr"]), len(c["y_c"])
            att = _att(c, rng.integers(0, n_t, n_t), rng.integers(0, n_c, n_c))
            for i, t in enumerate(c["years"]):
                if i == c["base"]:
                    continue
                e = t - c["g"]
                num[e] = num.get(e, 0.0) + att[i] * n_t
                den[e] = den.get(e, 0.0) + n_t
        for e in num:
            draws.setdefault(e, []).append(num[e] / den[e])
    es = sorted(draws)
    return pd.DataFrame(
        {
            "e": es,
            "lo": [float(np.quantile(draws[e], 0.025)) for e in es],
            "hi": [float(np.quantile(draws[e], 0.975)) for e in es],
        }
    )


def bootstrap(pdf: pd.DataFrame, reps: int = BOOTSTRAP, seed: int = 3) -> pd.DataFrame:
    return bootstrap_wide(to_wide(pdf), reps, seed)


def estimate_wide(brand: str, wide: pd.DataFrame, reps: int = BOOTSTRAP) -> tuple[pd.DataFrame, pd.DataFrame]:
    gt = att_gt_wide(wide)
    es = event_study(gt)
    if es.empty:
        return gt.assign(brand=brand), es.assign(brand=brand)
    es = es.merge(bootstrap_wide(wide, reps), on="e", how="left").assign(brand=brand)
    return gt.assign(brand=brand), es


def estimate(panel: Panel, reps: int = BOOTSTRAP) -> tuple[pd.DataFrame, pd.DataFrame]:
    return estimate_wide(panel.brand, to_wide(panel.df), reps)


SCHEMAS = {
    "causal_event_study": [
        ("e", "int"),
        ("att", "double"),
        ("n_treated", "double"),
        ("lo", "double"),
        ("hi", "double"),
        ("brand", "string"),
    ],
    "causal_att_gt": [
        ("g", "int"),
        ("t", "int"),
        ("e", "int"),
        ("att", "double"),
        ("n_treated", "bigint"),
        ("n_control", "bigint"),
        ("treated_base_mean", "double"),
        ("brand", "string"),
    ],
}


def _to_spark(spark: SparkSession, df: pd.DataFrame, schema: list[tuple[str, str]]) -> DataFrame:
    """Plain Python rows with an explicit schema. Avoids the pandas → Arrow path, which fails on Databricks for
    pandas' Arrow-backed string columns ("Cannot convert ChunkedArray to Array")."""
    cast = {"int": int, "bigint": int, "double": float, "string": str}
    rows = [
        tuple(None if pd.isna(v) else cast[t](v) for v, (_, t) in zip(rec, schema, strict=True))
        for rec in df[[c for c, _ in schema]].itertuples(index=False, name=None)
    ]
    return spark.createDataFrame(rows, ", ".join(f"{c} {t}" for c, t in schema))


def run(spark: SparkSession, env: Env | None = None, reps: int = BOOTSTRAP, write: bool = True) -> pd.DataFrame:
    import time

    env = env or Env()
    s, g = env.layout.silver, env.layout.gold
    payments = spark.table(env.table(s, "payments"))
    drug = spark.table(env.table(s, "prescriber_drug_year"))
    years = sorted(r.data_year for r in drug.select("data_year").distinct().collect())
    t0 = time.time()
    brands = top_paid_brands(payments, drug)
    log.info("causal study brands: %s (%.0fs)", brands, time.time() - t0)
    stage_inputs(spark, env, payments, drug, brands)
    log.info("inputs staged (%.0fs)", time.time() - t0)
    wide_all = build_wide(spark, env, brands, years)
    log.info("panels built: %d rows (%.0fs)", len(wide_all), time.time() - t0)
    all_gt, all_es = [], []
    for brand, wide in wide_all.groupby("brand"):
        gt, es = estimate_wide(str(brand), wide.drop(columns="brand").reset_index(drop=True), reps)
        log.info("%s: %d prescribers, %d treated (%.0fs)", brand, len(wide), int((wide.g > 0).sum()), time.time() - t0)
        all_gt.append(gt)
        all_es.append(es)
    es_all = pd.concat(all_es, ignore_index=True) if all_es else pd.DataFrame()
    gt_all = pd.concat(all_gt, ignore_index=True) if all_gt else pd.DataFrame()
    if write and not es_all.empty:
        for df, name in ((es_all, "causal_event_study"), (gt_all, "causal_att_gt")):
            _to_spark(spark, df, SCHEMAS[name]).write.format("delta").mode("overwrite").option(
                "overwriteSchema", "true"
            ).saveAsTable(env.table(g, name))
            spark.table(env.table(g, name)).coalesce(1).write.mode("overwrite").parquet(
                f"{env.volume_root}/exports/public/{name}"
            )
    return es_all
