-- Filter choices for the app, computed once at build time (the free web instance has 0.1 CPU; scanning five million
-- rows per page load to list reasons was too slow there).
with reasons as (
    select distinct trim(r) as value from {{ ref('mart_prescriber_year') }}, unnest(string_split(reasons, ';')) t(r)
    where reasons is not null
),
specialties as (
    select specialty as value, count(*) as n from {{ ref('mart_prescriber_year') }} group by 1 having count(*) >= 30
),
states as (
    select distinct state as value from {{ ref('mart_prescriber_year') }} where state is not null
)
select 'reason' as kind, value, null::bigint as n from reasons
union all select 'specialty', value, n from specialties
union all select 'state', value, null from states
