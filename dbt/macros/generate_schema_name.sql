{#
  Par défaut, dbt préfixe les schémas personnalisés par celui de la cible (STAGING_MARTS…).
  Ici, le nom configuré est utilisé tel quel : FINREQUEST.STAGING et FINREQUEST.MARTS.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema | trim }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
