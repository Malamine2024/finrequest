-- L'identité comptable doit être respectée pour au moins 90 % des exercices contrôlés
-- (environ 97 % mesurés dans Databricks). Une forte baisse signalerait un problème de données.
select avg(case when passed then 1.0 else 0.0 end) as pass_rate
from {{ ref('stg_balance_sheet_check') }}
having avg(case when passed then 1.0 else 0.0 end) < 0.9
