-- Event-study estimates per brand, in percentage points of the prescriber's claims, plus a verdict per brand
-- that the study page can state plainly.
with es as (select * from {{ ref('stg_causal_event_study') }}),
post as (
    select brand,
           avg(att) filter (where event_time >= 0)            as avg_post_att,
           bool_and(lo > 0) filter (where event_time >= 0)    as all_post_above_zero,
           max(abs(att)) filter (where event_time < -1)       as max_pre_abs,
           bool_or(lo > 0 or hi < 0) filter (where event_time < -1) as pre_trend_flag,
           max(n_treated)                                     as n_treated
    from es group by brand
)
select es.*, post.avg_post_att, post.all_post_above_zero, post.max_pre_abs, post.pre_trend_flag,
       post.n_treated as brand_n_treated
from es join post using (brand)
