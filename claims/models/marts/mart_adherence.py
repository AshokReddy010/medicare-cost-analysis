"""Part D Star Ratings adherence (PDC) per beneficiary and measure: diabetes, RAS antagonists, statins.

The population and exclusions are SQL (int_adherence_population). The day-by-day PDC with overlap shifting and
facility-stay adjustment is sequential, so it runs here in Python using the tested rxsentinel.claims.pdc module.
"""

from collections import defaultdict


def model(dbt, session):
    dbt.config(materialized="table")
    from rxsentinel.claims.pdc import Fill, Stay, proportion_of_days_covered

    pop = dbt.ref("int_adherence_population").df()
    fills = dbt.ref("int_pde_classified").df()
    stays = dbt.ref("int_facility_stays").df()

    by_key = defaultdict(list)
    for r in fills[fills["role"] == "target"].itertuples(index=False):
        ingredients = frozenset(filter(None, str(r.ingredients or "").split("|"))) or frozenset({r.ndc})
        by_key[(r.bene_id, r.measure)].append(Fill(r.fill_date, int(r.days_supply), ingredients))
    stays_by_bene = defaultdict(list)
    for r in stays.itertuples(index=False):
        stays_by_bene[r.bene_id].append(Stay(r.stay_start, r.stay_end))

    covered, period, pdc = [], [], []
    for r in pop.itertuples(index=False):
        if r.status != "eligible":
            covered.append(None), period.append(None), pdc.append(None)
            continue
        res = proportion_of_days_covered(
            r.index_date, r.period_end, by_key[(r.bene_id, r.measure)], stays_by_bene[r.bene_id]
        )
        covered.append(res.covered_days), period.append(res.period_days)
        pdc.append(None if res.value is None else round(res.value, 4))

    out = pop.copy()
    out["covered_days"] = covered
    out["adjusted_period_days"] = period
    out["pdc"] = pdc
    out["adherent"] = [None if v is None else v >= 0.8 for v in pdc]
    # a stay covering the whole treatment period leaves nothing to measure
    out.loc[out["status"].eq("eligible") & out["pdc"].isna(), "status"] = "facility stay for the whole period"
    return out
