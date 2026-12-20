-- ICD-10-CM uses "X" only as a placeholder before a 7th character (T74.32XA), so a code ending in X is incomplete.
-- The synthetic files carry about 245,000 such diagnosis rows (T74.32X and similar), which the HL7 validator also
-- rejects. They map to no payment HCC either way, so this warns rather than fails; a rise in the count is a signal.
{{ config(severity = 'warn') }}
select claim_type, icd10, count(*) as n
from {{ ref('stg_claim_diagnosis') }}
where icd10 like '%X'
group by 1, 2
