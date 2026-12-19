-- Who is in each adherence measure's denominator, and why everyone else is not. One row per beneficiary and
-- measure with any target fill in the year; status is 'eligible' or the first exclusion that applies.
{% set y = var('measurement_year') %}
with targets as (
    select bene_id, measure,
           min(fill_date)                as index_date,
           count(distinct fill_date)     as fill_dates
    from {{ ref('int_pde_classified') }} where role = 'target'
    group by bene_id, measure
),
months as (
    select bene_id, month, has_part_d from {{ ref('stg_member_month') }} where enrollment_year = {{ y }}
),
enrollment_end as (
    -- Part D enrollment runs from the index month until the first month without Part D
    select t.bene_id, t.measure,
           bool_or(m.month = month(t.index_date) and m.has_part_d)                            as enrolled_at_index,
           min(m.month) filter (where m.month > month(t.index_date) and not m.has_part_d)    as first_gap_month
    from targets t join months m using (bene_id)
    group by t.bene_id, t.measure
),
bene as (
    select bene_id, birth_date, death_date, esrd from {{ ref('stg_beneficiary') }} where enrollment_year = {{ y }}
),
periods as (
    select t.*, e.enrolled_at_index, b.birth_date, b.esrd,
           least(make_date({{ y }}, 12, 31),
                 coalesce(b.death_date, date '9999-12-31'),
                 coalesce(make_date({{ y }}, e.first_gap_month, 1) - interval 1 day, date '9999-12-31'))::date as period_end
    from targets t
    join enrollment_end e using (bene_id, measure)
    join bene b using (bene_id)
),
hospice as (
    select distinct bene_id from {{ ref('stg_claim_header') }}
    where claim_type = 'hospice' and year(from_date) <= {{ y }} and year(thru_date) >= {{ y }}
),
esrd_dx as (
    -- ESRD (N18.6) or dependence on dialysis (Z99.2) coded in the year
    select distinct bene_id from {{ ref('stg_claim_diagnosis') }}
    where year(from_date) = {{ y }} and icd10 in ('N186', 'Z992')
),
measure_exclusion as (
    -- insulin for the diabetes measure, sacubitril/valsartan for RAS antagonists, during the treatment period
    select distinct c.bene_id, c.measure
    from {{ ref('int_pde_classified') }} c
    join periods p using (bene_id, measure)
    where c.role = 'exclude' and c.fill_date between p.index_date and p.period_end
)
select
    p.bene_id,
    p.measure,
    p.index_date,
    p.period_end,
    datediff('day', p.index_date, p.period_end) + 1 as treatment_days,
    p.fill_dates,
    case
        when date_diff('year', p.birth_date, make_date({{ y }}, 12, 31)) < 18 then 'under 18'
        when not p.enrolled_at_index then 'not enrolled in Part D at first fill'
        when p.bene_id in (select bene_id from hospice) then 'hospice'
        when p.esrd or p.bene_id in (select bene_id from esrd_dx) then 'ESRD or dialysis'
        when exists (select 1 from measure_exclusion x where x.bene_id = p.bene_id and x.measure = p.measure)
            then case p.measure when 'diabetes' then 'insulin use' else 'sacubitril/valsartan use' end
        when p.fill_dates < 2 then 'fewer than two fills'
        when datediff('day', p.index_date, p.period_end) + 1 < 91 then 'treatment period under 91 days'
        else 'eligible'
    end as status
from periods p
