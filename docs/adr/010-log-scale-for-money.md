# 010. Compare money on a log scale, with a fallback spread

**Context.** The first run on real data flagged 6,943 prescribers in 2024, and 5,915 of them (85%) carried the reason
"industry payments far above peers". Most prescribers receive no payments or a few meals, so a peer group's median is
near $0 and its MAD tiny: a single $5,000 speaker fee became hundreds of "standard deviations", hit the cap of 10, and
outweighed every prescribing measure. Where more than half the peers received nothing, MAD was exactly 0 and the
payment measure was silently ignored instead.

**Decision.** Industry payments and cost per patient (both heavy-tailed dollar amounts) are compared on a log1p scale.
When MAD is 0, the spread falls back to 1.2533 × the mean absolute deviation (which estimates the standard deviation
for normal data, as 1.4826 × MAD does). People still see raw values and raw peer percentiles; only the comparison
scale changes.

**Consequences.** A payment has to be large relative to what the specialty typically receives, in ratio terms, to
count. Tested with a synthetic group where only one prescriber is paid (`tests/test_gold.py`). The before/after mix of
reasons is in the incident log.
