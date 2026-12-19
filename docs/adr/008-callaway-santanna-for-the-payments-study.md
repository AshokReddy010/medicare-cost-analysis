# 008. Callaway–Sant'Anna for the payments study

**Context.** Doctors are first paid in different years. The classic two-way fixed-effects difference-in-differences
regression is biased under staggered timing with effects that change over time, because already-treated units act as
controls.

**Decision.** Estimate group-time effects with never-treated controls (Callaway & Sant'Anna, 2021), base year = the
year before first payment, controls reweighted to each cohort's specialty × state × baseline-prescribing strata;
aggregate by event time; prescriber-clustered bootstrap for intervals. Pre-period estimates are reported as placebo
tests and a brand with diverging pre-trends is labelled not interpretable.

**Consequences.** Implemented from first principles (`spark/causal.py`) and tested on synthetic data with a known
effect. Selection on unobserved intent cannot be ruled out; the study page says so in plain words.
