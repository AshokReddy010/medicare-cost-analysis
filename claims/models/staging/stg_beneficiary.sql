-- One row per beneficiary per enrollment year, typed. The RIF beneficiary file reflects status at year end.
select
    BENE_ID                                            as bene_id,
    cast(BENE_ENROLLMT_REF_YR as integer)              as enrollment_year,
    {{ rif_date('BENE_BIRTH_DT') }}                    as birth_date,
    {{ rif_date('BENE_DEATH_DT') }}                    as death_date,
    cast(SEX_IDENT_CD as integer)                      as sex,          -- 1 male, 2 female
    cast(ENTLMT_RSN_ORIG as integer)                   as orec,         -- original reason: 0 age, 1 disability, 2 ESRD, 3 both
    cast(ENTLMT_RSN_CURR as integer)                   as crec,
    ESRD_IND = 'Y'                                     as esrd,
    STATE_CODE                                         as state_code,
    COUNTY_CD                                          as county_code,
    try_cast(BENE_HI_CVRAGE_TOT_MONS as integer)       as part_a_months,
    try_cast(BENE_SMI_CVRAGE_TOT_MONS as integer)      as part_b_months,
    try_cast(BENE_HMO_CVRAGE_TOT_MONS as integer)      as ma_months,
    try_cast(PTD_PLAN_CVRG_MONS as integer)            as part_d_months,
    try_cast(DUAL_ELGBL_MONS as integer)               as dual_months,
    {{ rif_date('COVSTART') }}                         as coverage_start
from {{ landed('beneficiary') }}
