# 011. DuckDB, not Databricks, for the claims warehouse

**Context.** The payer-side module works on CMS's synthetic Medicare RIF files: 2 GB of pipe-delimited text,
8,671 beneficiaries, about 2.4 million claim lines. The prescriber pipeline runs on Databricks because its sources are
50+ GB a year. The question was whether the claims module should share that platform.

**Decision.** Land the files as Parquet and build the warehouse with dbt on DuckDB, in one CI job. On a two-core machine
landing takes about 20 seconds and the full `dbt build`, with every test, under 30 seconds.

**Consequences.**
- No cluster start-up, no serverless quota, no Databricks secrets for this module; anyone can rebuild it from a clone.
- The dbt models are plain SQL with two DuckDB-specific pieces (`unnest` of list literals to unpivot the monthly and
  diagnosis columns, and `pivot`), which a port to Spark SQL or Snowflake would need to rewrite.
- One step is a dbt Python model (the day-by-day PDC). dbt-duckdb runs it in-process; on Snowflake it would need
  Snowpark, on Databricks a PySpark model.
- If the real RIF files (tens of millions of beneficiaries) replaced the synthetic ones, this decision would flip: the
  same models would move to Spark, as ADR 001 already does for the prescriber data.
