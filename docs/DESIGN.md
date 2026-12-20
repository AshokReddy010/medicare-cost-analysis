# Design: Medicare Cost & Prescriber Risk Intelligence (v2)

Status: in progress · Owner: Ashok Reddy Bhimavarapu

## 1. Why

v1 answers one question well: what hospitals bill Medicare against what they are paid. Payers, program-integrity
teams and pharmacy-benefit analysts ask a second set of questions that need much larger data:

1. **Where does Part D drug money go?** Which drugs, prescriber specialties and states drive cost, and how fast is
   each growing?
2. **Which prescribers are outliers against their own peers?** Same specialty, same state, same drug: who prescribes
   far more brand-name drug, far more cost per patient, or far more controlled substances?
3. **Do industry payments track prescribing?** Prescribers who received payments from a manufacturer (Open Payments):
   do they prescribe more of that manufacturer's drugs than unpaid peers?
4. **Would a risk score have found excluded providers?** The federal exclusion list (OIG LEIE) names providers barred
   from Medicare. It is the only public ground truth for program-integrity work, and the honest test of any score.

The output is an internal-style tool for a program-integrity or pharmacy-cost team, not a fraud accusation engine:
every score is a reason to look, with the evidence shown, never a finding.

## 2. Sources (all public, all real)

| Source | Grain | Size (approx.) | Refresh |
|:--|:--|--:|:--|
| CMS Medicare Inpatient Hospitals by Provider and Service (v1) | hospital × DRG × year | 2.2 M rows, 2013+ | yearly |
| CMS Medicare Part D Prescribers by Provider and Drug | prescriber × drug × year | ~25 M rows a year | yearly |
| CMS Medicare Part D Prescribers by Provider | prescriber × year | ~1.1 M rows a year | yearly |
| CMS Open Payments, general payments | payment | ~14 M rows a program year | twice a year |
| OIG List of Excluded Individuals/Entities (LEIE) | exclusion | ~80 k rows | monthly |

Small cells are suppressed by CMS (fewer than 11 claims or beneficiaries). The LEIE includes dates of birth and
addresses: they are treated as sensitive even though public (see §6).

## 3. Architecture

```
   CMS / OIG public files        Oracle (legacy provider reference, §8)
                  │   ingest (Python, idempotent, checksummed, schema-checked; Oracle incremental extract)
                  ▼
   ┌──────────────────────────── Databricks (Free Edition) ────────────────────────────┐
   │ bronze  raw files as Delta, append-only, with load metadata                         │
   │ silver  typed, deduplicated, conformed NPIs, SCD2 prescriber history, PII masked     │
   │ gold    prescriber-drug-year facts, peer benchmarks, risk features, risk scores      │
   │ Unity Catalog: catalog per environment, column masks and row filters, grants by role │
   │ expectations on every layer; quarantine table for rejected rows                      │
   └──────────────────────────────────────┬─────────────────────────────────────────────┘
                                          │ gold export (Parquet)
                                          ▼
           dbt (DuckDB) marts + tests ──> serving DuckDB ──> FastAPI ──> React app
                                                       └──> Tableau Public / Power BI
   Orchestration: Airflow DAG (local Docker, CI-tested); scheduled runs in GitHub Actions
```

**Why Databricks for the heavy layers and DuckDB for serving.** The prescriber-drug files are tens of millions of rows
a year, which is where Spark earns its place. The app reads a few small gold tables; serving them from a read-only
DuckDB file keeps the live demo free, fast and independent of a workspace that sleeps. Both read the same gold
Parquet, and a reconciliation test checks they agree.

## 4. Data model (gold)

| Table | Grain | Notes |
|:--|:--|:--|
| `dim_prescriber` | prescriber NPI, SCD2 | name, specialty, state, city; versions when specialty or location changes |
| `dim_drug` | generic × brand | brand flag, opioid / antibiotic / antipsychotic class flags |
| `fct_prescriber_drug_year` | NPI × drug × year | claims, fills, day supply, cost, beneficiaries |
| `fct_prescriber_year` | NPI × year | totals, brand share, opioid share, cost per beneficiary |
| `fct_payments` | payment | manufacturer, amount, nature, linked drugs, recipient NPI |
| `agg_peer_benchmarks` | specialty × state × year | p50/p90/p99 of each risk feature |
| `risk_prescriber_year` | NPI × year | features as peer z-scores, risk score, top reasons, excluded-later flag |

## 5. Risk score

Features are computed against peers (same specialty, same state, same year), so a cardiologist is compared with
cardiologists: cost per beneficiary, brand share where a generic exists, opioid share and long-acting opioid share,
day supply per claim, payments received. The score is a transparent weighted sum of robust z-scores plus an
isolation-forest check, with the top three contributing features stored as reasons.

**Validation.** The LEIE gives exclusion dates, so the test is time-respecting: features from year *t*, label =
excluded in year *t+1* or later, never the other way round. Reported metrics are precision in the top 100 / 1,000 and
lift over random, with the base rate stated. Exclusions are rare and many are unrelated to prescribing (e.g. licence
loss), so modest lift is the expected honest result.

## 6. Governance

- **PII.** LEIE dates of birth and street addresses are masked in silver (year of birth kept, address reduced to
  city/state); Unity Catalog column masks hide even those from non-privileged roles.
