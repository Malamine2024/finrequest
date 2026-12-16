-- Une ligne par entreprise : identité, secteur et années couvertes.
select
    ticker,
    max(cik)            as cik,
    max(entity_name)    as entity_name,
    max(sector)         as sector,
    min(fiscal_year)    as first_fiscal_year,
    max(fiscal_year)    as last_fiscal_year,
    count(distinct fiscal_year) as fiscal_years
from {{ ref('stg_annual_indicators') }}
group by ticker
