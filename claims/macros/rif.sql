{# Helpers for CMS RIF text fields. #}

{% macro rif_date(col) -%}
  try_strptime({{ col }}, '%d-%b-%Y')::date
{%- endmacro %}

{% macro rif_amount(col) -%}
  try_cast(nullif(trim({{ col }}), '') as decimal(14, 2))
{%- endmacro %}

{% macro landed(name) -%}
  read_parquet('{{ var("landing_dir") }}/{{ name }}.parquet')
{%- endmacro %}
