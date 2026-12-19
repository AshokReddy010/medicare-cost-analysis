# 001. Databricks for the heavy layers, DuckDB for serving

**Context.** Part D "by Provider and Drug" is ~25 million rows a year (4 GB of CSV); Open Payments is ~14 million
payments a year (9 GB). Five years of each is well past what a laptop or a free web host should process. But the app
needs only a few small, pre-computed tables, and it must stay up when nobody is paying for compute.

**Decision.** Spark on Databricks (serverless, Free Edition) does ingestion-to-gold. Gold writes a small, de-identified
Parquet export; dbt models it into a DuckDB file that ships inside the web app's container.

**Consequences.**
- The demo costs nothing to keep running and never waits for a cluster or hits a daily compute quota.
- Two engines to keep consistent: the serving dbt tests re-check ranges, keys and relationships on the export, and
  the API never recomputes anything gold already decided.
- Free Edition limits (one small warehouse, daily quota, no outbound internet) shaped other decisions: landing happens
  in GitHub Actions (see 002), and the job avoids caching (009).
