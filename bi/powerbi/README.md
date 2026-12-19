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
   it, for example to `C:\RxSentinel\public`.
2. Open `RxSentinel.pbip` in Power BI Desktop (free). If you unzipped elsewhere, set the `DataFolder` parameter under
   *Transform data → Edit parameters*, then *Refresh*.
3. Test the security role with *Modeling → View as → State analyst* and *Other user* = `analyst.tx@example.org`: only
   Texas and Oklahoma remain.
