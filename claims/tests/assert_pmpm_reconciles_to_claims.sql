-- PMPM spending must add back up to the claims it came from: total paid in enrolled months per year equals the
-- sum of claim payments joined to enrolled member months, to the cent.
with mart as (select year, sum(medicare_paid) as paid from {{ ref('mart_pmpm') }} group by 1),
src as (
    select year(h.from_date) as year, sum(h.medicare_paid) as paid
    from {{ ref('stg_claim_header') }} h
    join {{ ref('stg_member_month') }} m
      on m.bene_id = h.bene_id and m.month_start = date_trunc('month', h.from_date)
     and m.is_ffs and m.has_part_a and m.has_part_b
    where year(h.from_date) <= {{ var('measurement_year') }}
    group by 1
)
select * from mart full join src using (year) where coalesce(mart.paid, -1) <> coalesce(src.paid, -1)
