-- Ratios financiers par entreprise et exercice, calculés à partir des valeurs déclarées.
-- Les rendements (ROE, ROA, revenu d'intérêts) utilisent la moyenne du début et de la fin
-- de l'exercice : ils restent vides si l'exercice précédent manque. Une division par zéro
-- donne une valeur vide (nullif).

with cy as (
    select * from {{ ref('mart_company_year') }}
),

joined as (
    select
        cy.*,
        py.shareholders_equity  as prev_shareholders_equity,
        py.total_assets         as prev_total_assets,
        py.net_income           as prev_net_income,
        py.revenue              as prev_revenue
    from cy
    left join cy as py
        on  py.ticker = cy.ticker
        and py.fiscal_year = cy.fiscal_year - 1
)

select
    ticker,
    entity_name,
    sector,
    fiscal_year,

    -- Rentabilité
    net_income / nullif((shareholders_equity + prev_shareholders_equity) / 2, 0) as roe,
    net_income / nullif((total_assets + prev_total_assets) / 2, 0)               as roa,

    -- Solidité
    shareholders_equity / nullif(total_assets, 0)  as equity_to_assets,

    -- Croissance (dénominateur en valeur absolue : une perte suivie d'un bénéfice donne une hausse)
    (net_income - prev_net_income) / nullif(abs(prev_net_income), 0)  as net_income_growth,
    (revenue - prev_revenue) / nullif(abs(prev_revenue), 0)           as revenue_growth,

    -- Distribution
    dividends_per_share / nullif(eps_diluted, 0)  as payout_ratio,

    -- Banques
    case when sector = 'bank'
        then net_interest_income / nullif((total_assets + prev_total_assets) / 2, 0)
    end as net_interest_income_to_assets,
    case when sector = 'bank'
        then credit_loss_provision / nullif(net_interest_income, 0)
    end as provision_to_net_interest_income,
    case when sector = 'bank'
        then deposits / nullif(total_liabilities, 0)
    end as deposits_to_liabilities,

    -- Assureurs
    case when sector = 'insurance'
        then net_income / nullif(premiums_earned, 0)
    end as net_income_to_premiums
from joined
