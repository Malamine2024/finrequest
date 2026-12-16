-- Une ligne par entreprise et exercice, les 16 indicateurs en colonnes,
-- avec le résultat du contrôle d'identité comptable. Seules les valeurs en dollars (ou en
-- nombre d'actions) entrent dans les colonnes : les dividendes de Chubb déclarés en francs
-- suisses y restent vides (pas de conversion), et restent visibles dans fct_annual_indicators.
{% set indicators = [
    'total_assets', 'total_liabilities', 'shareholders_equity', 'total_equity',
    'temporary_equity', 'cash', 'deposits', 'revenue', 'net_interest_income',
    'credit_loss_provision', 'premiums_earned', 'net_income', 'eps_basic',
    'eps_diluted', 'dividends_per_share', 'shares_outstanding'
] %}

with pivoted as (
    select
        ticker,
        fiscal_year,
        max(fiscal_year_end) as fiscal_year_end,
        {% for ind in indicators -%}
        max(case when indicator_id = '{{ ind }}' and unit not like 'CHF%' then value end) as {{ ind }}{{ "," if not loop.last }}
        {% endfor %}
    from {{ ref('fct_annual_indicators') }}
    group by ticker, fiscal_year
)

select
    p.ticker,
    c.entity_name,
    c.sector,
    p.fiscal_year,
    p.fiscal_year_end,
    {% for ind in indicators -%}
    p.{{ ind }},
    {% endfor -%}
    b.gap_ratio as balance_gap_ratio,
    b.passed    as balance_check_passed
from pivoted as p
join {{ ref('dim_company') }} as c
    on c.ticker = p.ticker
left join {{ ref('stg_balance_sheet_check') }} as b
    on  b.ticker = p.ticker
    and b.fiscal_year = p.fiscal_year
