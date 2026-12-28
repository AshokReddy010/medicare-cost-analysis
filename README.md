# RxSentinel: Medicare Part D prescriber risk intelligence

[![ci](https://github.com/AshokReddy010/medicare-cost-analysis/actions/workflows/ci.yml/badge.svg)](https://github.com/AshokReddy010/medicare-cost-analysis/actions/workflows/ci.yml)
[![pipeline](https://github.com/AshokReddy010/medicare-cost-analysis/actions/workflows/pipeline.yml/badge.svg)](https://github.com/AshokReddy010/medicare-cost-analysis/actions/workflows/pipeline.yml)

**▶ [Live review desk](https://rxsentinel-4q2x.onrender.com)** &nbsp; [Tableau dashboard](https://public.tableau.com/app/profile/ashok.reddy.bhimavarapu/viz/RxSentinelMedicarePartDPrescriberRisk/PrescriberRiskOverview) &nbsp; [Power BI report](bi/powerbi/README.md) &nbsp; [How it works](#how-it-works) &nbsp; [Design](docs/DESIGN.md) &nbsp; [Decisions](docs/adr/README.md) &nbsp; [Incidents](docs/INCIDENTS.md) &nbsp; [Runbook](docs/RUNBOOK.md)

Which of Medicare's ~1.1 million Part D prescribers stand far outside their own peers, on what, and does industry
money change what doctors prescribe? RxSentinel lands five years of public CMS prescribing, Open Payments and OIG
exclusion data into a governed Databricks lakehouse, scores every prescriber against their specialty and state, checks
the score against who was later excluded from Medicare, runs a difference-in-differences study of pharma payments, and
serves the result as a pseudonymous review desk.

<!-- RX-FINDINGS:START -->
## What the data shows (2020–2024)

- **8,382 of 1,108,526 prescribers stand far outside their peers in 2024.** Together they account for $5.1 billion of Part D drug cost, 1.8% of the spending scored, from 0.8% of prescribers.
- **The most common reasons:** long-acting opioid share far above peers (7,435 prescribers); opioid share of claims far above peers (7,372 prescribers).
- **Most concentrated in Infectious Disease**, where 1.8% of prescribers are flagged (specialties with at least 1,000 scored prescribers).
- **Validated against what happened next.** Of the 953,244 prescribers scored on 2020 data, 946 (0.10%) were later excluded from Medicare by the HHS Inspector General. Among the 1,000 highest scores, 15 were: 15.1× the base rate. Most exclusions have nothing to do with prescribing, so this is triage, not detection.
- **Industry payments and prescribing: the honest answer is "not causally".** For 7 of the 8 most-promoted brands, doctors a maker went on to pay were already increasing their prescribing of the brand in the years *before* the first payment, relative to matched unpaid doctors. That violates the parallel-trends assumption, so the study reports the rise after payment as association only, and it suggests companies pay doctors whose prescribing is already growing.

_Generated from the serving database by `rxsentinel.findings`._
<!-- RX-FINDINGS:END -->

![A 25-second walkthrough on the real 2024 data: the review desk, filtered to Texas, one prescriber's evidence against 5,253 peers in the same specialty and state, and the industry payments study](docs/images/rx-walkthrough.gif)

> The live desk runs on a free tier: after 15 minutes without visitors the first page takes about a minute to wake.

## Dashboards

| | |
| --- | --- |
| **Power BI** ([report and model](bi/powerbi/README.md)): six pages on a star-schema model with 36 described DAX measures, drill-through from the review queue to a prescriber's peer comparison, dynamic row-level security, and a back-test page. Saved as PBIP, so every measure and every visual is reviewed as code. | **Tableau** ([live on Tableau Public](https://public.tableau.com/app/profile/ashok.reddy.bhimavarapu/viz/RxSentinelMedicarePartDPrescriberRisk/PrescriberRiskOverview), [notes](bi/tableau/README.md)): click a state to filter the specialty ranking and to draw its flag rate against the national rate by year. A metric parameter swaps the measure in every view, and FIXED level-of-detail expressions keep the national yardstick still while a state is selected. |

![Power BI overview: 8,382 prescribers flagged in 2024, $5.07bn of drug cost, 19.6× back-test lift](docs/images/powerbi-overview.jpg)

*The report shows the selected year. Its 19.6× lift for 2024 rests on 4 of the top 1,000 and only the exclusions issued since; the 2020 figure above (15.1×, 15 hits) has the longest follow-up and is the headline.*

![Tableau: Mississippi selected; its flag rate climbs above the national rate after 2020](docs/images/tableau-dashboard.jpg)

## Judge this repository in five minutes

| If you want to see | Look at |
|:--|:--|
| The data contracts and how files are discovered, checked and landed | [`src/rxsentinel/contracts/sources.yml`](src/rxsentinel/contracts/sources.yml), [`ingest/land.py`](src/rxsentinel/ingest/land.py) |
| Bronze exactly-once, silver rules and quarantine, SCD Type 2 | [`spark/bronze.py`](src/rxsentinel/spark/bronze.py), [`spark/silver.py`](src/rxsentinel/spark/silver.py) |
| The scoring and its honest validation | [`spark/gold.py`](src/rxsentinel/spark/gold.py), the [Method page](https://rxsentinel-4q2x.onrender.com/method) |
| The legacy Oracle migration and its checksum reconciliation | [`legacy/`](src/rxsentinel/legacy/), [ADR 007](docs/adr/007-oracle-migration-with-checksum-reconciliation.md) |
| Unity Catalog masks, row filter and grants as code | [`spark/governance.py`](src/rxsentinel/spark/governance.py) |
| The causal study | [`spark/causal.py`](src/rxsentinel/spark/causal.py), [`tests/test_causal.py`](tests/test_causal.py), the [study page](https://rxsentinel-4q2x.onrender.com/study) |
| Risk adjustment reconciled with CMS's software; Star adherence; FHIR | [`claims/`](claims/), [`claims/reconcile.py`](src/rxsentinel/claims/reconcile.py), [`pdc.py`](src/rxsentinel/claims/pdc.py) |
| The Power BI model: star schema, measures, drill-through, RLS | [`bi/powerbi/`](bi/powerbi/README.md) |
| What broke and what changed | [`docs/INCIDENTS.md`](docs/INCIDENTS.md) |

## How it works

```
 CMS data.json / Open Payments metastore / OIG          Oracle Autonomous DB (legacy provider system)
        │  discover → contract check → text Parquet + manifest        │ read-only watermark extract + reconciliation figures
        │  (GitHub Actions; malformed lines set aside, stray bytes repaired)
        ▼                                                             ▼
 ┌──────────────────────── Databricks (serverless, Unity Catalog, Delta Lake) ────────────────────────┐
 │ rx_landing  volume: Parquet, manifests, rejects                                                    │
 │ rx_bronze   append-only, exactly once per file checksum                                             │
 │ rx_silver   typed (try_cast), row rules → rx_ops.quarantine, PII minimised, SCD2 provider history   │
 │ rx_gold     facts, peer benchmarks, risk scores, validation, causal estimates; Great Expectations   │
 │ governance  column masks, analyst row filter, role grants, re-applied every run                     │
 └──────────────────────────────────────────────┬─────────────────────────────────────────────────────┘
                                                │ de-identified export (salted pseudonyms, cells < 11 suppressed)
                                                ▼
                        dbt (DuckDB) serving marts + tests ──> FastAPI ──> React review desk
                                                         └──> Power BI semantic model (TMDL, DAX, dynamic RLS)
 Orchestration: GitHub Actions chain (ingest → pipeline → serve) and the same chain as an Airflow DAG.
```

| Layer | What happens | Where |
|:--|:--|:--|
| Land | 21 source-years (Part D by provider, by provider and drug, by geography and drug; Open Payments; LEIE) discovered from the publishers' catalogs, header-checked, converted to text Parquet with lineage columns | `src/rxsentinel/ingest/` |
| Legacy | Provider reference data in Oracle (`RX_LEGACY`), extracted incrementally by a read-only login; 1.7 million providers across five yearly loads | `src/rxsentinel/legacy/` |
| Bronze | Exactly once per file checksum; row count must match the manifest | `spark/bronze.py` |
| Silver | `try_cast` typing, NPI check digits, row rules with failure-rate limits, quarantine with reasons, dates of birth reduced to a year, SCD2 history; rebuilt only when bronze changes | `spark/silver.py` |
| Gold | Prescriber-year features, peer benchmarks, robust z-scores (money on a log scale), isolation forest, risk score, reasons, time-respecting validation, public export | `spark/gold.py` |
| Study | Callaway–Sant'Anna event studies for the most-promoted brands, matched controls, clustered bootstrap | `spark/causal.py` |
| Serve | dbt marts in DuckDB with tests, FastAPI, React | `serving/`, `src/rxsentinel/api/`, `app/web/` |

## Tests

| Suite | What it proves |
|:--|:--|
| Ingest (local HTTP server) | resume after a dropped connection, sampling without Range support, contract failures, malformed-line caps, stray-byte repair, Latin-1 detection, idempotent re-runs |
| Spark (local Spark + Delta, ANSI on) | bronze exactly-once, silver typing and quarantine, NPI check digit, Great Expectations runner, SCD2 and Oracle reconciliation (including a tampered manifest), gold scores on data with a planted outlier, de-identified export, the causal pipeline |
| Causal estimator | recovers an injected effect, flat pre-trends, intervals cover zero when there is no effect |
| Legacy | the Spark checksum equals Oracle's semantics; seed ordering; extract against a fake cursor |
| API | filters, sorting, paging, input validation, SQL-in-a-value, no identifiers in payloads |
| Load ([`load_test.py`](scripts/load_test.py)) | a weighted mix of the reviewer's requests from 20 concurrent clients: no errors, p95 344 ms and 107 requests/s on one worker on the real data ([ADR 013](docs/adr/013-a-sorted-lookup-table-for-one-prescriber.md)); CI runs it on every change |
| Web (Playwright, desktop and phone) | finding, filters in the URL, year switch, dossier, search, errors, study page, axe accessibility |
| Airflow | DAG imports, shape, retries and timeouts |
| Claims (dbt on hand-built RIF files) | every CMS-HCC rule matches CMS's software; adherence exclusions and PDC values; FHIR references resolve; checksum and header contracts stop the build |

## Payer side: claims, risk adjustment, Star adherence, FHIR

The prescriber data shows what doctors do; a health plan works from its members' claims. The [`claims/`](claims/)
module builds that side on CMS's synthetic Medicare files, which use the exact Research Identifiable File layout plans
and researchers receive (8,671 synthetic beneficiaries; no real people, so no conclusions about Medicare are drawn).

| What | How it is proven |
|:--|:--|
| **CMS-HCC V28 risk scores** (the 2026 Medicare Advantage payment model) written in SQL: ICD-10 mapping with code and sex edits, hierarchies, the HCC 223 rule, payment-HCC counts, interactions, new enrollees | Reconciled with **CMS's own Python software**, run unmodified: 400 beneficiaries × 9 segments = 3,600 scores, **0 mismatches** in CI, plus hand-built cases for every rule ([ADR 012](docs/adr/012-reconcile-with-the-cms-software.md)) |
| **Part D Star Ratings adherence** (diabetes, RAS antagonists, statins): continuous enrollment, two fills, 91-day treatment period, hospice/ESRD/insulin/sacubitril exclusions, PDC with overlap shifting and hospital/SNF stay adjustment | The four worked examples in CMS's Technical Notes (Attachment L) are unit tests; drugs classified NDC → RxNorm → ATC via NLM RxNav |
| **PMPM and member-year marts** for BI: spend by claim type, risk-adjusted spend, adherence per member | A dbt test proves PMPM adds back to the claims to the cent |
| **FHIR R4 export** (Patient, Coverage, ExplanationOfBenefit) in Bulk Data NDJSON, Blue Button-style mapping | Checked with the official **HL7 FHIR validator** and terminology server in CI: no export defects; it also caught incomplete ICD-10-CM codes in CMS's synthetic source (T74.32X), now counted by a dbt warning |
| Checksum-pinned downloads, header contracts, DuckDB engine choice | [`sources.yml`](src/rxsentinel/claims/sources.yml), [ADR 011](docs/adr/011-duckdb-for-the-claims-warehouse.md), [design §10](docs/DESIGN.md) |

Measurement year 2022 (claims run to early 2023): statin users 89.8% adherent (1,052 in the measure), RAS antagonists
43.3% (584), diabetes 32.2% (59); fee-for-service spending $1,665 per member per month. These describe the synthetic
population only. Privacy controls are mapped to HIPAA in [`docs/PRIVACY.md`](docs/PRIVACY.md).

## Run it

```bash
pip install -e ".[dev,api,pipeline,warehouse]"
pytest                                             # Spark tests need Java 17
python scripts/make_dev_public.py --out data/public_dev
cd serving && RX_PUBLIC_DIR=../data/public_dev RX_SERVING_DB=../data/serving_dev.duckdb dbt build --profiles-dir . && cd ..
RX_SERVING_DB=data/serving_dev.duckdb uvicorn rxsentinel.api.app:app --port 8010 &
cd app/web && npm ci && npm run dev                 # http://localhost:5174 (synthetic data)

# claims module (downloads ~70 MB from CMS, checksum-verified)
python -m rxsentinel.claims fetch --raw data/claims/raw
python -m rxsentinel.claims land --raw data/claims/raw --out data/claims/landing
cd claims && dbt build --profiles-dir . && cd ..
python -m rxsentinel.claims.reconcile --db data/claims/claims.duckdb --package claims/reference/CMS_HCC_v28_2026_T_package_v3.zip
```

The real pipeline needs a Databricks workspace and an Oracle database; see the [runbook](docs/RUNBOOK.md).

## Reading the results carefully

- **An outlier is a reason to look, not a finding.** Pain clinics, oncology, hospice and specialist referral practices
  can be legitimately unusual.
- **Validation is modest by design.** OIG exclusions are rare and mostly unrelated to prescribing, and reinstated people
  are removed from the list.
- **The causal study does not support a causal claim.** For 7 of the 8 brands, doctors a maker went on to pay were
  already prescribing more of its brand before the first payment, so the rise afterwards is reported as association.
- **Pseudonymous.** The public site never shows names, NPIs or cities.

---

# Part 1: Same diagnosis, different bill

The first part of this repository, still maintained: what US hospitals bill Medicare for the same inpatient stay versus
what they are paid, 2013 onward, modelled with dbt and DuckDB.

**▶ [Interactive dashboard](https://ashokreddy010.github.io/medicare-cost-analysis/hospitals/)** &nbsp; [dbt docs and lineage](https://ashokreddy010.github.io/medicare-cost-analysis/dbt-docs.html)

What do US hospitals bill Medicare for the same inpatient stay, and what are they actually paid? This project models every public release of CMS's *Medicare Inpatient Hospitals – by Provider and Service* (one row per hospital per diagnosis-related group per year, 2013 onward) into a tested dbt warehouse in DuckDB, and publishes an explorer of the results.

<!-- FINDINGS:START -->
### What the data shows (2013–2024)

- **Hospitals bill about 5.0× what they are paid.** In 2024, 2,906 hospitals billed Medicare $5.03 in covered charges for every $1 of payment, up from $3.85 in 2013. At the median hospital the ratio is 4.2×; the highest among hospitals with at least 100 discharges is Capital Health Medical Center - Hopewell (Pennington, NJ) at 22.7×.
- **Billing varies far more than payment.** For Septicemia or Severe Sepsis without MV >96 Hours with MCC (DRG 871, the most common stay), the 90th-percentile hospital bills 4.4× what the 10th-percentile one does ($32,161 vs $140,999), but is paid only 1.8× as much ($13,356 vs $23,576). The same pattern holds across the ten most common DRGs.
- **Where payment is highest, case mix aside:** MD (1.40), NY (1.30), AK (1.28), CA (1.28) against VT (0.79), MS (0.76), AR (0.76) at the low end, mostly Medicare's own wage-index adjustment. Billed-to-paid is highest in NV (9.1×), CO (7.4×), FL (7.1×).
- **Maryland sets its own rates.** Under its all-payer rate setting, hospitals' charges sit close to payments: 1.11× in 2024.
- **Fewer, costlier stays.** Medicare fee-for-service discharges fell from 6.96 million in 2019 to 4.95 million in 2024, while payment per stay rose from $14,623 to $18,360. The volume never recovered after 2020, consistent with the shift of beneficiaries to Medicare Advantage, which this data does not cover.

_Generated from the published data by `medicare.readme`; refreshed with every data update._
<!-- FINDINGS:END -->

### Questions it answers

- For a given diagnosis group, how far apart are hospitals on what they **bill** and on what they are **paid**?
- Which states and which hospitals are expensive once you compare like for like (same diagnoses, same volumes)?
- How do metropolitan, micropolitan and rural hospitals compare?
- How did volumes and payment per stay move across a decade, including the 2020 collapse in admissions?

### Pipeline

```
data.gov catalog ──> medicare.fetch ──> data/raw/inpatient_<year>.parquet ──> dbt (DuckDB) ──> medicare.export ──> site/data/*.json ──> dashboard
                     discover files,      one normalised file per year        staging → intermediate → marts      compact JSON + findings
                     map renamed columns
```

**Ingestion.** File URLs come from the data.gov CKAN API, so a new data year is picked up automatically (a pinned list is the fallback). CMS renamed columns between releases (`Rndrng_CCN` vs `Rndrng_Prvdr_CCN`, letter case), so columns are matched by alias, and a release with a column the loader cannot place fails the job instead of loading wrong.

**Models** (`warehouse/`):

| Layer | Model | Grain / purpose |
|---|---|---|
| staging | `stg_inpatient` | hospital × DRG × year, typed, with implied totals (average × discharges) |
| intermediate | `int_drg_year_benchmarks` | the national yardstick per DRG-year: average paid, Medicare paid, billed |
| | `int_provider_drg_indexed` | each row relative to its yardstick |
| marts | `dim_provider`, `dim_drg` | latest names, locations, RUCA area type; DRG descriptions and years present |
| | `fct_provider_drg_year` | the analysis grain with payment and charge indices |
| | `mart_drg_year` | hospital-level spread per DRG-year: p10/p50/p90 of paid and billed |
| | `mart_provider_year`, `mart_state_year`, `mart_area_type_year`, `mart_national_year` | case-mix-adjusted comparisons |

**Case-mix adjustment.** A hospital that does many joint replacements is not expensive just because joint replacements are. For each DRG and year the national average per discharge is the yardstick; a hospital's (or state's) index is its actual dollars divided by the yardstick dollars for its own DRGs and volumes. By construction the national index is exactly 1.00, which is itself a test.

**Tests.** Unique keys at every grain, not-null and accepted values, relationships from the fact to both dimensions, value ranges, Medicare payment never above total payment (warn), p10 ≤ p90, a reconciliation test that every discharge and payment dollar in staging reaches every mart, and the national-index identity. Python tests cover the column-alias normaliser, schema-drift failures, catalog discovery and fallback, incremental downloads, and a full dbt build plus export on a synthetic fixture release (CI runs this on every push; the real data is built by the monthly `refresh` workflow).

### Reading the numbers carefully

- **Billed is not owed.** Covered charges are list prices. Medicare pays a fixed amount per DRG, adjusted for local wages, teaching status, share of low-income patients, and outlier cases. The billed-to-paid ratio measures chargemaster markup; it is what uninsured patients may be quoted, not what Medicare or patients pay.
- **Payment differences are mostly policy.** Variation in what hospitals are *paid* for the same DRG largely reflects Medicare's own adjustments (wage index, teaching, disproportionate share), not hospitals choosing prices.
- **Coverage.** Medicare fee-for-service only (no Medicare Advantage, no private insurance); cells under 11 discharges are suppressed by CMS; DRG definitions are revised over the years, so long trends for one DRG should be read with that in mind.

### Run it

```bash
pip install -e ".[dev,warehouse]"
python -m medicare.fetch --years 2023 2024        # or no flag for every year (~12 files)
cd warehouse && dbt build --profiles-dir . && cd ..
python -m medicare.export
python -m http.server -d site                     # open http://localhost:8000/?base=data/
```

Without network access, `python -m medicare.fixtures` writes a small synthetic release in the same layout.

## License

Code: MIT. Data: CMS and HHS OIG, public domain.
