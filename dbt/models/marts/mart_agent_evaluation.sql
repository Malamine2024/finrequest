-- Taux de réussite de l'agent par évaluation, modèle et catégorie de question.
-- L'évaluation « finale » est la plus récente des évaluations complètes (126 réponses :
-- 21 questions x 3 répétitions x 2 modèles), la même règle de « dernière évaluation »
-- que le notebook 07.

with answers as (
    select * from {{ ref('stg_agent_evaluation') }}
),

complete_evaluations as (
    select evaluation_id
    from answers
    group by evaluation_id
    having count(*) = 126 and count(distinct modele) = 2
),

final_evaluation as (
    select max(evaluation_id) as evaluation_id from complete_evaluations
)

select
    a.evaluation_id,
    a.evaluation_id = f.evaluation_id               as is_final_evaluation,
    a.modele,
    a.categorie,
    count(*)                                        as reponses,
    sum(case when a.reussite then 1 else 0 end)     as reussites,
    avg(case when a.reussite then 1.0 else 0.0 end) as taux_reussite,
    sum(case when a.en_erreur then 1 else 0 end)    as erreurs,
    avg(a.secondes)                                 as secondes_moyennes,
    avg(a.juge_exactitude)                          as juge_exactitude_moyen
from answers as a
cross join final_evaluation as f
group by a.evaluation_id, f.evaluation_id, a.modele, a.categorie
