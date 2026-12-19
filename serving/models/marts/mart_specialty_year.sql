select
    specialty,
    data_year,
    count(*)                                             as prescribers,
    count(*) filter (where is_flagged)                   as flagged,
    count(*) filter (where is_flagged) / count(*)        as flagged_rate,
    median(cost_per_beneficiary)                         as median_cost_per_beneficiary,
    median(opioid_share)                                 as median_opioid_share,
    median(brand_share)                                  as median_brand_share,
    sum(total_drug_cost)                                 as drug_cost
from {{ ref('mart_prescriber_year') }}
group by specialty, data_year
having count(*) >= 11
