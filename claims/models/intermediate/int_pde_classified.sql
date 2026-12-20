-- Part D fills of the measurement year with their adherence-measure role. A drug is matched through its NDC's
-- RxNorm concept to ATC classes (RxClass returns ATC level 4) and, where level 4 is not specific enough, to an
-- ingredient: sacubitril/valsartan sits in C09DX beside ordinary ARB combinations, and meglitinides share A10BX
-- with drugs outside the measure. The most specific matching rule wins.
with fills as (
    select * from {{ ref('stg_pde') }}
    where year(fill_date) = {{ var('measurement_year') }} and days_supply > 0
),
matched as (
    select f.pde_id, c.measure, c.role, x.ingredients,
           length(c.atc_prefix) + case when c.ingredient is null then 0 else 100 end as specificity
    from fills f
    join {{ ref('ndc_atc') }} x on x.ndc = f.ndc
    join {{ ref('adherence_classes') }} c
      on starts_with(x.atc_class_id, c.atc_prefix)
     and (c.ingredient is null or list_contains(string_split(x.ingredients, '|'), c.ingredient))
),
best as (
    select pde_id, measure, arg_max(role, specificity) as role, any_value(ingredients) as ingredients
    from matched group by pde_id, measure
)
select f.pde_id, f.bene_id, f.fill_date, f.days_supply, f.ndc, b.measure, b.role, b.ingredients
from fills f join best b using (pde_id)
