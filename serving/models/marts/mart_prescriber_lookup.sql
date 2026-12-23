-- One narrow row per prescriber-year, sorted by pseudonym. mart_prescriber_year is sorted for peer-group queries,
-- so finding one prescriber there scans the whole table; here zone maps on the sorted id skip almost all of it.
-- The API looks a prescriber up here first, then reads their rows from mart_prescriber_year by peer group.
select prescriber_id, data_year, specialty, state, risk_score
from {{ ref('mart_prescriber_year') }}
order by prescriber_id, data_year
