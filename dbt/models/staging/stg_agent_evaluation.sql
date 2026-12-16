-- Réponses évaluées. Les mesures oui / non arrivent en nombres (1, 0 ou vide) :
-- vide veut dire « mesure sans objet pour cette question ». La réponse complète du
-- modèle et son contexte (resultat_json) restent dans RAW.
select
    cast(evaluation_id as varchar)        as evaluation_id,
    cast(modele as varchar)               as modele,
    cast(question_id as varchar)          as question_id,
    cast(categorie as varchar)            as categorie,
    cast(repetition as integer)           as repetition,
    cast(question as varchar)             as question,
    cast(secondes as double)              as secondes,
    nullif(trim(cast(erreur as varchar)), '') is not null as en_erreur,
    coalesce(cast(reussite as double), 0) = 1 as reussite,
    cast(fiable as double)                as fiable,
    cast(valeurs_ok as double)            as valeurs_ok,
    cast(montants_ok as double)           as montants_ok,
    cast(pourcentages_faux as double)     as pourcentages_faux,
    cast(refus_ok as double)              as refus_ok,
    cast(refus_a_tort as double)          as refus_a_tort,
    cast(langue_ok as double)             as langue_ok,
    cast(annee_precisee as double)        as annee_precisee,
    cast(juge_exactitude as double)       as juge_exactitude,
    cast(juge_ancrage as double)          as juge_ancrage,
    cast(recherches as integer)           as recherches,
    cast(relance as double)               as relance
from {{ source('raw', 'agent_evaluation') }}
