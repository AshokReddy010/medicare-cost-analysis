select
    cast(data_year as integer) as data_year,
    score,
    cast(k as integer)         as k,
    prescribers,
    positives,
    base_rate,
    hits,
    precision_at_k,
    lift
from read_parquet('{{ var("public_dir") }}/risk_validation/*.parquet')
