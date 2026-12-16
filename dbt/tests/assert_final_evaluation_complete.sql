-- Il doit exister une évaluation finale, avec 63 réponses par modèle.
with final as (
    select modele, sum(reponses) as reponses
    from {{ ref('mart_agent_evaluation') }}
    where is_final_evaluation
    group by modele
)
select 'aucune évaluation finale' as probleme
where not exists (select 1 from final)
union all
select 'réponses manquantes : ' || modele
from final
where reponses <> 63
