-- CMS-HCC V28 risk scores, one row per beneficiary in the measurement year.
-- risk_score is the raw model score for the beneficiary's segment, before the normalisation factor and the MA
-- coding-pattern adjustment that CMS applies at payment time. All nine segment scores are kept so the result
-- can be reconciled with the CMS software, which reports every segment.
with ce as (
    select v.bene_id, f.segment, round(sum(f.coefficient), 3) as score
    from {{ ref('int_hcc_variables') }} v
    join {{ ref('ce_relative_factors') }} f on f.variable = v.variable
    group by v.bene_id, f.segment
),
ce_wide as (
    pivot ce on segment in ('COMMUNITY_NA', 'COMMUNITY_PBA', 'COMMUNITY_FBA', 'COMMUNITY_ND', 'COMMUNITY_PBD',
                            'COMMUNITY_FBD', 'INSTITUTIONAL') using any_value(score)
),
ne as (
    select v.bene_id, f.segment, round(f.coefficient, 3) as score
    from {{ ref('int_hcc_ne_variable') }} v
    join {{ ref('ne_relative_factors') }} f on f.variable = v.variable
),
ne_wide as (pivot ne on segment in ('NE', 'NE_SNP') using any_value(score)),
hccs as (
    select bene_id, count(*) as hcc_count, string_agg('HCC' || hcc, ' ' order by hcc) as hccs
    from {{ ref('int_hcc_hcc') }} group by bene_id
)
select
    p.bene_id,
    {{ var('measurement_year') }}                     as diagnosis_year,
    p.age,
    p.sex,
    p.orec,
    p.dual_type,
    p.is_new_enrollee,
    p.segment,
    coalesce(h.hcc_count, 0)                          as hcc_count,
    h.hccs,
    case p.segment
        when 'NE' then n."NE"
        when 'COMMUNITY_NA' then c."COMMUNITY_NA" when 'COMMUNITY_PBA' then c."COMMUNITY_PBA"
        when 'COMMUNITY_FBA' then c."COMMUNITY_FBA" when 'COMMUNITY_ND' then c."COMMUNITY_ND"
        when 'COMMUNITY_PBD' then c."COMMUNITY_PBD" when 'COMMUNITY_FBD' then c."COMMUNITY_FBD"
    end                                               as risk_score,
    coalesce(c."COMMUNITY_NA", 0)  as score_community_na,
    coalesce(c."COMMUNITY_PBA", 0) as score_community_pba,
    coalesce(c."COMMUNITY_FBA", 0) as score_community_fba,
    coalesce(c."COMMUNITY_ND", 0)  as score_community_nd,
    coalesce(c."COMMUNITY_PBD", 0) as score_community_pbd,
    coalesce(c."COMMUNITY_FBD", 0) as score_community_fbd,
    coalesce(c."INSTITUTIONAL", 0) as score_institutional,
    coalesce(n."NE", 0)            as score_ne,
    coalesce(n."NE_SNP", 0)        as score_ne_snp
from {{ ref('int_hcc_population') }} p
left join ce_wide c using (bene_id)
left join ne_wide n using (bene_id)
left join hccs h using (bene_id)
