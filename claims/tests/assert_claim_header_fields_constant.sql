-- The header is taken once per claim from the repeated line rows (stg_claim_header uses any_value), which is
-- only correct if those fields really repeat. Any claim whose lines disagree fails this test.
{% for t in ['inpatient', 'outpatient', 'carrier'] %}
select '{{ t }}' as claim_type, CLM_ID
from {{ landed(t) }}
group by CLM_ID
having count(distinct BENE_ID) > 1 or count(distinct CLM_FROM_DT) > 1 or count(distinct CLM_PMT_AMT) > 1
{{ 'union all' if not loop.last }}
{% endfor %}
