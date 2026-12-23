# Changelog

## 2.1.0 (23 December 2026)

- Faster prescriber pages: a sorted lookup mart finds one prescriber without scanning 5.1 million rows. On the real
  data with 20 concurrent clients, p95 fell from 1,567 ms to 344 ms and throughput rose from 37 to 107 requests/s
  ([ADR 013](docs/adr/013-a-sorted-lookup-table-for-one-prescriber.md)).
- A load test (`scripts/load_test.py`) that CI runs against the API on every change, failing on any error or a p95
  over budget.
- The serving database is published by uploading under a staged name and swapping, so the image build never finds
  the download missing.
- Python 3.11 minimum; FastAPI 0.168, React Router 7.18.8; dependency audits, CodeQL and Dependabot.

## 2.0.0 (19 December 2026)

RxSentinel: Medicare Part D prescriber risk on Databricks.

- Bronze, silver and gold layers in Delta on Databricks, from resumable, contract-checked downloads of the public
  CMS, Open Payments and OIG files.
- Robust peer z-scores per specialty and state, money compared on a log scale, validated against later OIG
  exclusions on a time-respecting back-test.
- The legacy Oracle provider reference migrated with checksum reconciliation.
- A Callaway–Sant'Anna study of whether industry payments change prescribing.
- A pseudonymous serving export modelled with dbt in DuckDB, a FastAPI service and a React review desk, live on
  Render; Power BI and Tableau reports on the same marts.
- A payer-side claims warehouse: CMS-HCC V28 risk scores reconciled with CMS's software, Star adherence, FHIR R4.

## 1.0.0

Medicare inpatient hospital cost analysis: every public release modelled into a tested dbt warehouse, with a
case-mix adjusted cost index and a static dashboard.
