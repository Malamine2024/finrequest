-- Indicateurs annuels : noms en minuscules, types explicites.
select
    cast(ticker as varchar)            as ticker,
    cast(cik as bigint)                as cik,
    cast(entity_name as varchar)       as entity_name,
    cast(sector as varchar)            as sector,
    cast(fiscal_year as integer)       as fiscal_year,
    cast(fiscal_year_end as date)      as fiscal_year_end,
    cast(indicator_id as varchar)      as indicator_id,
    cast(indicator_name as varchar)    as indicator_name,
    cast(value as double)              as value,
    cast(unit as varchar)              as unit_reported,
    -- Unité normalisée. Deux particularités des déclarations XBRL :
    --  - Travelers (TRV) a étiqueté deux bénéfices par action « pure » (sans dimension) :
    --    ce sont bien des dollars par action ;
    --  - Chubb (CB), domiciliée en Suisse, a déclaré certains dividendes en francs suisses,
    --    parfois avec l'unité « CHF » seule : il s'agit de CHF par action.
    case
        when unit = 'pure' and indicator_id in ('eps_basic', 'eps_diluted') then 'USD/shares'
        when unit = 'CHF' and indicator_id = 'dividends_per_share' then 'CHF/shares'
        else cast(unit as varchar)
    end                                as unit,
    cast(concept_used as varchar)      as concept_used,
    cast(concept_rank as integer)      as concept_rank,
    cast(concept_fallback as boolean)  as concept_fallback,
    cast(accession as varchar)         as accession,
    cast(filed as date)                as filed
from {{ source('raw', 'annual_indicators') }}
