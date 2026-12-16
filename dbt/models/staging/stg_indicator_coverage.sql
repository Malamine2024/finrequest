select
    cast(indicator_id as varchar)          as indicator_id,
    cast(indicator_name as varchar)        as indicator_name,
    cast(scope as varchar)                 as scope,
    cast(company_years as integer)         as company_years,
    cast(total_company_years as integer)   as total_company_years,
    cast(coverage as double)               as coverage
from {{ source('raw', 'indicator_coverage') }}
