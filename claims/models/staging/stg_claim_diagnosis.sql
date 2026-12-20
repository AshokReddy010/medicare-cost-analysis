-- One row per distinct diagnosis code on a claim (principal plus secondary positions), from every claim type.
-- Which claim types feed risk adjustment is decided downstream, not here.
{% set types = {'inpatient': 25, 'outpatient': 25, 'snf': 25, 'hha': 25, 'hospice': 25, 'carrier': 12, 'dme': 12} %}
with long as (
{% for t, n in types.items() %}
    select '{{ t }}' as claim_type, CLM_ID as claim_id, BENE_ID as bene_id, CLM_FROM_DT as from_dt,
           unnest([PRNCPAL_DGNS_CD{% for i in range(1, n + 1) %}, ICD_DGNS_CD{{ i }}{% endfor %}]) as dx
    from {{ landed(t) }}
    {{ 'union all' if not loop.last }}
{% endfor %}
)
select distinct
    claim_type,
    claim_id,
    bene_id,
    {{ rif_date('from_dt') }}               as from_date,
    upper(replace(trim(dx), '.', ''))      as icd10
from long
where nullif(trim(dx), '') is not null
