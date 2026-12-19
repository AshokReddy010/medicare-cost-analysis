-- Headline numbers per year for the desk.
with p as (select * from {{ ref('mart_prescriber_year') }})
select
    data_year,
    count(*)                                                       as prescribers_scored,
    count(*) filter (where is_flagged)                             as prescribers_flagged,
    sum(total_drug_cost)                                           as drug_cost,
    sum(total_drug_cost) filter (where is_flagged)                 as flagged_drug_cost,
    sum(total_drug_cost) filter (where is_flagged) / nullif(sum(total_drug_cost), 0) as flagged_cost_share,
    sum(total_claims)                                              as claims,
    sum(payments_usd)                                              as payments_usd,
    sum(payments_usd) filter (where is_flagged)                    as flagged_payments_usd,
    count(distinct specialty)                                      as specialties,
    count(*) filter (where excluded_after)                         as later_excluded,
    count(*) filter (where excluded_after and is_flagged)          as later_excluded_flagged
from p
group by data_year
