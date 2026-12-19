# Privacy and HIPAA

RxSentinel uses only public data, so HIPAA's Privacy Rule does not apply to it directly: CMS's prescriber files, Open
Payments and the OIG exclusion list are published by the government, and the claims module uses CMS's synthetic
files, which contain no real people. The project still applies the controls a covered entity or business associate
would, because the same code is meant to run on real claims.

| HIPAA concept | How it shows up here |
|:--|:--|
| Minimum necessary (45 CFR 164.502(b)) | The public app gets a de-identified export only: no names, no NPIs, no addresses, no city. Gold tables stay in Unity Catalog. |
| De-identification, Safe Harbor (164.514(b)(2)) | Of the 18 identifier types, the export keeps none for individuals: prescribers appear under salted SHA-256 pseudonyms (`RX-...`), geography is reduced to state, and cells under 11 are suppressed (the CMS small-cell rule). |
| Access control (164.312(a)) | Unity Catalog column masks and a row filter on the gold layer; grants by group (audited when the free workspace cannot apply them). Power BI uses dynamic row-level security by state. |
| Audit controls (164.312(b)) | Every load is recorded in `rx_ops.load_audit`, quality results in `rx_ops.quality_results`, governance actions in `rx_ops.governance_audit`; CI logs are masked so no account e-mail or token appears. |
| Integrity (164.312(c)) | Downloads are verified by SHA-256; the Oracle migration is proven by checksum reconciliation; dbt tests and Great Expectations suites gate each layer. |
| Transmission security (164.312(e)) | Credentials live only in GitHub secrets; the Oracle connection uses a wallet over TLS. |

What a real deployment would add: a business associate agreement with each cloud provider, encryption keys under the
plan's control, a retention schedule, breach-notification runbooks, and an expert-determination review before any
export of claims-level data (Safe Harbor alone is rarely enough for dates of service).

This page is an engineering summary, not legal advice.
