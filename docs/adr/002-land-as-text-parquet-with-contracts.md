# 002. Land every source as text Parquet behind a data contract

**Context.** CMS renames and re-cases columns between releases and re-issues files. Typing data at load time hides
the original value when a cast fails. Databricks Free Edition cannot download from the internet.

**Decision.** A GitHub Actions job discovers each file from the publisher's own catalog (data.cms.gov `data.json`, the
Open Payments metastore), checks the header against `contracts/sources.yml` (required columns, case-insensitive),
converts it with DuckDB to zstd Parquet **with every column as text** plus four lineage columns, writes a manifest
(URL, SHA-256, rows, rejected lines) and uploads both to a Unity Catalog volume. A re-run skips files whose URL is
unchanged; bronze loads each checksum exactly once.

**Consequences.**
- A 9 GB CSV lands as ~1 GB of Parquet; Spark never parses CSV.
- Typing happens once, in silver, with `try_cast`, so every bad value is traceable to the original text.
- A new column from the publisher is kept and logged, not a failure; a missing required column stops the run.
