-- One row per beneficiary per month, unpivoted from the twelve monthly columns of the beneficiary file.
--   buy-in (entitlement): 1 = Part A only, 2 = Part B only, 3 = A and B; A/B/C are the same with state buy-in
--   HMO indicator: blank or 0 = fee-for-service that month
--   dual status: 02/04/08 full-benefit dual; 01/03/05/06 partial-benefit (QMB-only, SLMB-only, QI, QDWI)
{% set months = ['01','02','03','04','05','06','07','08','09','10','11','12'] %}
with m as (
    select
        BENE_ID as bene_id,
        cast(BENE_ENROLLMT_REF_YR as integer) as enrollment_year,
        unnest(range(1, 13))                                                      as month,
        unnest([{% for x in months %}MDCR_ENTLMT_BUYIN_IND_{{ x }}{{ ',' if not loop.last }}{% endfor %}]) as buyin,
        unnest([{% for x in months %}HMO_IND_{{ x }}{{ ',' if not loop.last }}{% endfor %}])               as hmo_ind,
        unnest([{% for x in months %}PTD_CNTRCT_ID_{{ x }}{{ ',' if not loop.last }}{% endfor %}])         as part_d_contract,
        unnest([{% for x in months %}DUAL_STUS_CD_{{ x }}{{ ',' if not loop.last }}{% endfor %}])          as dual_status
    from {{ landed('beneficiary') }}
)
select
    bene_id,
    enrollment_year,
    month,
    make_date(enrollment_year, month, 1)                         as month_start,
    buyin in ('1', '3', 'A', 'C')                                as has_part_a,
    buyin in ('2', '3', 'B', 'C')                                as has_part_b,
    coalesce(hmo_ind, '0') = '0'                                 as is_ffs,
    -- an enrolled Part D month carries a contract ID; '0', 'N', 'X' and blanks mean no Part D plan
    part_d_contract is not null and part_d_contract not in ('0', 'N', 'X', '*')  as has_part_d,
    case when dual_status in ('02', '04', '08') then 'full'
         when dual_status in ('01', '03', '05', '06') then 'partial'
         else 'none' end                                         as dual_type
from m
