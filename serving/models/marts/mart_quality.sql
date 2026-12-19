-- Latest result of every Great Expectations expectation, for the Data page.
select *
from {{ ref('stg_quality') }}
qualify row_number() over (partition by suite, expectation, kwargs order by validated_at desc) = 1
