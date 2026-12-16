-- Faits : une valeur par entreprise, exercice et indicateur, avec sa provenance XBRL
-- et le signalement éventuel de la couche gold (variation invraisemblable, changement de concept).
select
    a.ticker,
    a.fiscal_year,
    a.indicator_id,
    a.fiscal_year_end,
    a.value,
    a.unit,
    a.concept_used,
    a.concept_rank,
    a.concept_fallback,
    a.accession,
    a.filed,
    f.reason is not null as is_flagged,
    f.reason             as flag_reason
from {{ ref('stg_annual_indicators') }} as a
left join {{ ref('stg_plausibility_flags') }} as f
    on  f.ticker = a.ticker
    and f.fiscal_year = a.fiscal_year
    and f.indicator_id = a.indicator_id
