-- Une ligne par indicateur : nom, unité et couverture.
with indicators as (
    select
        indicator_id,
        max(indicator_name) as indicator_name,
        max(case when unit not like 'CHF%' then unit end) as unit,
        count(*)            as observations
    from {{ ref('stg_annual_indicators') }}
    group by indicator_id
)

select
    i.indicator_id,
    i.indicator_name,
    i.unit,
    i.observations,
    c.scope       as coverage_scope,
    c.coverage
from indicators as i
left join {{ ref('stg_indicator_coverage') }} as c
    on c.indicator_id = i.indicator_id
