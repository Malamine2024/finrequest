-- FinRequest : utilisateur technique pour les scripts et dbt (étape C2).
-- Prérequis : setup.sql exécuté, clé créée par scripts/snowflake_keypair.py.
--
-- Dans Snowsight : collez la clé publique affichée par le script à la place de
-- <CLE_PUBLIQUE> (une seule ligne, sans -----BEGIN/END-----), puis tout sélectionner
-- (Ctrl+A) et Ctrl+Entrée. La clé collée ne doit pas revenir dans le dépôt.

USE ROLE ACCOUNTADMIN;

-- TYPE = SERVICE : pas de mot de passe, pas d'accès à Snowsight, connexion par clé seulement.
CREATE USER IF NOT EXISTS FINREQUEST_SVC
  TYPE = SERVICE
  DEFAULT_ROLE = FINREQUEST_ROLE
  DEFAULT_WAREHOUSE = FINREQUEST_WH
  DEFAULT_NAMESPACE = FINREQUEST.RAW
  COMMENT = 'FinRequest : chargement (scripts) et transformations (dbt)';

GRANT ROLE FINREQUEST_ROLE TO USER FINREQUEST_SVC;

ALTER USER FINREQUEST_SVC SET RSA_PUBLIC_KEY = '<CLE_PUBLIQUE>';

-- Vérification : la ligne RSA_PUBLIC_KEY_FP doit égaler l'empreinte affichée par le script.
DESC USER FINREQUEST_SVC;

-- Changer de clé sans coupure : enregistrer la nouvelle dans RSA_PUBLIC_KEY_2,
-- basculer les scripts, puis ALTER USER FINREQUEST_SVC UNSET RSA_PUBLIC_KEY;
