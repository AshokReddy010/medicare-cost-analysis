-- Inpatient and skilled nursing stays, admission through discharge. The PDC removes these days and shifts
-- the supply held during them (Attachment L). The claim dates stand in when an admission or discharge date is
-- missing.
select
    bene_id,
    claim_type,
    coalesce(admission_date, from_date)   as stay_start,
    coalesce(discharge_date, thru_date)   as stay_end
from {{ ref('stg_claim_header') }}
where claim_type in ('inpatient', 'snf')
  and coalesce(discharge_date, thru_date) >= make_date({{ var('measurement_year') }}, 1, 1)
  and coalesce(admission_date, from_date) <= make_date({{ var('measurement_year') }}, 12, 31)
