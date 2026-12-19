-- Condition categories (CCs) per beneficiary: measurement-year diagnoses mapped through the V28 ICD-10 table,
-- with the Medicare Code Editor age edits and the model's age and sex edits, kept only when the CC is one of
-- the 115 payment HCCs. Diagnoses come from inpatient, outpatient and physician (carrier) claims, the sources
-- the model accepts; SNF, home health, hospice and DME diagnoses are not risk-adjustable.
with dx as (
    select distinct bene_id, icd10
    from {{ ref('stg_claim_diagnosis') }}
    where claim_type in ('inpatient', 'outpatient', 'carrier')
      and year(from_date) = {{ var('measurement_year') }}
),
payment_hcc as (select distinct hcc from {{ ref('hierarchy') }}),
mapped as (
    select distinct p.bene_id, m.cc
    from dx
    join {{ ref('int_hcc_population') }} p using (bene_id)
    join {{ ref('icd10_cc_mapping') }} m on m.icd10 = dx.icd10
    where (m.mce_min_age is null or p.age >= m.mce_min_age)
      and (m.mce_max_age is null or p.age <= m.mce_max_age)
      and (m.edit_min_age is null or p.age >= m.edit_min_age)
      and (m.edit_max_age is null or p.age <= m.edit_max_age)
      and (m.sex_edit is null or m.sex_edit = p.sex)
      and m.cc in (select hcc from payment_hcc)
)
select bene_id, cc
from mapped
-- V28 rule: HCC 223 (heart failure, specified) counts only alongside another heart-failure CC
where not (
    cc = 223
    and not exists (select 1 from mapped o where o.bene_id = mapped.bene_id and o.cc in (221, 222, 224, 225, 226))
)
