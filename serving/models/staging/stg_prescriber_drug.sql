select
    prescriber_id,
    cast(data_year as integer)          as data_year,
    brand_name,
    generic_name,
    specialty,
    state,
    cast(total_claims as bigint)        as claims,
    cast(total_day_supply as bigint)    as day_supply,
    cast(total_drug_cost as double)     as drug_cost,
    cast(total_beneficiaries as bigint) as beneficiaries,
    coalesce(is_opioid, false)          as is_opioid,
    coalesce(is_opioid_long_acting, false) as is_opioid_long_acting,
    coalesce(is_antibiotic, false)      as is_antibiotic,
    coalesce(is_antipsychotic, false)   as is_antipsychotic,
    is_brand
from read_parquet('{{ var("public_dir") }}/prescriber_drug_year/*.parquet')
