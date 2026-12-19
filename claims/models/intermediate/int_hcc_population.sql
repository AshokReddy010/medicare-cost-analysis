-- Beneficiaries scored by the CMS-HCC model and the demographic facts the model needs.
-- Age is computed the way the CMS software does: whole years on the cutoff date (1 February of the payment year).
{% set cutoff = "date '" ~ var('hcc_age_cutoff') ~ "'" %}
with b as (
    select * from {{ ref('stg_beneficiary') }} where enrollment_year = {{ var('measurement_year') }}
),
last_month as (
    -- dual status of the last enrolled month of the year sets the Medicaid segment
    select bene_id, arg_max(dual_type, month) as dual_type
    from {{ ref('stg_member_month') }}
    where enrollment_year = {{ var('measurement_year') }} and (has_part_a or has_part_b)
    group by bene_id
),
aged as (
    select
        b.*,
        coalesce(l.dual_type, 'none') as dual_type,
        year({{ cutoff }}) - year(birth_date)
          - case when (month({{ cutoff }}), day({{ cutoff }})) < (month(birth_date), day(birth_date)) then 1 else 0 end
          as age
    from b left join last_month l using (bene_id)
)
select
    bene_id,
    birth_date,
    sex,
    orec,
    age,
    dual_type,
    (dual_type <> 'none')::int                                     as medicaid,
    (age < 65 and orec in (1, 2, 3))::int                          as disabl,
    (orec = 1 and not (age < 65 and orec in (1, 2, 3)))::int       as origdis,
    -- a new enrollee has fewer than 12 months of Part B in the data year, so has no full diagnosis history
    coalesce(part_b_months, 0) < 12                                as is_new_enrollee,
    case when coalesce(part_b_months, 0) < 12 then 'NE'
         else case dual_type when 'full' then 'COMMUNITY_FB' when 'partial' then 'COMMUNITY_PB' else 'COMMUNITY_N' end
              || case when age >= 65 then 'A' else 'D' end
    end                                                            as segment
from aged
