# Tableau: where flags concentrate

**▶ [Open the dashboard on Tableau Public](https://public.tableau.com/app/profile/ashok.reddy.bhimavarapu/viz/RxSentinelMedicarePartDPrescriberRisk/PrescriberRiskOverview)**

One dashboard, three linked views, built on Tableau Public:

- **States:** a filled map of the selected metric for each state. Clicking a state filters the other two views.
- **Specialties:** the selected metric for every specialty with at least 1,000 prescribers in the year, highest first.
- **Trend:** the metric from 2020 to 2024 for the selection, coloured by the change from the year before.

Two controls drive all three views: **Metric** (flag rate against the national rate, flag rate, or flagged share of
spending) and **Selected Year**.

## Data

[`scripts/build_tableau_extract.py`](../../scripts/build_tableau_extract.py) turns the public export into one CSV row
per year, state and specialty (13,806 rows): prescribers scored, prescribers flagged, drug cost, flagged drug cost,
claims, and how many flagged prescribers cite each reason. Groups with fewer than 11 prescribers are left out, the same
small-cell rule as the rest of the public output. [`tests/test_tableau_extract.py`](../../tests/test_tableau_extract.py)
checks the grouping, the flag rule, the reason counts and the small-cell rule.

```bash
python scripts/build_tableau_extract.py --public C:/RxSentinel/public --out rxsentinel_prescribing.csv
```

## Calculated fields

| Field | Formula | Why |
| --- | --- | --- |
| Flag Rate | `SUM([Flagged Prescribers]) / SUM([Prescribers])` | Share of prescribers flagged, at whatever level the view is drawn. |
| Flagged Spend Share | `SUM([Flagged Drug Cost]) / SUM([Drug Cost])` | Share of drug cost written by flagged prescribers. |
| National Flag Rate (LOD) | `MIN({FIXED [Year]: SUM([Flagged Prescribers])}) / MIN({FIXED [Year]: SUM([Prescribers])})` | A FIXED level-of-detail expression is computed before dimension filters, so clicking a state does not change the national yardstick it is compared with. |
| Flag Rate vs National | `[Flag Rate] / [National Flag Rate (LOD)]` | 1.00 is the national rate for the same year. |
| Specialty Size (LOD) | `{FIXED [Specialty], [Year]: SUM([Prescribers])}` | National size of each specialty-year, independent of the view's state filter. |
| Specialty With 1000+ Prescribers | `[Specialty Size (LOD)] >= 1000` | Keeps small specialties from topping the ranking by chance. |
| Selected Metric | `CASE [Metric] WHEN "Flag rate" THEN [Flag Rate] WHEN "Flagged share of spending" THEN [Flagged Spend Share] ELSE [Flag Rate vs National] END` | One field, three metrics: the Metric parameter swaps the measure in every view. |
| Is Selected Year | `[Year] = [Selected Year]` | Year filter driven by the parameter. |
| Change vs Prior Year (table calc) | `(ZN([Selected Metric]) - LOOKUP(ZN([Selected Metric]), -1)) / ABS(LOOKUP(ZN([Selected Metric]), -1))` | Table calculation along Year; colours the trend line. |

## Reading it

- With all states selected, the trend of *Flag rate vs national* is flat at 1.0 by definition. Click a state to see
  how it moves against the country.
- Within one small state, many specialties have few prescribers, so their bars move a lot from year to year. Treat
  them as small samples, not findings.
- 2024, specialties with at least 1,000 prescribers: Infectious Disease 2.36×, Neurosurgery 2.08× and Neurology 2.05×
  the national rate. The Power BI report ranks only the 20 largest specialties, so Neurology (2.05× in both) leads
  there; Infectious Disease (1.8% flagged) is the README's "most concentrated" specialty.
