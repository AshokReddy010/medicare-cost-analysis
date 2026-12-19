# 012. Prove the risk scores by reconciling with CMS's own software

**Context.** CMS-HCC risk scores decide how much Medicare Advantage plans are paid, and a re-implementation is easy to
get subtly wrong: hierarchies that must be judged before any HCC is dropped, the V28 rule that heart failure HCC 223
counts only with another heart-failure HCC, Medicare Code Editor age edits, sex-dependent mappings (D66 maps to a
different condition category for men and women), payment-HCC counts, interactions and the new-enrollee table with its
age-64 rule. Unit tests written from one's own reading of the specification can share one's own misreadings.

**Decision.** Implement the model in SQL (dbt), and reconcile it with the official CMS Python package (2026 midyear
final, V28 package T), run unmodified on the same beneficiaries and diagnoses. All nine segment scores must match to
three decimals for every beneficiary.

- In CI on the real synthetic data: 400 beneficiaries (the 150 with the most HCCs plus 250 spread by hash).
- In unit tests: hand-built beneficiaries for each rule the real data barely exercises (new enrollees, the age-64 rule,
  HCC 223, code edits, ten or more HCCs, disabled interactions).

The CMS package is committed (65 KB, public domain) and the model tables are derived from it into dbt seeds; CI fails
if the seeds drift from the package.

**Consequences.** The CMS code scores one beneficiary at a time in pandas loops (about 3 minutes for 400), so the full
population is reconciled through the sample rather than exhaustively. The scores are raw model scores: the payment-year
normalisation factor and coding-pattern adjustment are applied by CMS downstream and are out of scope, and every
beneficiary is scored in a community segment because the synthetic files carry no long-term institutional status.
