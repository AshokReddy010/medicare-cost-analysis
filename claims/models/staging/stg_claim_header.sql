-- One row per claim across the seven fee-for-service claim types. Institutional claims arrive one row per
-- revenue-centre line and carrier/DME claims one row per line item, with the header fields repeated; the header
-- is taken once per claim (a singular test checks the repeated fields really are constant).
{% set types = {
    'inpatient':  {'adm': 'CLM_ADMSN_DT', 'dis': 'NCH_BENE_DSCHRG_DT', 'npi': 'ORG_NPI_NUM'},
    'outpatient': {'adm': None, 'dis': None, 'npi': 'ORG_NPI_NUM'},
    'snf':        {'adm': 'CLM_ADMSN_DT', 'dis': 'NCH_BENE_DSCHRG_DT', 'npi': 'ORG_NPI_NUM'},
    'hha':        {'adm': None, 'dis': None, 'npi': 'ORG_NPI_NUM'},
    'hospice':    {'adm': None, 'dis': None, 'npi': 'ORG_NPI_NUM'},
    'carrier':    {'adm': None, 'dis': None, 'npi': 'CARR_CLM_BLG_NPI_NUM'},
    'dme':        {'adm': None, 'dis': None, 'npi': None},
} %}
{% for t, c in types.items() %}
select
    '{{ t }}'                                              as claim_type,
    CLM_ID                                                 as claim_id,
    any_value(BENE_ID)                                     as bene_id,
    {{ rif_date('any_value(CLM_FROM_DT)') }}               as from_date,
    {{ rif_date('any_value(CLM_THRU_DT)') }}               as thru_date,
    {% if c.adm %}{{ rif_date('any_value(' ~ c.adm ~ ')') }}{% else %}cast(null as date){% endif %} as admission_date,
    {% if c.dis %}{{ rif_date('any_value(' ~ c.dis ~ ')') }}{% else %}cast(null as date){% endif %} as discharge_date,
    {{ rif_amount('any_value(CLM_PMT_AMT)') }}             as medicare_paid,
    nullif(any_value(PRNCPAL_DGNS_CD), '')                 as principal_dx,
    {% if c.npi %}nullif(any_value({{ c.npi }}), ''){% else %}cast(null as varchar){% endif %} as provider_npi,
    count(*)                                               as source_lines
from {{ landed(t) }}
group by CLM_ID
{{ 'union all' if not loop.last }}
{% endfor %}
