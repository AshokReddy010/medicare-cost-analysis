# Power BI: RxSentinel report

A six-page Power BI report on a star-schema model, saved as a Power BI Project (PBIP). The model is plain text (TMDL)
and every visual is its own JSON file (PBIR), so a change to a measure, a security role or a chart is reviewed in a
pull request like any other code.

![Overview page: flagged prescribers, drug cost, flag rate and back-test lift for 2024](../../docs/images/powerbi-overview.jpg)

## Pages

| Page | What it answers |
| --- | --- |
| **Overview** | How many prescribers were flagged in the selected year and the change from the year before, the drug cost they wrote and its share of Part D, the flag rate, the back-test lift, why they were flagged, which of the 20 largest specialties run high (switchable between three measures), and the five-year cost trend. The trend ignores the year slicer on purpose. |
| **States** | A heat map of every state's flag rate against the national rate, year by year, and the 15 states furthest above it in 2024. |
| **Review queue** | Flagged prescribers, highest risk first, filtered by year, state and specialty. Right-click a row to drill through. |
| **Prescriber profile** | Drill-through: one prescriber's drug cost per patient, opioid shares, brand share, days supplied and industry payments against the median of peers with the same specialty, in the same state and year. |
| **Back-test** | Lift over the base rate of later OIG exclusion for each scoring method, at the top 100 or the top 1,000 scores. |
| **Payments study** | The event study of industry payments with its 95% band, and why it does not support a causal claim. |

Hovering a specialty bar on the Overview shows a report-page tooltip with that specialty's numbers.

| | |
| --- | --- |
| ![States page](../../docs/images/powerbi-states.jpg) | ![Review queue page](../../docs/images/powerbi-queue.jpg) |
| ![Prescriber profile page (drill-through)](../../docs/images/powerbi-profile.jpg) | ![Back-test page](../../docs/images/powerbi-backtest.jpg) |
| ![Payments study page](../../docs/images/powerbi-payments.jpg) | |

## Model

```
                 ┌──────────── Year (dimension) ────────────┐
                 │ 1:*                                   1:* │
          Risk (fact, 5.1 M prescriber-years)        Validation (back-test)
                 │
   Metrics (all measures)   Flag reason · Profile metric · Specialty metric (disconnected)   Causal   AnalystStates (RLS)
```

- **Star schema.** `Risk` and `Validation` share a `Year` dimension, so one year slicer drives both. Implicit measures
  are switched off: every number on a page comes from a named, described DAX measure.
- **One measure table.** All 36 measures live in `Metrics`, in display folders, each with a description (catalogue
  below).
- **Flag reasons.** Six calculated columns read each prescriber's plain-language reasons; a disconnected `Flag reason`
  table and one `SWITCH` measure turn them into a single chart. The parsing started in Power Query, but a row-by-row
  text search over 5.1 million rows took about 2.5 minutes per file on a laptop; as DAX calculated columns it takes
  seconds.
- **Measure switch with a dynamic format string.** The specialty chart shows a ratio, a percentage or dollars
  depending on the reader's choice, and formats each correctly.
- **Per-row formats.** The profile table mixes dollars, shares and ratios in one column; a dynamic format string gives
  each row its own format.
- **Peer comparison that survives drill-through.** `Peer median` clears every filter on `Risk` before recomputing for
  the prescriber's own specialty, state and year. A drill-through from a table row passes every value of that row as a
  filter, so without this the "peer group" was the prescriber alone and every ratio came out as 1.0×.
- **Small groups cannot win a ranking.** Rankings use `Flag rate vs national, 1,000+`, which is blank where fewer than
  1,000 prescribers are scored, and the specialty chart keeps the 20 largest specialties with a Top N filter.
- **Row-level security.** The `State analyst` role filters `Risk` to the states mapped to the signed-in user in
  `AnalystStates` (dynamic RLS with `USERPRINCIPALNAME()`), mirroring the Unity Catalog row filter on the governed
  tables. `Integrity investigator` sees every state.

  Security must not change the yardstick. Computed naively, "national" means "the rows you can see", so an analyst
  restricted to Oklahoma and Texas saw a national rate of 0.55% and Oklahoma at 1.61×. The national counts now live
  in two columns on `Year` that are calculated at refresh, before security applies, so the analyst sees the true
  0.74% and Oklahoma at 1.27×, the same figures as the unrestricted report:

  ![The States page viewed as a State analyst: only Oklahoma and Texas, national rate still 0.74%](../../docs/images/powerbi-rls.jpg)
