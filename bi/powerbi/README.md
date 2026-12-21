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

## Report

The report is saved in the PBIR format, one `visual.json` per visual, so a change to a chart shows up in a pull request
like any other code change.

- **Overview:** headline cards (flagged prescriber-years, flagged share of drug cost, flagged rate, lift), a year
  slicer, flagged rate for the 20 largest specialties (a Top N visual filter by prescribers scored, so specialties with
  a few hundred prescribers cannot top the chart by chance), and flagged drug cost by year.
- **Validation:** the back-test behind the lift figure. For each year and scoring method, how many of the top 1,100
  prescribers were later excluded by the HHS Office of Inspector General, against the base rate. The later years have
  had less time for exclusions to happen, so their hit counts are lower by construction, not because the model got
  worse.
