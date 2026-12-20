-- Payment HCCs after the hierarchies: a CC is dropped when the beneficiary also has a more severe CC whose
-- hierarchy row lists it. Exclusions are judged on the CCs before any are dropped, as in the CMS software.
select c.bene_id, c.cc as hcc
from {{ ref('int_hcc_cc') }} c
where not exists (
    select 1
    from {{ ref('int_hcc_cc') }} higher
    join {{ ref('hierarchy') }} h on h.hcc = higher.cc and h.excluded_hcc = c.cc
    where higher.bene_id = c.bene_id
)
