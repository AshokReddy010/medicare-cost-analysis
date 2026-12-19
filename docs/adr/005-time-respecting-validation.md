# 005. Validate against later OIG exclusions, respecting time

**Context.** Checking a score against exclusions that happened *before* the scored year would reward the model for
describing the past.

**Decision.** Features from year *t* are compared with exclusions dated after 31 December of year *t*. Prescribers
already excluded by then are removed from the evaluation. Report the base rate, hits and precision in the top 100 and
1,000, and lift, for the combined score and for each component alone.

**Consequences.** Honest, modest numbers. OIG removes reinstated people from its list, so some true positives are
missing; that biases lift downwards, and the Method page says so.
