# 009. Design for serverless limits (no cache, ANSI SQL)

**Context.** The first deployments to Databricks serverless failed in three ways that local Spark did not show:
`cache()`/`persist()` are not supported (also used internally by Great Expectations' Spark datasource); ANSI SQL mode
turns a malformed cast ('9533.0' to BIGINT) into an error; and a Python task that calls `sys.exit(0)` is reported as
failed.

**Decision.** Materialise intermediate results as staging Delta tables instead of caching; create the Great
Expectations Spark datasource with `persist=False`; use `try_cast` / `try_to_timestamp` everywhere text becomes a
type; run local Spark with `spark.sql.ansi.enabled=true` so tests behave like production; never exit explicitly from
job entry points.

**Consequences.** Local tests now catch this class of problem before deployment. Staging tables cost storage, which
is cheap, and make intermediate results inspectable.
