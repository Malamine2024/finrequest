-- Une ligne par exercice : dimension commune à toutes les tables annuelles, pour qu'un
-- filtre d'année dans Power BI s'applique à la fois aux faits, aux profils et aux ratios.
select
    fiscal_year,
    cast(fiscal_year as varchar)   as fiscal_year_label,
    fiscal_year = max(fiscal_year) over () as is_latest_year,
    count(distinct ticker)         as companies_reporting
from {{ ref('stg_annual_indicators') }}
group by fiscal_year
