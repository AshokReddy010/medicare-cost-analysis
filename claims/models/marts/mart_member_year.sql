-- One row per member for the measurement year: enrollment, spending, risk score and adherence, the grain a
-- care-management or Star Ratings team works from. Risk-adjusted spend divides actual spend by the risk score,
-- so members who cost more than their conditions predict stand out.
{% set y = var('measurement_year') %}
with months as (
    select bene_id,
           count(*) filter (where is_ffs and has_part_a and has_part_b) as ffs_member_months,
           count(*) filter (where has_part_d)                            as part_d_months
    from {{ ref('stg_member_month') }} where enrollment_year = {{ y }} group by 1
),
spend as (
    select bene_id,
           sum(medicare_paid)                                                as medicare_paid,
           sum(medicare_paid) filter (where claim_type = 'inpatient')        as inpatient_paid,
           count(*) filter (where claim_type = 'inpatient')                  as inpatient_stays
    from {{ ref('stg_claim_header') }} where year(from_date) = {{ y }} group by 1
),
rx as (
    select bene_id, sum(total_cost) as part_d_cost, count(*) as part_d_fills
    from {{ ref('stg_pde') }} where year(fill_date) = {{ y }} group by 1
),
adh as (
    select bene_id,
           any_value(pdc) filter (where measure = 'diabetes') as pdc_diabetes,
           any_value(pdc) filter (where measure = 'ras')      as pdc_ras,
           any_value(pdc) filter (where measure = 'statins')  as pdc_statins,
           count(*) filter (where status = 'eligible' and not adherent) as nonadherent_measures
    from {{ ref('mart_adherence') }} group by 1
)
select
    b.bene_id,
    {{ y }}                                   as year,
    b.state_code,
    r.age, r.sex, r.dual_type, r.segment,
    r.risk_score, r.hcc_count, r.hccs,
    coalesce(m.ffs_member_months, 0)          as ffs_member_months,
    coalesce(m.part_d_months, 0)              as part_d_months,
    coalesce(s.medicare_paid, 0)              as medicare_paid,
    coalesce(s.inpatient_paid, 0)             as inpatient_paid,
    coalesce(s.inpatient_stays, 0)            as inpatient_stays,
    coalesce(x.part_d_cost, 0)                as part_d_cost,
    coalesce(x.part_d_fills, 0)               as part_d_fills,
    case when r.risk_score > 0 then round(coalesce(s.medicare_paid, 0) / r.risk_score, 2) end as risk_adjusted_paid,
    a.pdc_diabetes, a.pdc_ras, a.pdc_statins,
    coalesce(a.nonadherent_measures, 0)       as nonadherent_measures
from {{ ref('stg_beneficiary') }} b
join {{ ref('mart_risk_score') }} r using (bene_id)
left join months m using (bene_id)
left join spend s using (bene_id)
left join rx x using (bene_id)
left join adh a using (bene_id)
where b.enrollment_year = {{ y }}
