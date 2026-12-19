-- Per-member-per-month (PMPM) Medicare spending by year and claim type, fee-for-service members with Parts A
-- and B. Claims are counted in the month of their from-date and only when the member was enrolled that month:
-- paid amounts outside enrolled months are excluded from both numerator and denominator, as payers do.
with mm as (
    select bene_id, month_start
    from {{ ref('stg_member_month') }}
    where is_ffs and has_part_a and has_part_b
),
paid as (
    select h.claim_type, date_trunc('month', h.from_date) as month_start, h.bene_id, h.medicare_paid
    from {{ ref('stg_claim_header') }} h
),
in_enrolled as (
    select p.* from paid p join mm using (bene_id, month_start)
),
months as (
    select year(month_start) as year, count(*) as member_months from mm group by 1
)
select
    year(i.month_start)                                  as year,
    i.claim_type,
    m.member_months,
    sum(i.medicare_paid)                                 as medicare_paid,
    round(sum(i.medicare_paid) / m.member_months, 2)    as pmpm,
    count(*)                                             as claims,
    round(1000.0 * 12 * count(*) / m.member_months, 1)  as claims_per_1000_member_years
from in_enrolled i
join months m on m.year = year(i.month_start)
where year(i.month_start) <= {{ var('measurement_year') }}
group by 1, 2, 3
