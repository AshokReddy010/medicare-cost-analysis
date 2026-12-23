# Security

RxSentinel is a portfolio project on public CMS, Open Payments and OIG data. The review desk serves a
de-identified export: prescribers appear under salted pseudonyms and small cells are suppressed. How privacy is
handled, mapped to HIPAA, is in [docs/PRIVACY.md](docs/PRIVACY.md).

## Reporting a problem

Please report a vulnerability privately through GitHub's
[security advisory form](https://github.com/AshokReddy010/medicare-cost-analysis/security/advisories/new) rather
than in a public issue. I aim to reply within a week.

## What is in place

- **Data:** Unity Catalog column masks, a row filter and grants defined as code; the public export carries no
  provider identifiers, and an API test checks that no identifier appears in any payload.
- **API:** read-only, with input validation on every parameter and a test that SQL in a value is treated as data.
- **Supply chain:** `pip-audit` on a clean install of the API and `npm audit` on the web app on every pull request
  and every week ([security.yml](.github/workflows/security.yml)), CodeQL static analysis for Python and
  TypeScript, and weekly Dependabot updates that must pass the full test suite before merging.
- **Secrets:** none in the repository; cloud credentials live only in GitHub Actions secrets.
