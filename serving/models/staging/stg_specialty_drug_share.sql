select
    specialty,
    cast(data_year as integer) as data_year,
    brand_name,
    generic_name,
    cast(claims as bigint)     as claims,
    cast(prescribers as bigint) as prescribers,
    cast(drug_cost as double)  as drug_cost,
    claim_share,
    prescriber_share
from read_parquet('{{ var("public_dir") }}/agg_specialty_drug_share/*.parquet')
