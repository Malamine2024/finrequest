-- Le périmètre du projet est de 30 entreprises : échoue s'il en manque ou s'il y en a en trop.
select count(*) as companies
from {{ ref('dim_company') }}
having count(*) <> 30
