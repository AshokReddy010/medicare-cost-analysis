-- A flagged prescriber's drug mix against their specialty's: share_ratio = their share / specialty share.
with d as (
    select *, claims / sum(claims) over (partition by prescriber_id, data_year) as claim_share
    from {{ ref('stg_prescriber_drug') }}
)
select
    d.prescriber_id,
    d.data_year,
    d.brand_name,
    d.generic_name,
    d.claims,
    d.day_supply,
    d.drug_cost,
    d.beneficiaries,
    d.is_opioid,
    d.is_opioid_long_acting,
    d.is_antibiotic,
    d.is_antipsychotic,
    d.is_brand,
    d.claim_share,
    s.claim_share                         as specialty_claim_share,
    s.prescriber_share                    as specialty_prescriber_share,
    d.claim_share / nullif(s.claim_share, 0) as share_ratio
from d
left join {{ ref('stg_specialty_drug_share') }} s
  on s.specialty = d.specialty and s.data_year = d.data_year
 and s.brand_name = d.brand_name and s.generic_name = d.generic_name

-- Sorted by prescriber so one prescriber's drug list is read from a few row groups, not the whole table.
order by d.prescriber_id, d.data_year, d.claims desc
