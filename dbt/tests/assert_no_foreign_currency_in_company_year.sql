-- Aucune valeur déclarée en francs suisses ne doit entrer dans les colonnes en dollars
-- de mart_company_year (les dividendes de Chubb concernés doivent y rester vides).
select a.ticker, a.fiscal_year, a.indicator_id, a.value, a.unit
from {{ ref('stg_annual_indicators') }} as a
join {{ ref('mart_company_year') }} as c
    on c.ticker = a.ticker and c.fiscal_year = a.fiscal_year
where a.unit like 'CHF%'
  and a.indicator_id = 'dividends_per_share'
  and c.dividends_per_share is not null
