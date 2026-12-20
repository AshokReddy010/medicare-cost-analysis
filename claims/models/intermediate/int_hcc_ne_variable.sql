-- The single new-enrollee variable for each beneficiary: Medicaid and originally-disabled status crossed with
-- the new-enrollee age/sex band (single years 65-69, and age 64 counted as 65 when entitlement was by age).
with p as (select * from {{ ref('int_hcc_population') }}),
band as (
    select *,
        case
            when age = 64 and orec <> 0 then '60_64'
            when age = 64 and orec = 0 then '65'
            when age <= 34 then '0_34' when age <= 44 then '35_44' when age <= 54 then '45_54'
            when age <= 59 then '55_59' when age <= 64 then '60_64'
            when age between 65 and 69 then cast(age as varchar)
            when age <= 74 then '70_74' when age <= 79 then '75_79' when age <= 84 then '80_84'
            when age <= 89 then '85_89' when age <= 94 then '90_94' else '95_GT'
        end as ne_band,
        (age >= 65 and orec = 1) as ne_origdis
    from p
)
select
    bene_id,
    case when medicaid = 1 then 'MCAID' else 'NMCAID' end
    || case when ne_origdis then '_ORIGDIS' else '_NORIGDIS' end
    || '_NE' || case sex when 1 then 'M' else 'F' end || ne_band as variable
from band
