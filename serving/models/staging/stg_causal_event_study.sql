select upper(brand) as brand, cast(e as integer) as event_time, att, lo, hi, cast(n_treated as bigint) as n_treated
from read_parquet('{{ var("public_dir") }}/causal_event_study/*.parquet')
