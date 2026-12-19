-- The worklist and the dossier header. Sorted by year, specialty and state so DuckDB's zone maps skip most of the
-- table for peer-group queries. "far_above" counts features more than 3 robust SDs above peers.
select
    r.*,
    r.risk_score >= {{ var('flag_score') }} as is_flagged,
    (case when r.z_cost_per_beneficiary > 3 then 1 else 0 end
     + case when r.z_brand_share > 3 then 1 else 0 end
     + case when r.z_opioid_share > 3 then 1 else 0 end
     + case when r.z_opioid_la_share > 3 then 1 else 0 end
     + case when r.z_day_supply_per_claim > 3 then 1 else 0 end
     + case when r.z_payments_usd > 3 then 1 else 0 end) as far_above,
    count(*) over (partition by r.data_year) as scored_in_year
from {{ ref('stg_risk') }} r
order by r.data_year, r.specialty, r.state, r.risk_rank
