# RxSentinel runbook

How the system runs, how to tell it is healthy, and what to do when it is not.

## Schedules

| What | Where | When | Normal duration |
|:--|:--|:--|:--|
| Land sources (`ingest`) | GitHub Actions, one job per source-year | 4th of each month, 09:17 UTC | 2–12 min per file; unchanged files skip in seconds |
| Legacy Oracle extract (`oracle-legacy`) | GitHub Actions | Mondays 07:41 UTC | 1–3 min (also keeps the free database awake) |
| Medallion job (`pipeline`) | Databricks serverless job `rxsentinel-pipeline` | after a successful ingest or extract | 20–45 min |
| Serving build (`serve`) | GitHub Actions | after a successful pipeline | 3–6 min |
| Same chain, orchestrated | Airflow DAG `rxsentinel_monthly` | monthly | — |

## Service levels

- **Freshness:** a new CMS release is live in the app within 24 hours of the monthly ingest.
- **Completeness:** 100% of landed rows reach bronze (checked: manifest rows = file rows); malformed lines ≤ 100 per
  file and ≤ 1 per million (else the file is refused).
- **Correctness:** Great Expectations suites on gold pass; the Oracle migration reconciles exactly after every extract.
- **Availability:** the app is a single free instance; it sleeps when idle and takes ~30 s to wake.

## Where to look

| Question | Look at |
|:--|:--|
| Did a file land, and from which URL and checksum? | `/Volumes/workspace/rx_landing/files/_manifests/<source>/<year>.json` |
| Which lines were set aside? | `/Volumes/workspace/rx_landing/files/_rejects/<source>/<year>.parquet` |
| Which files are in bronze? | `workspace.rx_ops.load_audit` |
| Which rows failed a rule, and why? | `workspace.rx_ops.quarantine` (`failed_rules`, original values as JSON) |
| Did the quality suites pass? | `workspace.rx_ops.quality_results` |
| Did the Oracle migration reconcile? | `workspace.rx_ops.legacy_extract_audit` |

## Failures and what to do

**Ingest: `ContractError: required column(s) missing`.** The publisher changed the file layout. Compare the header in
the job log with `src/rxsentinel/contracts/sources.yml`; if the column was renamed, add the new name and map it in
silver. Do not loosen the contract to make the error go away.

**Ingest: `RejectLimitError`.** More malformed lines than allowed. Download the rejects file, look at `error_type`
and `csv_line`. A publisher problem is reported to CMS and the year is skipped (the previous load stays in silver);
a parser problem is fixed in `land.py` with a test that reproduces it.

**Pipeline: `QualityError: rule ... failed on N rows`.** A row rule exceeded its allowed failure rate: the source
changed meaning. Query `rx_ops.quarantine` for the run and rule before changing the threshold.

**Pipeline: `Oracle migration does not reconcile`.** Stop: silver does not match the legacy system. Compare
`rx_ops.legacy_extract_audit` with the extract manifest; re-run the extract for the affected watermark window. Never
edit silver by hand to make the numbers match.

**Pipeline: Databricks quota exceeded.** Free Edition shuts compute for the rest of the day. The job is queued, not
lost; re-run tomorrow. The app keeps serving the last good build.

**Serve: dbt test failure.** The export broke an invariant (for example a peer group under 11). The release asset is
not replaced, so the app keeps the previous data. Fix the export, not the test.

**Oracle database stopped.** Free databases stop after 7 idle days; the weekly extract prevents this. If it was
stopped, start it from the Oracle Cloud console and re-run `oracle-legacy`.

## Secrets

Set as GitHub Actions secrets only, never in code or logs: `DATABRICKS_HOST`, `DATABRICKS_TOKEN` (90-day token,
rotate before expiry), `ORACLE_WALLET_B64`, `ORACLE_WALLET_PASSWORD`, `ORACLE_ADMIN_PASSWORD` (setup and simulation
only), `ORACLE_APP_PASSWORD` (read-only extract login), `RENDER_DEPLOY_HOOK_RX`. The deploy workflow masks the
workspace login in logs.
