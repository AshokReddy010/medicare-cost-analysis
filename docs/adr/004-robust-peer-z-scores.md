# 004. Robust peer z-scores, not a supervised fraud model

**Context.** There is no public label for "fraud". OIG exclusions are rare (a few in ten thousand prescribers a year)
and many are unrelated to prescribing. A classifier trained on them would learn noise and be impossible to explain.

**Decision.** Compare each prescriber only with peers (specialty × state × year; national specialty when a state group
has fewer than 30), using robust z-scores, (x − median) / (1.4826 · MAD), on six interpretable measures. Combine a
weighted sum of the positive z-scores with an isolation forest over the same z-scores; store the top three reasons.

**Consequences.** Every flag can be explained in plain words and shown on a chart against the peer group. The model is
unsupervised, so exclusions are only used to *validate* (005), never to fit. The weights are a judgement, documented
in `gold.py` and on the Method page.
