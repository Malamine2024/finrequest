select
    cast(ticker as varchar)             as ticker,
    cast(fiscal_year as integer)        as fiscal_year,
    cast(indicator_id as varchar)       as indicator_id,
    cast(value as double)               as value,
    cast(previous_value as double)      as previous_value,
    cast(ratio as double)               as ratio,
    cast(concept_used as varchar)       as concept_used,
    cast(previous_concept as varchar)   as previous_concept,
    cast(reason as varchar)             as reason
from {{ source('raw', 'plausibility_flags') }}
