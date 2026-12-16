{{ config(severity='warn') }}
-- Le README annonce 60 réussites sur 63 pour GPT-OSS et 50 sur 63 pour Llama.
-- Avertissement si dbt ne retrouve pas ces chiffres à partir des données chargées.
with final as (
    select
        case when lower(modele) like '%gpt-oss%' then 'gpt-oss'
             when lower(modele) like '%llama%' then 'llama' end as famille,
        sum(reussites) as reussites
    from {{ ref('mart_agent_evaluation') }}
    where is_final_evaluation
    group by 1
)
select famille, reussites
from final
where (famille = 'gpt-oss' and reussites <> 60)
   or (famille = 'llama' and reussites <> 50)
