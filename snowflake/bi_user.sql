-- FinRequest : accès en lecture seule pour Power BI (étape C5).
-- Prérequis : setup.sql et service_user.sql exécutés, puis un premier `dbt build`
-- (qui crée le schéma MARTS).
--
-- Dans Snowsight : collez à la place de <CLE_PUBLIQUE> la clé affichée par
--   python scripts/snowflake_keypair.py --afficher
-- (la même clé que FINREQUEST_SVC), puis tout sélectionner (Ctrl+A) et Ctrl+Entrée.
-- La clé collée ne doit pas revenir dans le dépôt.

USE ROLE ACCOUNTADMIN;

-- 1. Rôle de lecture : il voit les tables d'analyse (MARTS), rien d'autre, et n'écrit nulle part.
CREATE ROLE IF NOT EXISTS FINREQUEST_BI_ROLE;
GRANT USAGE ON WAREHOUSE FINREQUEST_WH TO ROLE FINREQUEST_BI_ROLE;
GRANT USAGE ON DATABASE FINREQUEST TO ROLE FINREQUEST_BI_ROLE;
GRANT USAGE ON SCHEMA FINREQUEST.MARTS TO ROLE FINREQUEST_BI_ROLE;
GRANT SELECT ON ALL TABLES IN SCHEMA FINREQUEST.MARTS TO ROLE FINREQUEST_BI_ROLE;
-- dbt recrée les tables à chaque exécution : les droits « futurs » s'appliquent aux nouvelles.
GRANT SELECT ON FUTURE TABLES IN SCHEMA FINREQUEST.MARTS TO ROLE FINREQUEST_BI_ROLE;
GRANT ROLE FINREQUEST_BI_ROLE TO ROLE SYSADMIN;

-- 2. Utilisateur technique de Power BI : connexion par clé seulement.
CREATE USER IF NOT EXISTS FINREQUEST_BI
  TYPE = SERVICE
  DEFAULT_ROLE = FINREQUEST_BI_ROLE
  DEFAULT_WAREHOUSE = FINREQUEST_WH
  DEFAULT_NAMESPACE = FINREQUEST.MARTS
  COMMENT = 'FinRequest : lecture des marts par Power BI';
GRANT ROLE FINREQUEST_BI_ROLE TO USER FINREQUEST_BI;
ALTER USER FINREQUEST_BI SET RSA_PUBLIC_KEY = '<CLE_PUBLIQUE>';

-- 3. Vérifications (une ligne à la fois) :
-- DESC USER FINREQUEST_BI;                 -- RSA_PUBLIC_KEY_FP = l'empreinte affichée par --afficher
-- SHOW GRANTS TO ROLE FINREQUEST_BI_ROLE;   -- USAGE (entrepôt, base, schéma) et SELECT sur les tables
-- SHOW FUTURE GRANTS IN SCHEMA FINREQUEST.MARTS;
