"""Silver: typed, validated, conformed tables, with PII removed and full provider history.

* ``prescriber_drug_year``  NPI × drug × year, from Part D "by Provider and Drug"
* ``prescriber_year``       NPI × year profile and totals, from Part D "by Provider"
* ``payments``              one industry payment to a physician or practitioner, from Open Payments
* ``exclusions``            OIG exclusions; date of birth reduced to year, street address and ZIP dropped
* ``legacy_provider`` / ``legacy_provider_location`` / ``legacy_specialty``
                            the Oracle system's tables, rebuilt from incremental extracts
* ``provider_history``      SCD Type 2 prescriber history built from those extracts

Each table is rebuilt from the newest bronze load of every year, so a re-issued CMS file replaces the old
version cleanly. Every rule failure is quarantined (see ``quality.py``) and the Oracle migration is reconciled
against the figures Oracle itself reported at extract time.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from rxsentinel.legacy.schema import spark_checksum_expr
from rxsentinel.spark.bronze import latest_load
from rxsentinel.spark.quality import QualityError, Rule, apply_rules
from rxsentinel.spark.session import Env

log = logging.getLogger("rxsentinel")


# --- helpers ---------------------------------------------------------------------------------------------


def npi_is_valid(col: str) -> str:
    """Spark SQL that is TRUE when ``col`` is a 10-digit NPI with a correct check digit (Luhn over '80840' +
    the first nine digits; the prefix contributes a constant 24)."""
    d = [f"try_cast(substr({col}, {i}, 1) as int)" for i in range(1, 11)]

    def dbl(x: str) -> str:
        return f"(case when 2*{x} > 9 then 2*{x} - 9 else 2*{x} end)"

    total = " + ".join(["24"] + [dbl(d[i]) if i % 2 == 0 else d[i] for i in range(9)])
    return f"({col} rlike '^[12][0-9]{{9}}$' and (10 - (({total}) % 10)) % 10 = {d[9]})"


def num(col: str, kind: str = "double") -> F.Column:
    """Cast published numbers (text) to a type; blank and CMS suppression markers become NULL.

    try_cast, so one malformed value becomes NULL (and is then caught by a rule) instead of failing the run under
    ANSI mode. Whole numbers published as '9533.0' are read through DOUBLE so they still cast to an integer."""
    c = F.trim(F.col(col))
    clean = F.when(c.isNull() | (c == "") | c.isin("*", "#"), None).otherwise(c)
    if kind in ("int", "bigint"):
        d = F.expr(f"try_cast({_q(col)} as double)")
        d = F.when(clean.isNull(), None).otherwise(d)
        return F.when(d == F.floor(d), d.cast(kind))
    return F.when(clean.isNull(), None).otherwise(F.expr(f"try_cast(trim({_q(col)}) as {kind})"))


def _q(col: str) -> str:
    return f"`{col}`"


def text(col: str) -> F.Column:
    c = F.trim(F.col(col))
    return F.when(c == "", None).otherwise(c)


def dedupe(df: DataFrame, keys: list[str], order: F.Column) -> tuple[DataFrame, int]:
    w = Window.partitionBy(*keys).orderBy(order)
    ranked = df.withColumn("_rn", F.row_number().over(w))
    dupes = ranked.where("_rn > 1").count()
    return ranked.where("_rn = 1").drop("_rn"), dupes


def _write(df: DataFrame, env: Env, name: str, partition: str | None = None) -> None:
    w = df.write.format("delta").mode("overwrite").option("overwriteSchema", "true")
    if partition:
        w = w.partitionBy(partition)
    w.saveAsTable(env.table(env.layout.silver, name))


# --- Part D ----------------------------------------------------------------------------------------------

DRUG_RULES = [
    Rule("npi_valid", npi_is_valid("npi"), 0.001, "NPI must be 10 digits with a valid check digit"),
    Rule("year_parsed", "data_year between 2013 and 2100", 0.0),
    Rule("drug_named", "generic_name is not null", 0.001),
    Rule("claims_positive", "total_claims > 0", 0.001),
    Rule("cost_non_negative", "total_drug_cost >= 0", 0.001),
    Rule("supply_non_negative", "total_day_supply >= 0", 0.001),
]


def build_prescriber_drug_year(spark: SparkSession, env: Env, run_id: str) -> DataFrame:
    b = latest_load(spark, env, "partd_prescriber_drug")
    df = b.select(
        text("Prscrbr_NPI").alias("npi"),
        F.expr("try_cast(_source_year as int)").alias("data_year"),
        text("Brnd_Name").alias("brand_name"),
        text("Gnrc_Name").alias("generic_name"),
        text("Prscrbr_Type").alias("specialty"),
        F.upper(text("Prscrbr_State_Abrvtn")).alias("state"),
        num("Tot_Clms", "bigint").alias("total_claims"),
        num("Tot_30day_Fills").alias("total_30day_fills"),
        num("Tot_Day_Suply", "bigint").alias("total_day_supply"),
        num("Tot_Drug_Cst", "decimal(18,2)").alias("total_drug_cost"),
        num("Tot_Benes", "bigint").alias("total_beneficiaries"),
        (F.trim(F.col("GE65_Sprsn_Flag")).isin("*", "#")).alias("ge65_suppressed"),
        F.col("_source_sha256"),
    )
    df = apply_rules(spark, env, df, "prescriber_drug_year", DRUG_RULES, run_id)
    df, dupes = dedupe(df, ["npi", "data_year", "brand_name", "generic_name"], F.col("total_claims").desc())
    if dupes:
        log.warning("prescriber_drug_year: %d duplicate keys removed", dupes)
    _write(df, env, "prescriber_drug_year", "data_year")
    return spark.table(env.table(env.layout.silver, "prescriber_drug_year"))


PRESCRIBER_RULES = [
    Rule("npi_valid", npi_is_valid("npi"), 0.001),
    Rule("claims_positive", "total_claims > 0", 0.001),
    Rule(
        "brand_generic_within_total",
        "coalesce(brand_claims, 0) + coalesce(generic_claims, 0) <= total_claims + 1",
        0.01,
    ),
]


def build_prescriber_year(spark: SparkSession, env: Env, run_id: str) -> DataFrame:
    b = latest_load(spark, env, "partd_prescriber")
    df = b.select(
        text("Prscrbr_NPI").alias("npi"),
        F.expr("try_cast(_source_year as int)").alias("data_year"),
        text("Prscrbr_Ent_Cd").alias("entity_code"),
        text("Prscrbr_Last_Org_Name").alias("last_or_org_name"),
        text("Prscrbr_First_Name").alias("first_name"),
        text("Prscrbr_Crdntls").alias("credentials"),
        text("Prscrbr_Type").alias("specialty"),
        text("Prscrbr_City").alias("city"),
        F.upper(text("Prscrbr_State_Abrvtn")).alias("state"),
        text("Prscrbr_Zip5").alias("zip5"),
        num("Prscrbr_RUCA").alias("ruca"),
        num("Tot_Clms", "bigint").alias("total_claims"),
        num("Tot_Drug_Cst", "decimal(18,2)").alias("total_drug_cost"),
        num("Tot_Benes", "bigint").alias("total_beneficiaries"),
        num("Tot_Day_Suply", "bigint").alias("total_day_supply"),
        num("Brnd_Tot_Clms", "bigint").alias("brand_claims"),
        num("Gnrc_Tot_Clms", "bigint").alias("generic_claims"),
        num("Opioid_Tot_Clms", "bigint").alias("opioid_claims"),
        num("Opioid_LA_Tot_Clms", "bigint").alias("opioid_la_claims"),
        num("Antbtc_Tot_Clms", "bigint").alias("antibiotic_claims"),
        num("Antpsyct_GE65_Tot_Clms", "bigint").alias("antipsychotic_65plus_claims"),
        num("Bene_Avg_Age").alias("bene_avg_age"),
        num("Bene_Avg_Risk_Scre").alias("bene_avg_risk_score"),
    )
    df = apply_rules(spark, env, df, "prescriber_year", PRESCRIBER_RULES, run_id)
    df, _ = dedupe(df, ["npi", "data_year"], F.col("total_claims").desc())
    _write(df, env, "prescriber_year")
    return spark.table(env.table(env.layout.silver, "prescriber_year"))


def build_drug_class(spark: SparkSession, env: Env, run_id: str) -> DataFrame:
    """One row per brand × generic name with CMS's own drug-class flags (opioid, long-acting opioid, antibiotic,
    antipsychotic), taken from the national rows of the geography file; the newest year wins."""
    b = latest_load(spark, env, "partd_geo_drug").where(F.col("Prscrbr_Geo_Lvl") == "National")

    def flag(c: str) -> F.Column:
        return F.trim(F.col(c)) == "Y"

    df = b.select(
        text("Brnd_Name").alias("brand_name"),
        text("Gnrc_Name").alias("generic_name"),
        F.expr("try_cast(_source_year as int)").alias("data_year"),
        flag("Opioid_Drug_Flag").alias("is_opioid"),
        flag("Opioid_LA_Drug_Flag").alias("is_opioid_long_acting"),
        flag("Antbtc_Drug_Flag").alias("is_antibiotic"),
        flag("Antpsyct_Drug_Flag").alias("is_antipsychotic"),
        num("Tot_Prscrbrs", "bigint").alias("national_prescribers"),
    )
    df = apply_rules(spark, env, df, "drug_class", [Rule("drug_named", "generic_name is not null", 0.001)], run_id)
    df, _ = dedupe(df, ["brand_name", "generic_name"], F.col("data_year").desc())
    _write(df, env, "drug_class")
    return spark.table(env.table(env.layout.silver, "drug_class"))


# --- Open Payments ---------------------------------------------------------------------------------------

PAYMENT_RULES = [
    Rule("npi_valid", npi_is_valid("npi"), 0.01),
    Rule("amount_non_negative", "amount_usd >= 0", 0.001),
    Rule("date_in_program_year", "year(payment_date) = program_year", 0.01),
    Rule("manufacturer_named", "manufacturer_id is not null", 0.001),
]


def build_payments(spark: SparkSession, env: Env, run_id: str) -> DataFrame:
    b = latest_load(spark, env, "open_payments_general")
    people = b.where(
        F.col("Covered_Recipient_Type").isin(
            "Covered Recipient Physician", "Covered Recipient Non-Physician Practitioner"
        )
    )
    df = people.select(
        text("Record_ID").alias("payment_id"),
        F.expr("try_cast(_source_year as int)").alias("program_year"),
        text("Covered_Recipient_NPI").alias("npi"),
        text("Covered_Recipient_Type").alias("recipient_type"),
        F.upper(text("Recipient_State")).alias("recipient_state"),
        text("Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID").alias("manufacturer_id"),
        text("Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name").alias("manufacturer_name"),
        num("Total_Amount_of_Payment_USDollars", "decimal(18,2)").alias("amount_usd"),
        F.expr("cast(try_to_timestamp(trim(Date_of_Payment), 'MM/dd/yyyy') as date)").alias("payment_date"),
        num("Number_of_Payments_Included_in_Total_Amount", "int").alias("payments_in_total"),
        text("Form_of_Payment_or_Transfer_of_Value").alias("form"),
        text("Nature_of_Payment_or_Transfer_of_Value").alias("nature"),
        text("Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_1").alias("product_type_1"),
        F.upper(text("Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_1")).alias("product_name_1"),
        text("Associated_Drug_or_Biological_NDC_1").alias("product_ndc_1"),
        text("Change_Type").alias("change_type"),
    )
    df = apply_rules(spark, env, df, "payments", PAYMENT_RULES, run_id)
    df, dupes = dedupe(df, ["payment_id", "program_year"], F.col("payment_date").desc())
    if dupes:
        log.warning("payments: %d duplicate record IDs removed", dupes)
    _write(df, env, "payments", "program_year")
    return spark.table(env.table(env.layout.silver, "payments"))


# --- OIG exclusions --------------------------------------------------------------------------------------

EXCLUSION_RULES = [
    Rule("exclusion_date_parsed", "exclusion_date is not null", 0.001),
    Rule("npi_valid_when_present", f"npi is null or {npi_is_valid('npi')}", 0.01),
]


def _yyyymmdd(col: str) -> F.Column:
    c = F.trim(F.col(col))
    return F.when(c.isNull() | (c == "00000000"), None).otherwise(
        F.expr(f"cast(try_to_timestamp(trim({_q(col)}), 'yyyyMMdd') as date)")
    )


def build_exclusions(spark: SparkSession, env: Env, run_id: str) -> DataFrame:
    b = latest_load(spark, env, "leie_exclusions")
    npi = F.trim(F.col("NPI"))
    df = b.select(
        F.when(npi.isNull() | (npi == "0000000000") | (npi == ""), None).otherwise(npi).alias("npi"),
        text("LASTNAME").alias("last_name"),
        text("FIRSTNAME").alias("first_name"),
        text("BUSNAME").alias("business_name"),
        text("GENERAL").alias("general_category"),
        text("SPECIALTY").alias("specialty"),
        text("CITY").alias("city"),
        F.upper(text("STATE")).alias("state"),
        text("EXCLTYPE").alias("exclusion_type"),
        _yyyymmdd("EXCLDATE").alias("exclusion_date"),
        _yyyymmdd("REINDATE").alias("reinstatement_date"),
        # PII minimisation: keep birth year only; ADDRESS and ZIP are not carried into silver at all.
        F.when(F.trim(F.col("DOB")).rlike("^[0-9]{8}$"), F.substring(F.trim(F.col("DOB")), 1, 4).cast("int")).alias(
            "birth_year"
        ),
        F.col("_source_sha256"),
    )
    df = apply_rules(spark, env, df, "exclusions", EXCLUSION_RULES, run_id)
    _write(df, env, "exclusions")
    return spark.table(env.table(env.layout.silver, "exclusions"))


# --- Oracle legacy migration + SCD2 ----------------------------------------------------------------------

TRACKED = [
    "entity_cd",
    "last_org_name",
    "first_name",
    "middle_initial",
    "credentials",
    "specialty_desc",
    "city",
    "state_cd",
    "zip5",
    "active_flag",
]


def _merge(spark: SparkSession, env: Env, df: DataFrame, name: str, key: str) -> None:
    target = env.table(env.layout.silver, name)
    if not env.exists(spark, env.layout.silver, name):
        df.write.format("delta").saveAsTable(target)
        return
    df.createOrReplaceTempView("_src")
    spark.sql(
        f"MERGE INTO {target} t USING _src s ON t.{key} = s.{key} "
        "WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *"
    )


def _current_view(spark: SparkSession, env: Env) -> DataFrame:
    p = spark.table(env.table(env.layout.silver, "legacy_provider"))
    loc = spark.table(env.table(env.layout.silver, "legacy_provider_location"))
    s = spark.table(env.table(env.layout.silver, "legacy_specialty"))
    return (
        p.join(s.select("specialty_id", "specialty_desc"), "specialty_id", "left")
        .join(loc.withColumnRenamed("last_updated_ts", "loc_updated_ts"), "provider_id", "left")
        .withColumn("last_updated_ts", F.greatest("last_updated_ts", F.coalesce("loc_updated_ts", "last_updated_ts")))
    )


def reconcile(spark: SparkSession, env: Env, expected: dict[str, int]) -> dict[str, int]:
    cur = _current_view(spark, env)
    upper = cur.select(
        *[
            F.col(c.lower()).alias(c)
            for c in [
                "npi",
                "entity_cd",
                "last_org_name",
                "first_name",
                "middle_initial",
                "credentials",
                "specialty_desc",
                "city",
                "state_cd",
                "zip5",
                "active_flag",
            ]
        ]
    )
    got = upper.selectExpr(
        "count(*) as rows",
        "count(distinct npi) as distinct_npi",
        "sum(case when active_flag = 'Y' then 1 else 0 end) as active",
        f"{spark_checksum_expr()} as checksum",
    ).first()
    assert got is not None
    actual = {k: int(got[k] or 0) for k in ("rows", "distinct_npi", "active", "checksum")}
    if actual != {k: int(expected[k]) for k in actual}:
        raise QualityError(f"Oracle migration does not reconcile: Oracle reported {expected}, silver has {actual}")
    return actual


def apply_legacy_extracts(spark: SparkSession, env: Env) -> int:
    """Apply every not-yet-applied Oracle extract in watermark order; SCD2 + reconcile after each one."""
    env.ensure_schemas(spark)
    path = f"{env.volume_root}/_manifests/oracle_provider"
    try:
        manifests = sorted(
            (json.loads(r.value) for r in spark.read.text(f"{path}/*.json", wholetext=True).collect()),
            key=lambda m: m["watermark_to"],
        )
    except Exception as e:  # noqa: BLE001
        if "PATH_NOT_FOUND" in str(e) or "does not exist" in str(e):
            return 0
        raise
    audit_t = env.table(env.layout.ops, "legacy_extract_audit")
    done = set()
    if env.exists(spark, env.layout.ops, "legacy_extract_audit"):
        done = {r.watermark_to for r in spark.table(audit_t).select("watermark_to").collect()}

    applied = 0
    for m in manifests:
        if m["watermark_to"] in done:
            continue
        read = {k: spark.read.parquet(f"{env.volume_root}/{v}") for k, v in m["files"].items()}
        # Oracle TIMESTAMP has no time zone, so it stays TIMESTAMP_NTZ end to end (no session-zone shifts).
        lower = {
            k: df.select(
                *[
                    (F.col(c).cast("timestamp_ntz") if c.endswith("_TS") else F.col(c)).alias(c.lower())
                    for c in df.columns
                ]
            )
            for k, df in read.items()
        }
        _merge(spark, env, lower["provider"], "legacy_provider", "provider_id")
        _merge(spark, env, lower["provider_location"], "legacy_provider_location", "provider_id")
        lower["specialty"].write.format("delta").mode("overwrite").saveAsTable(
            env.table(env.layout.silver, "legacy_specialty")
        )

        changed_ids = (
            lower["provider"].select("provider_id").union(lower["provider_location"].select("provider_id")).distinct()
        )
        changes = _current_view(spark, env).join(changed_ids, "provider_id")
        _scd2(spark, env, changes)
        result = reconcile(spark, env, m["reconciliation"])

        spark.createDataFrame(
            [
                (
                    m["watermark_from"],
                    m["watermark_to"],
                    json.dumps(m["rows"]),
                    json.dumps(result),
                    datetime.now(timezone.utc).replace(tzinfo=None),
                )
            ],
            "watermark_from string, watermark_to string, rows string, reconciliation string, applied_at timestamp",
        ).write.format("delta").mode("append").saveAsTable(audit_t)
        log.info("legacy extract %s applied and reconciled: %s", m["watermark_to"], result)
        applied += 1
    return applied


def _scd2(spark: SparkSession, env: Env, changes: DataFrame) -> None:
    """Close the current version of every provider whose tracked attributes changed; open a new one."""
    target = env.table(env.layout.silver, "provider_history")
    hashed = changes.select(
        "npi",
        *TRACKED,
        F.col("last_updated_ts").alias("valid_from"),
        F.sha2(F.concat_ws("|", *[F.coalesce(F.col(c), F.lit("")) for c in TRACKED]), 256).alias("attr_hash"),
    )
    if not env.exists(spark, env.layout.silver, "provider_history"):
        (
            hashed.withColumn("valid_to", F.lit(None).cast("timestamp_ntz"))
            .withColumn("is_current", F.lit(True))
            .write.format("delta")
            .saveAsTable(target)
        )
        return
    hashed.createOrReplaceTempView("_chg")
    # Rows to close: current versions whose hash differs. Then insert new versions for new or changed NPIs.
    spark.sql(f"""
        MERGE INTO {target} t
        USING (SELECT c.* FROM _chg c JOIN {target} h ON h.npi = c.npi AND h.is_current AND h.attr_hash <> c.attr_hash) s
        ON t.npi = s.npi AND t.is_current
        WHEN MATCHED THEN UPDATE SET t.is_current = false, t.valid_to = s.valid_from""")
    spark.sql(f"""
        INSERT INTO {target}
        SELECT c.npi, {", ".join("c." + x for x in TRACKED)}, c.valid_from, c.attr_hash,
               CAST(NULL AS TIMESTAMP_NTZ) AS valid_to, true AS is_current
          FROM _chg c LEFT JOIN {target} h ON h.npi = c.npi AND h.is_current
         WHERE h.npi IS NULL""")


def _bronze_fingerprint(spark: SparkSession, env: Env) -> str:
    """What bronze holds right now: every loaded file's checksum. Silver is rebuilt only when this changes."""
    if not env.exists(spark, env.layout.ops, "load_audit"):
        return ""
    rows = (
        spark.table(env.table(env.layout.ops, "load_audit")).select("source_sha256").orderBy("source_sha256").collect()
    )
    import hashlib

    return hashlib.sha256("|".join(r[0] for r in rows).encode()).hexdigest()


def run(spark: SparkSession, env: Env | None = None, run_id: str | None = None, force: bool = False) -> None:
    env = env or Env()
    env.ensure_schemas(spark)
    run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    fp = _bronze_fingerprint(spark, env)
    state_t = env.table(env.layout.ops, "silver_state")
    if not force and fp and env.exists(spark, env.layout.ops, "silver_state"):
        last = spark.table(state_t).orderBy(F.desc("built_at")).first()
        if last is not None and last["bronze_fingerprint"] == fp and env.exists(spark, env.layout.silver, "drug_class"):
            log.info("bronze unchanged since the last silver build; rebuilding only the legacy migration")
            apply_legacy_extracts(spark, env)
            return
    build_exclusions(spark, env, run_id)
    build_prescriber_year(spark, env, run_id)
    build_payments(spark, env, run_id)
    build_prescriber_drug_year(spark, env, run_id)
    build_drug_class(spark, env, run_id)
    apply_legacy_extracts(spark, env)
    spark.createDataFrame(
        [(fp, run_id, datetime.now(timezone.utc).replace(tzinfo=None))],
        "bronze_fingerprint string, run_id string, built_at timestamp",
    ).write.format("delta").mode("append").saveAsTable(state_t)
