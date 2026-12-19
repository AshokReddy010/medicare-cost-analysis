-- Every model variable that is "on" for a beneficiary, one row each, in the names the CMS coefficient tables
-- use. Scores are then a join to the coefficients and a sum.
with p as (select * from {{ ref('int_hcc_population') }}),
hcc as (select * from {{ ref('int_hcc_hcc') }}),
age_sex as (
    select bene_id,
        (case sex when 1 then 'M' else 'F' end)
        || case when age <= 34 then '0_34' when age <= 44 then '35_44' when age <= 54 then '45_54'
                when age <= 59 then '55_59' when age <= 64 then '60_64' when age <= 69 then '65_69'
                when age <= 74 then '70_74' when age <= 79 then '75_79' when age <= 84 then '80_84'
                when age <= 89 then '85_89' when age <= 94 then '90_94' else '95_GT' end as variable
    from p
),
demographic as (
    select bene_id, 'DISABL' as variable from p where disabl = 1
    union all select bene_id, 'ORIGDIS' from p where origdis = 1
    union all select bene_id, 'OriginallyDisabled_Female' from p where origdis = 1 and sex = 2
    union all select bene_id, 'OriginallyDisabled_Male' from p where origdis = 1 and sex = 1
),
hcc_vars as (select bene_id, 'HCC' || hcc as variable from hcc),
categories as (
    select distinct hcc.bene_id, c.category as variable
    from hcc join {{ ref('diagnosis_categories') }} c on c.hcc = hcc.hcc
),
counts as (
    select bene_id, case when count(*) >= 10 then 'D10P' else 'D' || count(*) end as variable
    from hcc group by bene_id
),
base as (
    select * from age_sex
    union all select * from demographic
    union all select * from hcc_vars
    union all select * from categories
    union all select * from counts
),
interactions as (
    select a.bene_id, i.interaction as variable
    from {{ ref('interactions') }} i
    join base a on a.variable = i.var_1
    join base b on b.bene_id = a.bene_id and b.variable = i.var_2
)
select bene_id, variable from base
union all
select bene_id, variable from interactions
