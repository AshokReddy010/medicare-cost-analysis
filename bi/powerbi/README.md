# Power BI: RxSentinel semantic model

A Power BI Project (PBIP) whose semantic model is plain text (TMDL), so every table, measure and security role is
reviewed in pull requests like code.

- **Tables:** `Risk` (scored prescriber-years), `Validation` (precision and lift), `Causal` (event-study estimates),
  `AnalystStates` (who may see which state).
- **Measures (DAX):** prescribers scored and flagged, flagged rate, flagged drug cost and its share of spending,
  base rate, precision among flagged, lift, change from the previous year, peer medians.
- **Row-level security:** the `State analyst` role filters `Risk` to the states mapped to the signed-in user in
  `AnalystStates` (dynamic RLS with `USERPRINCIPALNAME()`), mirroring the Unity Catalog row filter on the governed
  tables. `Integrity investigator` sees every state.

## Open it

1. Download `public-export.zip` from the
   [serving-data release](https://github.com/AshokReddy010/medicare-cost-analysis/releases/tag/serving-data) and unzip
   it into `C:\RxSentinel`, which creates `C:\RxSentinel\public`.
2. Open `RxSentinel.pbip` in Power BI Desktop (free). If you unzipped elsewhere, set the `DataFolder` parameter under
   *Transform data → Edit parameters*, then *Refresh*.
3. Test the security role with *Modeling → View as → State analyst* and *Other user* = `analyst.tx@example.org`: only
   Texas and Oklahoma remain.

The first refresh imports about 5.1 million prescriber-years and takes a few minutes. Power BI keeps the imported data
in `.pbi/cache.abf`, which `.gitignore` leaves out of the repository.

## Model

A star schema: `Risk` (one row per prescriber-year) and `Validation` (the back-test) share a `Year` dimension, so a
single year slicer drives both. Every measure lives in a `Metrics` table, grouped in display folders (Volume, Rates,
Spending, Reasons, Back-test, Payments study, Profile, Labels) and described in the model, and implicit measures are
switched off so every number in the report comes from a reviewed DAX expression.

- **Flag reasons:** Power Query parses each prescriber's plain-language reasons into six flags; a disconnected
  `Flag reason` table and one `SWITCH` measure turn them into a single chart.
- **Field parameter:** `Specialty metric` lets the reader switch the specialty chart between the flag rate against the
  national rate, the flag rate and flagged drug cost.
- **Dynamic format strings:** the profile table mixes dollars, shares and ratios in one column; each row formats
  itself.
- **Peer comparison:** `Peer median` recomputes the median for the drilled-through prescriber's own specialty and
  state, in the same year.

## Report

Saved in the PBIR format, one `visual.json` per visual, with a custom theme in `StaticResources`, so a change to a chart
shows up in a pull request like any other code change.

| Page | What it answers |
| --- | --- |
| **Overview** | How many prescribers were flagged in the selected year, how much they prescribed, the back-test lift, why they were flagged, which large specialties run high, and the five-year trend (the trend ignores the year slicer on purpose). |
| **States** | A heat map of each state's flag rate against the national rate, year by year. |
| **Review queue** | Flagged prescribers, highest risk first, filtered by state and specialty. Right-click a row to drill through. |
| **Prescriber profile** | Drill-through: one prescriber's measures against the median of peers with the same specialty, state and year. |
| **Back-test** | Lift over the base rate for each scoring method, at the top 100 or top 1,000 scores, with the right-censoring caveat. |
| **Payments study** | The event study of industry payments, with its 95% band, and why it does not support a causal claim. |

Hovering a specialty bar shows a report-page tooltip with that specialty's numbers.