- **Custom theme.** `StaticResources/RegisteredResources/RxSentinel.json` carries the RxSentinel palette and type, the
  same as the web app.

## Open it

1. Download `public-export.zip` from the
   [serving-data release](https://github.com/AshokReddy010/medicare-cost-analysis/releases/tag/serving-data) and unzip
   it into `C:\RxSentinel`, which creates `C:\RxSentinel\public`.
2. Open `RxSentinel.pbip` in Power BI Desktop (free). If you unzipped elsewhere, set the `DataFolder` parameter under
   *Transform data → Edit parameters*.
3. Select *Refresh*. The first refresh imports about 5.1 million prescriber-years and takes several minutes; Power BI
   keeps the imported data in `.pbi/cache.abf`, which `.gitignore` leaves out of the repository.
4. Test the security role with *Modeling → View as → State analyst* and *Other user* = `analyst.tx@example.org`: only
   Texas and Oklahoma remain, and the national rate stays at 0.74%.

In Power BI Desktop the page buttons in the header and the Back button need Ctrl+click; in the Power BI service a plain
click works.

## Measures

| Folder | Measure | What it means |
| --- | --- | --- |
| Volume | Prescribers scored | Prescriber-years with a risk score. |
| Volume | Flagged prescribers | Prescribers in the top 1% of their year (risk score 99 or more), the same rule as the review desk. |
| Volume | Flagged prescribers PY | Flagged prescribers in the year before the latest year in the filter. |
| Volume | Flagged prescribers YoY % | Change in flagged prescribers from the previous year. |
| Rates | Flag rate | Share of scored prescribers who are flagged. |
| Rates | National flag rate | Flag rate for the whole country in the same years, ignoring state and specialty filters. |
| Rates | Flag rate vs national | How many times the national flag rate. 1.00× is the national rate. |
| Rates | Flag rate vs national, 1,000+ | Flag rate vs national, left blank where fewer than 1,000 prescribers are scored, so small groups cannot top a ranking by chance. |
| Rates | Specialty value | The measure picked in the specialty chart's switch. |
| Spending | Drug cost | Part D drug cost. |
| Spending | Flagged drug cost | Part D drug cost written by flagged prescribers. |
| Spending | Flagged cost share | Flagged prescribers' share of all Part D drug cost. |
| Spending | Median cost per patient | Median drug cost per Medicare patient across the prescribers in context. |
| Reasons | Flagged citing reason | Flagged prescribers whose reasons cite the reason in context. |
| Reasons | Share of flagged citing reason | A prescriber can cite several reasons, so the shares add up to more than 100%. |
| Back-test | Back-test lift | Precision among the top k scores divided by the base rate of later exclusion. Pick one k and one method. |
| Back-test | Back-test hits | Top-k prescribers later excluded by OIG. |
| Back-test | Back-test precision | Share of the top k later excluded by OIG. |
| Back-test | Back-test base rate | Share of all scored prescribers later excluded. |
| Back-test | Later exclusions | Scored prescribers later excluded by OIG, whatever their score. |
| Back-test | Back-test lift, top 1,000 | Headline lift: the combined score's top 1,000 in the selected year. |
| Back-test | Lift among all flagged | Same idea over every flagged prescriber (top 1%), not only the top 1,000. |
| Payments study | Effect estimate | Change in the paid brand's share of claims, in percentage points of share. |
| Payments study | Effect lower 95% | Lower end of the 95% bootstrap interval. |
| Payments study | Effect upper 95% | Upper end of the 95% bootstrap interval. |
| Payments study | Paid prescribers | Paid prescribers contributing to the estimate at that event time. |
| Profile | Prescriber value | The drilled-through prescriber's value for the metric in context. |
| Profile | Peer median | Median among prescribers with the same specialty and state in the same year. Clears every filter on Risk first, because a drill-through from a table row carries all of that row's values as filters. |
| Profile | Times peer median | The prescriber's value divided by the peer median; blank when the median is zero. |
| Profile | Risk score | The drilled-through prescriber's risk score. |
| Profile | Reasons text | The drilled-through prescriber's reasons, or a prompt when several are in context. |
| Labels | Flagged prescribers note | Card subtitle: change from the previous year. |
| Labels | Flag rate note | Card subtitle: how many prescribers the rate is out of. |
| Labels | Flagged cost note | Card subtitle: the share of all Part D drug cost. |
| Labels | Back-test note | Card subtitle: hits behind the headline lift. |
| Labels | Profile title | Profile page heading. |
