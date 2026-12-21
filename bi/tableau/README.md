# Tableau: where flags concentrate

**▶ [Open the dashboard on Tableau Public](https://public.tableau.com/app/profile/ashok.reddy.bhimavarapu/viz/RxSentinelMedicarePartDPrescriberRisk/PrescriberRiskOverview)**

![The dashboard with Mississippi selected](../../docs/images/tableau-dashboard.jpg)

*Mississippi selected: its specialties re-rank, and its flag rate (red) runs well above the national rate (grey)
from 2021 on.*

One dashboard, three linked views and a short reading guide:

- **By state:** a filled map of the chosen metric for states with at least 1,000 prescribers in the year, on a single
  red scale. Darker is higher. The tooltip shows prescribers scored and flagged. Clicking a state filters the other
  two views.
- **By specialty:** the chosen metric for every specialty with at least 1,000 prescribers nationally, ranked, with the
  value on each bar.
- **Flag rate by year:** the share of prescribers flagged, 2020 to 2024, for the selection (red) against the whole
  country (grey). With nothing selected the two lines coincide; select a state to see it pull away.

Two controls drive the views: **Metric** (flag rate against the national rate, flag rate, or flagged share of
spending) and **Selected Year**. Titles update with both, for example *By state: Flag rate vs national, 2024*.

### Design choices

- **One colour scale, one meaning.** The map carries the only colour legend. The bars use a single colour because
  their length already encodes the value; a second colour scale would sit under the map's legend and mislead.
- **Small groups are not ranked.** States and specialties need 1,000+ prescribers, the same rule as the Power BI report,
  so a group of a dozen prescribers cannot top a ranking by chance. Territories with a handful of prescribers had
  pinned the old colour scale at 0.
- **The trend has a baseline.** The first version plotted the chosen metric over time, which for *Flag rate vs
  national* is 1.0 every year by definition: a flat line. It now plots the flag rate itself against a national line
  computed with a FIXED expression, so a state's line moves against a fixed yardstick.
- **The map opens on the lower 48.** Alaska, Hawaii and Puerto Rico are still on the map: pan or use the home button.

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
| State With 1000+ Prescribers | `{FIXED [State], [Year]: SUM([Prescribers])} >= 1000` | The same rule for the map. FIXED, so the cut does not move with the other filters. |
| Metric value | `CASE [Metric] WHEN "Flag rate" THEN [Flag Rate] WHEN "Flagged share of spending" THEN [Flagged Spend Share] ELSE [Flag Rate vs National] END` | One field, three metrics: the Metric parameter swaps the measure in every view. |
| Is Selected Year | `[Year] = [Selected Year]` | Year filter driven by the parameter. |

## Reading it

- Within one small state, many specialties have few prescribers, so their bars move a lot from year to year. Treat
  them as small samples, not findings.
- 2024, specialties with at least 1,000 prescribers: Infectious Disease 2.36×, Neurosurgery 2.08× and Neurology 2.05×
  the national rate. The Power BI report ranks only the 20 largest specialties, so Neurology (2.05× in both) leads
  there; Infectious Disease (1.8% flagged) is the README's "most concentrated" specialty.
