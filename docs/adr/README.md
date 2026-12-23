# Architecture decision records

Short records of the decisions that shaped RxSentinel: the context, what was decided, and what it costs.
New decisions get the next number; a reversed decision is marked *Superseded* rather than deleted.

| # | Decision | Status |
|--:|:--|:--|
| [001](001-databricks-for-heavy-layers-duckdb-for-serving.md) | Databricks for the heavy layers, DuckDB for serving | Accepted |
| [002](002-land-as-text-parquet-with-contracts.md) | Land every source as text Parquet behind a data contract | Accepted |
| [003](003-repair-stray-bytes-quarantine-bad-lines.md) | Repair stray bytes, set aside malformed lines, cap both | Accepted |
| [004](004-robust-peer-z-scores.md) | Robust peer z-scores, not a supervised fraud model | Accepted |
| [005](005-time-respecting-validation.md) | Validate against later OIG exclusions, respecting time | Accepted |
| [006](006-public-app-is-pseudonymous.md) | The public app is an analyst view under salted pseudonyms | Accepted |
| [007](007-oracle-migration-with-checksum-reconciliation.md) | Oracle migration proven by checksum reconciliation | Accepted |
| [008](008-callaway-santanna-for-the-payments-study.md) | Callaway–Sant'Anna for the payments study | Accepted |
| [009](009-serverless-constraints.md) | Design for serverless limits (no cache, ANSI SQL) | Accepted |
| [010](010-log-scale-for-money.md) | Compare money on a log scale, with a fallback spread | Accepted |
| [011](011-duckdb-for-the-claims-warehouse.md) | DuckDB, not Databricks, for the claims warehouse | Accepted |
| [012](012-reconcile-with-the-cms-software.md) | Prove the risk scores by reconciling with CMS's own software | Accepted |
| [013](013-a-sorted-lookup-table-for-one-prescriber.md) | A sorted lookup table to find one prescriber | Accepted |