- **Roles.** `analyst` (gold only), `integrity_investigator` (adds prescriber names and exclusion detail),
  `engineer` (all layers). Grants are code, applied by the pipeline.
- **Language.** The app says "outlier against peers" and "worth review", never "fraud".

## 7. Quality gates

Schema contracts at ingest; **Great Expectations** suites at bronze, silver and gold (rows that fail go to a
quarantine table, the suite results are published as Data Docs); dbt tests (keys, relationships,
ranges, reconciliations); unit tests for parsing and scoring; Airflow DAG integrity tests; API contract and
integration tests; Playwright end-to-end and accessibility tests on the app. Nothing deploys unless CI passes.

## 8. Legacy migration: Oracle to the lakehouse

Many health payers still keep provider reference data in Oracle. To show that migration path, the provider
reference tables (NPI, taxonomy, practice location) are loaded into an Oracle Autonomous Database (Always Free),
modelled the way a legacy system would hold them (normalised tables, PL/SQL views). The pipeline extracts them
incrementally into bronze, and a reconciliation job proves the move is lossless: row counts, key sets and
column-level checksums must match between Oracle and silver, and any difference fails the run. Oracle stops a free
database after seven idle days, so a weekly Airflow task touches it.

## 9. Causal study: do industry payments change prescribing?

Correlation between payments and prescribing is well known; the question here is causal. Design:

- **Treatment.** A prescriber's first payment from a manufacturer in year *t* (no payment from that manufacturer
  in the two prior years).
- **Outcome.** That prescriber's share of claims for the manufacturer's drugs, within the drug's class.
- **Controls.** Never-paid prescribers matched on specialty, state, volume and pre-period prescribing.
- **Method.** Difference-in-differences with an event-study plot (years −3 to +2), estimated with the
  Callaway–Sant'Anna estimator because treatment starts in different years.
- **Checks.** Parallel pre-trends, placebo treatment dates, placebo outcomes (drugs from other makers),
  sensitivity to the matching rule.
- **Write-up.** A short paper-style report stating the effect size, its confidence interval and the threats to
  validity that remain (selection on unobservables: companies may pay doctors who were about to prescribe more anyway).

## 10. Payer side: claims, risk adjustment, Star adherence, FHIR

RxSentinel's prescriber data shows what doctors prescribe; a health plan sees the other side, its members' claims.
CMS publishes synthetic Medicare files in the exact Research Identifiable File (RIF) layout plans and researchers
receive: enrollment for 8,671 synthetic beneficiaries (2015-2025) and every fee-for-service claim type plus Part D
events. No real person is in them, and CMS warns they support learning and testing, not conclusions about
beneficiaries, so this module is about doing the payer work correctly, not about findings.

- **Ingest.** Downloads are pinned by SHA-256 (`src/rxsentinel/claims/sources.yml`): CMS says the files "may change
  without notice", so a changed file stops the build instead of shifting results. Landing checks each header against
  required columns and keeps every value as text (ADR 002).
- **Warehouse.** dbt on DuckDB (ADR 011): member months unpivoted from the twelve monthly enrollment columns, claim
  headers taken once from line-level rows (a test proves the repeated header fields agree), diagnoses unpivoted from
  up to 25 positions.
- **Risk adjustment.** The 2026 CMS-HCC V28 model in SQL: ICD-10 mapping with Medicare Code Editor and sex edits,
  the HCC 223 rule, hierarchies, payment-HCC counts, interactions, new-enrollee scores. Reconciled with CMS's own
  Python software, beneficiary by beneficiary, on all nine segments (ADR 012).
- **Star Ratings adherence.** The three Part D medication adherence measures (diabetes, RAS antagonists, statins) as
  specified in the 2026 Technical Notes: continuous enrollment, two fills, a 91-day treatment period, hospice/ESRD,
  insulin and sacubitril/valsartan exclusions, and the proportion of days covered with same-ingredient overlap
  shifting and inpatient/SNF stay adjustment. The day-by-day PDC is a tested Python function used by a dbt Python
  model; the four worked examples in Attachment L are unit tests. Drugs are classified NDC to RxNorm (NLM RxNav,
  which also resolves obsolete NDCs) to ATC; PQA's own medication lists are licensed, so ATC classes stand in for
  them, and that is the main difference from an official rate.
- **Interoperability.** Members, coverage and claims exported as FHIR R4 (Patient, Coverage, ExplanationOfBenefit)
  in Bulk Data NDJSON, following the Blue Button 2.0 field mapping, and checked in CI with the official HL7 validator
  (structure and cardinality; terminology lookup off).
- **Marts.** PMPM by claim type (reconciles to claims to the cent), and a member-year table with spend, risk score,
  risk-adjusted spend and adherence for BI.

Known limits: claims run to early 2023, so the measurement year is 2022; no deaths or institutional (long-term care)
status exist in the synthetic files; risk-adjustable diagnoses are taken from inpatient, outpatient and physician
claims without CMS's CPT/HCPCS acceptability filter; about 20% of synthetic Part D fills carry NDCs that RxNav cannot
resolve and stay unclassified. The HL7 validator also surfaced a source defect: about 245,000 diagnosis rows (2.9%)
end in the ICD-10-CM placeholder "X" (T74.32X instead of T74.32XA), which is never a complete code. They map to no
payment HCC, so scores are unaffected; a dbt warning counts them and the validator reports them separately from
export defects.

