"""Gold: facts, dimensions, peer benchmarks, risk scores and their validation.

Risk scoring compares each prescriber with peers (same specialty, same state, same year; national specialty
peers when the state group is too small) using robust z-scores, (x − median) / (1.4826 · MAD), so a few extreme
prescribers do not hide each other. Only the risky direction counts (high cost, high brand share, ...). An
isolation forest over the same z-scores catches unusual *combinations*. The final score is the mean of the two
percentile ranks, and the three features that contributed most are stored as plain-language reasons.

The score is a reason to look, never a finding. Validation is honest about that: features from year *t* are
checked against OIG exclusions dated *after* year *t*, with precision in the top 100 / 1,000 and lift over the
base rate, which is tiny and partly unrelated to prescribing.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import pandas as pd
from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from rxsentinel.spark.quality import Suite, run_suite
from rxsentinel.spark.session import Env

log = logging.getLogger("rxsentinel")

# feature -> (weight, plain-language reason when high)
FEATURES: dict[str, tuple[float, str]] = {
    "cost_per_beneficiary": (1.0, "drug cost per patient far above peers"),
    "brand_share": (1.0, "brand-name share far above peers"),
    "opioid_share": (1.5, "opioid share of claims far above peers"),
    "opioid_la_share": (1.5, "long-acting opioid share far above peers"),
    "day_supply_per_claim": (0.5, "days supplied per claim far above peers"),
    "payments_usd": (1.0, "industry payments received far above peers"),
}
# Heavy-tailed money measures are compared on a log scale: industry payments run from $0 to millions, and on the
# raw scale a $5,000 speaker fee against a $15 lunch median is "300 MADs" and swamps every other measure.
LOG_SCALE = {"payments_usd", "cost_per_beneficiary"}
MIN_PEERS = 30
MIN_CLAIMS = 50
Z_CAP = 10.0


def _write(df: DataFrame, env: Env, name: str) -> DataFrame:
    df.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(
        env.table(env.layout.gold, name)
    )
    return df.sparkSession.table(env.table(env.layout.gold, name))


def _safe_div(a: F.Column, b: F.Column) -> F.Column:
    return F.when(b.isNull() | (b == 0), None).otherwise(a / b)


def prescriber_year_features(py: DataFrame, payments: DataFrame) -> DataFrame:
    pay = payments.groupBy(F.col("npi"), F.col("program_year").alias("data_year")).agg(
        F.sum("amount_usd").cast("double").alias("payments_usd"),
        F.count("*").alias("payments_count"),
        F.countDistinct("manufacturer_id").alias("paying_manufacturers"),
    )
    return py.join(pay, ["npi", "data_year"], "left").select(
        "npi",
        "data_year",
        "specialty",
        "state",
        "total_claims",
        "total_beneficiaries",
        F.col("total_drug_cost").cast("double").alias("total_drug_cost"),
        _safe_div(F.col("total_drug_cost").cast("double"), F.col("total_beneficiaries")).alias("cost_per_beneficiary"),
        _safe_div(
            F.col("brand_claims"), F.coalesce("brand_claims", F.lit(0)) + F.coalesce("generic_claims", F.lit(0))
        ).alias("brand_share"),
        _safe_div(F.coalesce("opioid_claims", F.lit(0)), F.col("total_claims")).alias("opioid_share"),
        _safe_div(F.coalesce("opioid_la_claims", F.lit(0)), F.col("total_claims")).alias("opioid_la_share"),
        _safe_div(F.col("total_day_supply"), F.col("total_claims")).alias("day_supply_per_claim"),
        F.coalesce("payments_usd", F.lit(0.0)).alias("payments_usd"),
        F.coalesce("payments_count", F.lit(0)).alias("payments_count"),
        F.coalesce("paying_manufacturers", F.lit(0)).alias("paying_manufacturers"),
        (F.coalesce("total_claims", F.lit(0)) >= MIN_CLAIMS).alias("scored"),
    )


def _scale(f: str) -> F.Column:
    """The scale a feature is compared on (log1p for heavy-tailed money, raw otherwise)."""
    return F.log1p(F.col(f)) if f in LOG_SCALE else F.col(f)


def peer_benchmarks(features: DataFrame) -> DataFrame:
    """For specialty × state × year and specialty × national × year: raw p50/p90/p99 of every feature (for people),
    and the median and MAD on the comparison scale (for scoring)."""
    scored = features.where("scored").select("*", *[_scale(f).alias(f"_s_{f}") for f in FEATURES])
    out = []
    for level, keys in (("state", ["specialty", "state", "data_year"]), ("national", ["specialty", "data_year"])):
        med = scored.groupBy(*keys).agg(
            F.count("*").alias("peers"),
            *[F.percentile_approx(f, 0.5, 1000).alias(f"{f}_p50") for f in FEATURES],
            *[F.percentile_approx(f, 0.9, 1000).alias(f"{f}_p90") for f in FEATURES],
            *[F.percentile_approx(f, 0.99, 1000).alias(f"{f}_p99") for f in FEATURES],
            *[F.percentile_approx(f"_s_{f}", 0.5, 1000).alias(f"{f}_smed") for f in FEATURES],
        )
        dev = (
            scored.join(med.select(*keys, *[f"{f}_smed" for f in FEATURES]), keys)
            .groupBy(*keys)
            .agg(
                *[
                    F.percentile_approx(F.abs(F.col(f"_s_{f}") - F.col(f"{f}_smed")), 0.5, 1000).alias(f"{f}_mad")
                    for f in FEATURES
                ],
                # fallback spread when more than half the peers share one value (e.g. most received no payments)
                *[F.avg(F.abs(F.col(f"_s_{f}") - F.col(f"{f}_smed"))).alias(f"{f}_meanad") for f in FEATURES],
            )
        )
        b = med.join(dev, keys).withColumn("peer_level", F.lit(level))
        if level == "national":
            b = b.withColumn("state", F.lit(None).cast("string"))
        out.append(b)
    cols = out[0].columns
    return out[0].unionByName(out[1].select(*cols))


def score(features: DataFrame, bench: DataFrame) -> DataFrame:
    """Robust z per feature against the state peer group when it has MIN_PEERS, else national specialty peers."""
    st = bench.where(f"peer_level = 'state' and peers >= {MIN_PEERS}")
    nat = bench.where("peer_level = 'national'")
    stats = ["peers", *[f"{f}_{k}" for f in FEATURES for k in ("smed", "mad", "meanad")]]
    j = (
        features.where("scored")
        .join(
            st.select("specialty", "state", "data_year", *[F.col(c).alias(f"s_{c}") for c in stats]),
            ["specialty", "state", "data_year"],
            "left",
        )
        .join(
            nat.select("specialty", "data_year", *[F.col(c).alias(f"n_{c}") for c in stats]),
            ["specialty", "data_year"],
            "left",
        )
    )
    use_state = F.col("s_peers").isNotNull()
    z_cols, contrib = [], []
    for f, (w, _) in FEATURES.items():
        med = F.when(use_state, F.col(f"s_{f}_smed")).otherwise(F.col(f"n_{f}_smed"))
        mad = F.when(use_state, F.col(f"s_{f}_mad")).otherwise(F.col(f"n_{f}_mad"))
        meanad = F.when(use_state, F.col(f"s_{f}_meanad")).otherwise(F.col(f"n_{f}_meanad"))
        # 1.4826·MAD estimates the SD for normal data; when MAD is 0, 1.2533·(mean absolute deviation) does
        spread = F.when(mad > 0, F.lit(1.4826) * mad).when(meanad > 0, F.lit(1.2533) * meanad)
        z = F.when(spread.isNull(), None).otherwise((_scale(f) - med) / spread)
        z_cols.append(z.alias(f"z_{f}"))
        contrib.append((F.least(F.greatest(F.coalesce(z, F.lit(0.0)), F.lit(0.0)), F.lit(Z_CAP)) * w).alias(f"c_{f}"))
    total_w = sum(w for w, _ in FEATURES.values())
    df = j.select(
        "npi",
        "data_year",
        "specialty",
        "state",
        "total_claims",
        "total_drug_cost",
        "total_beneficiaries",
        *FEATURES.keys(),
        F.when(use_state, "state").otherwise("national").alias("peer_level"),
        F.when(use_state, F.col("s_peers")).otherwise(F.col("n_peers")).alias("peer_count"),
        *z_cols,
        *contrib,
    )
    df = df.withColumn("z_score", sum((F.col(f"c_{f}") for f in FEATURES), F.lit(0.0)) / F.lit(total_w))
    # top three reasons: the largest weighted contributions above zero
    arr = F.array(
        *[F.struct(F.col(f"c_{f}").alias("v"), F.lit(reason).alias("r")) for f, (_, reason) in FEATURES.items()]
    )
    # sort_array on structs orders by the first field (v); descending, keep contributions worth mentioning
    top = F.slice(F.sort_array(F.filter(arr, lambda x: x["v"] > 0.5), asc=False), 1, 3)
    return df.withColumn("reasons", F.transform(top, lambda x: x["r"])).drop(*[f"c_{f}" for f in FEATURES])


def isolation_forest(df: DataFrame, seed: int = 7) -> DataFrame:
    """Per-year isolation forest over the z-scores (missing z = 0, i.e. at the peer median).

    Fitted on the driver, one year at a time: about a million prescribers × six numbers is well under 100 MB,
    and it avoids Arrow-based pandas UDFs, whose JVM requirements differ between runtimes."""
    from sklearn.ensemble import IsolationForest

    spark = df.sparkSession
    zf = [f"z_{f}" for f in FEATURES]
    parts = []
    for (year,) in df.select("data_year").distinct().orderBy("data_year").collect():
        rows = df.where(F.col("data_year") == year).select("npi", *zf).collect()
        if not rows:
            continue
        pdf = pd.DataFrame(rows, columns=["npi", *zf])
        x = pdf[zf].astype(float).fillna(0.0).clip(-Z_CAP, Z_CAP).to_numpy()
        if len(pdf) >= 50:
            model = IsolationForest(n_estimators=200, max_samples=min(4096, len(pdf)), random_state=seed, n_jobs=1)
            model.fit(x)
            scores = (-model.score_samples(x)).tolist()
        else:
            scores = [0.0] * len(pdf)
        parts.append(
            spark.createDataFrame(
                list(zip(pdf["npi"].tolist(), [int(year)] * len(pdf), scores, strict=True)),
                "npi string, data_year int, iforest_score double",
            )
        )
    if not parts:
        return df.withColumn("iforest_score", F.lit(None).cast("double"))
    scored = parts[0]
    for p in parts[1:]:
        scored = scored.unionByName(p)
    return df.join(scored, ["npi", "data_year"], "left")


def combine(df: DataFrame) -> DataFrame:
    w = Window.partitionBy("data_year")
    return (
        df.withColumn("z_pct", F.percent_rank().over(w.orderBy("z_score")))
        .withColumn("if_pct", F.percent_rank().over(w.orderBy("iforest_score")))
        .withColumn("risk_score", F.round((F.col("z_pct") + F.col("if_pct")) / 2 * 100, 2))
        .withColumn("risk_rank", F.row_number().over(w.orderBy(F.desc("risk_score"), F.desc("z_score"), "npi")))
        .drop("z_pct", "if_pct")
    )


def label_exclusions(risk: DataFrame, exclusions: DataFrame) -> DataFrame:
    """excluded_after: the NPI was excluded by OIG after the end of the feature year (never before)."""
    exc = exclusions.where("npi is not null").groupBy("npi").agg(F.min("exclusion_date").alias("first_exclusion_date"))
    return (
        risk.join(exc, "npi", "left")
        .withColumn(
            "excluded_after",
            F.coalesce(
                F.col("first_exclusion_date") > F.make_date(F.col("data_year"), F.lit(12), F.lit(31)), F.lit(False)
            ),
        )
        .withColumn(
            "excluded_before",
            F.coalesce(
                F.col("first_exclusion_date") <= F.make_date(F.col("data_year"), F.lit(12), F.lit(31)), F.lit(False)
            ),
        )
    )


def validate(risk: DataFrame) -> DataFrame:
    """Per year and per score: base rate, precision@k, lift@k. Prescribers already excluded are left out."""
    rows = []
    eval_df = risk.where("not excluded_before")
    for (year,) in eval_df.select("data_year").distinct().orderBy("data_year").collect():
        y = eval_df.where(F.col("data_year") == year)
        n = y.count()
        positives = y.where("excluded_after").count()
        base = positives / n if n else 0.0
        for name, col in (("combined", "risk_score"), ("peer_z", "z_score"), ("isolation_forest", "iforest_score")):
            ranked = y.orderBy(F.desc(col), "npi")
            for k in (100, 1000):
                hits = ranked.limit(k).where("excluded_after").count()
                p = hits / min(k, n) if n else 0.0
                rows.append((int(year), name, k, n, positives, base, hits, p, (p / base) if base else None))
    return risk.sparkSession.createDataFrame(
        rows,
        "data_year int, score string, k int, prescribers long, positives long, base_rate double, hits long, "
        "precision_at_k double, lift double",
    ).withColumn("validated_at", F.lit(datetime.now(timezone.utc).replace(tzinfo=None)).cast("timestamp"))


def specialty_drug_share(drug: DataFrame) -> DataFrame:
    """For each specialty × year, each drug's share of that specialty's claims, and how many prescribers used it:
    the baseline a single prescriber's drug mix is compared with. Drugs used by fewer than 11 prescribers in the
    specialty are left out (small cells)."""
    tot = drug.groupBy("specialty", "data_year").agg(
        F.sum("total_claims").alias("specialty_claims"), F.countDistinct("npi").alias("specialty_prescribers")
    )
    by = drug.groupBy("specialty", "data_year", "brand_name", "generic_name").agg(
        F.sum("total_claims").alias("claims"),
        F.countDistinct("npi").alias("prescribers"),
        F.sum("total_drug_cost").alias("drug_cost"),
    )
    return (
        by.join(tot, ["specialty", "data_year"])
        .where(F.col("prescribers") >= 11)
        .withColumn("claim_share", F.col("claims") / F.col("specialty_claims"))
        .withColumn("prescriber_share", F.col("prescribers") / F.col("specialty_prescribers"))
    )


def run(spark: SparkSession, env: Env | None = None, run_id: str | None = None) -> None:
    env = env or Env()
    env.ensure_schemas(spark)
    run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    s = env.layout.silver

    def t(name: str) -> DataFrame:
        return spark.table(env.table(s, name))

    drug = (
        t("prescriber_drug_year")
        .join(
            t("drug_class").select(
                "brand_name", "generic_name", "is_opioid", "is_opioid_long_acting", "is_antibiotic", "is_antipsychotic"
            ),
            ["brand_name", "generic_name"],
            "left",
        )
        .withColumn("is_brand", F.upper(F.col("brand_name")) != F.upper(F.col("generic_name")))
    )
    fct_drug = _write(drug.drop("_source_sha256"), env, "fct_prescriber_drug_year")
    _write(
        t("drug_class")
        .drop("national_prescribers")
        .join(
            fct_drug.groupBy("brand_name", "generic_name").agg(F.sum("total_claims").alias("claims_all_years")),
            ["brand_name", "generic_name"],
            "left",
        ),
        env,
        "dim_drug",
    )
    _write(t("payments").drop("change_type"), env, "fct_payments")
    if env.exists(spark, s, "provider_history"):
        _write(
            t("provider_history").withColumn(
                "prescriber_sk", F.sha2(F.concat_ws("|", "npi", F.col("valid_from").cast("string")), 256)
            ),
            env,
            "dim_prescriber",
        )

    _write(specialty_drug_share(fct_drug), env, "agg_specialty_drug_share")
    feats = _write(prescriber_year_features(t("prescriber_year"), t("payments")), env, "fct_prescriber_year")
    bench = _write(peer_benchmarks(feats), env, "agg_peer_benchmarks")
    risk = combine(isolation_forest(score(feats, bench)))
    risk = _write(label_exclusions(risk, t("exclusions")), env, "risk_prescriber_year")
    _write(validate(risk), env, "risk_validation")

    run_suite(
        spark,
        env,
        spark.table(env.table(env.layout.gold, "risk_prescriber_year")),
        Suite("gold_risk_prescriber_year")
        .expect("expect_compound_columns_to_be_unique", column_list=["npi", "data_year"])
        .expect("expect_column_values_to_be_between", column="risk_score", min_value=0, max_value=100)
        .expect("expect_column_values_to_not_be_null", column="risk_rank"),
        run_id,
    )
    run_suite(
        spark,
        env,
        fct_drug,
        Suite("gold_fct_prescriber_drug_year")
        .expect("expect_compound_columns_to_be_unique", column_list=["npi", "data_year", "brand_name", "generic_name"])
        .expect("expect_column_values_to_be_between", column="total_drug_cost", min_value=0),
        run_id,
    )
    export(spark, env)
    log.info("gold built for run %s", run_id)


MIN_CELL = 11  # CMS's own small-cell rule: groups smaller than 11 are not published
TOP_DRUG_PRESCRIBERS = 5000  # per year: drug-level detail is published for the highest-ranked prescribers only


def _salt(spark: SparkSession, env: Env) -> str:
    """Secret salt for public pseudonyms, created once and kept in the private volume. A plain hash of an NPI
    would be reversible (the NPI registry is public), a salted one is not without the salt."""
    import secrets

    path = f"{env.volume_root}/_state/pseudonym_salt.txt"
    try:
        return spark.read.text(path).first()[0].strip()  # type: ignore[index]
    except Exception:  # noqa: BLE001 - first run
        salt = secrets.token_hex(32)
        spark.createDataFrame([(salt,)], "value string").coalesce(1).write.mode("overwrite").text(path)
        return salt


def export(spark: SparkSession, env: Env) -> None:
    """Publish the public, de-identified extract the live app serves.

    The public app is an *analyst* view: prescribers appear under a salted pseudonym, never a name or NPI; city
    is dropped; any specialty × state peer group smaller than 11 is suppressed. Names and NPIs stay in Unity
    Catalog behind the investigator role. The app never queries Databricks directly, so the demo does not depend
    on a workspace that sleeps or hits its daily quota."""
    salt = _salt(spark, env)
    g = env.layout.gold

    def pseud(col: str = "npi") -> F.Column:
        return F.concat(F.lit("RX-"), F.upper(F.substring(F.sha2(F.concat(F.lit(salt), F.col(col)), 256), 1, 10)))

    out = f"{env.volume_root}/exports/public"
    risk = spark.table(env.table(g, "risk_prescriber_year"))
    big = risk.groupBy("specialty", "state", "data_year").count().where(F.col("count") >= MIN_CELL).drop("count")
    risk_pub = (
        risk.join(big, ["specialty", "state", "data_year"])
        .withColumn("prescriber_id", pseud())
        .withColumn("reasons", F.concat_ws("; ", "reasons"))
        .drop("npi", "first_exclusion_date")
    )
    risk_pub.coalesce(4).write.mode("overwrite").parquet(f"{out}/risk_prescriber_year")

    # only prescribers that survived small-cell suppression above, so every drug row has a published prescriber
    top = (
        risk.where(F.col("risk_rank") <= TOP_DRUG_PRESCRIBERS)
        .join(big, ["specialty", "state", "data_year"])
        .select("npi", "data_year")
    )
    drugs = (
        spark.table(env.table(g, "fct_prescriber_drug_year"))
        .join(top, ["npi", "data_year"])
        .withColumn("prescriber_id", pseud())
        .drop("npi")
    )
    drugs.coalesce(4).write.mode("overwrite").parquet(f"{out}/prescriber_drug_year")

    for name in ("risk_validation", "agg_peer_benchmarks", "dim_drug", "agg_specialty_drug_share"):
        df = spark.table(env.table(g, name))
        if name == "agg_peer_benchmarks":
            df = df.where(F.col("peers") >= MIN_CELL)
        df.coalesce(1).write.mode("overwrite").parquet(f"{out}/{name}")
    quality = spark.table(env.table(env.layout.ops, "quality_results"))
    quality.coalesce(1).write.mode("overwrite").parquet(f"{out}/quality_results")
    log.info("public export written to %s", out)
