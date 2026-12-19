-- Part D prescription drug events: one row per fill.
select
    PDE_ID                                           as pde_id,
    BENE_ID                                          as bene_id,
    {{ rif_date('SRVC_DT') }}                        as fill_date,
    lpad(PROD_SRVC_ID, 11, '0')                      as ndc,
    try_cast(DAYS_SUPLY_NUM as integer)              as days_supply,
    try_cast(QTY_DSPNSD_NUM as double)               as quantity,
    try_cast(FILL_NUM as integer)                    as fill_number,
    BRND_GNRC_CD                                     as brand_generic,
    {{ rif_amount('TOT_RX_CST_AMT') }}               as total_cost,
    {{ rif_amount('PTNT_PAY_AMT') }}                 as patient_paid,
    {{ rif_amount('CVRD_D_PLAN_PD_AMT') }}           as plan_paid
from {{ landed('pde') }}
