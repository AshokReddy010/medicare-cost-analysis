select run_id, suite, expectation, kwargs, success, validated_at
from read_parquet('{{ var("public_dir") }}/quality_results/*.parquet')
