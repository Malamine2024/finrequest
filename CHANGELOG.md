# Historique des mises à jour

Les versions les plus récentes sont en haut. Chaque entrée donne la date, le but, les changements principaux et le ou les commits correspondants (identifiants de l'historique actuel du dépôt).

Les commits de la phase B ne portent un numéro (B8, B9…) qu'à partir de l'agent ; les étapes précédentes sont désignées par leur nom.

## Phase C : Snowflake et dbt

### C5.2 : rapport Power BI et documentation de la phase C (18 décembre 2026)

- `powerbi/` : rapport Power BI au format projet (`finrequest.pbip`, modèle sémantique en TMDL), 3 pages (vue d'ensemble, une entreprise, agent IA), 13 mesures DAX et 2 mesures d'affichage (`Premier exercice`, `Dernier exercice`), export PDF.
- `docs/images/` : captures des 3 pages.
- README : section « Phase C : Snowflake, dbt et Power BI » (chaîne, sécurité, dbt, ce que les tests ont trouvé, rapport, limites), résumé « En bref », tableau d'état, structure et prochaines étapes mis à jour.
- Contrôle de bout en bout : le rapport retrouve les taux de réussite de l'évaluation finale (95 % et 79 %) calculés dans Databricks.

### C5.1 : préparation du rapport Power BI (16 décembre 2026)

- `snowflake/bi_user.sql` : rôle `FINREQUEST_BI_ROLE` et utilisateur `FINREQUEST_BI` en lecture seule sur `MARTS` (droits futurs inclus, car dbt recrée les tables), même clé que `FINREQUEST_SVC`.
- `scripts/snowflake_keypair.py --afficher` : réaffiche la clé publique existante et son empreinte.
- dbt : modèle `dim_fiscal_year`, dimension commune du filtre d'année dans Power BI (2 tests de plus).
- `powerbi/README.md` (connexion par clé, modèle en étoile, 3 pages, enregistrement `.pbip`) et `powerbi/MESURES.md` (13 mesures DAX expliquées).
- `.gitignore` : cache de données de Power BI et fichiers `.pbix`.

### C4.1 : devises et exception AIG 2008 (16 décembre 2026)

Suite au premier `dbt build` sur Snowflake (ERROR=0, 2 avertissements) :

- Unités : `stg_annual_indicators` garde l'unité déclarée (`unit_reported`) et normalise `unit`. Travelers (TRV) a étiqueté deux bénéfices par action `pure` (→ `USD/shares`) ; Chubb (CB), domiciliée en Suisse, a déclaré 6 dividendes en francs suisses (`CHF/shares`, dont deux étiquetés `CHF`). Le test des unités redevient bloquant.
- `mart_company_year` et les ratios : seules les valeurs en dollars entrent dans les colonnes ; les dividendes de Chubb en CHF y restent vides (pas de conversion inventée) et restent visibles dans `fct_annual_indicators`. Nouveau test : aucune valeur en CHF dans `mart_company_year`.
- ROE : l'exception vérifiée d'AIG en 2008 (perte de 99,3 G$, ROE d'environ -120 %) est exclue du test de bornes, qui reste sensible à toute nouvelle anomalie.
- Données d'exemple de la CI : un dividende en CHF et un bénéfice par action `pure`, pour tester ce traitement à chaque push.

### C4 : projet dbt (16 décembre 2026)

- Dossier `dbt/` : 5 vues de staging (`FINREQUEST.STAGING`) et 6 tables d'analyse (`FINREQUEST.MARTS`) : `dim_company`, `dim_indicator`, `fct_annual_indicators`, `mart_company_year` (indicateurs en colonnes), `mart_financial_ratios` (ROE, ROA, fonds propres, croissance, distribution, ratios bancaires et d'assurance), `mart_agent_evaluation` (taux de réussite par évaluation, modèle et catégorie).
- 35 tests de données : clés uniques, valeurs permises, liens entre tables, 30 entreprises, identité comptable, évaluation finale complète, ratios dans des bornes plausibles (avertissement) ; deux tests génériques maison (`unique_combination`, `between`), sans paquet externe.
- Macro `generate_schema_name` : schémas nommés exactement STAGING et MARTS.
- Scripts : `dbt_profile.py` (profil dbt créé depuis `connections.toml`), `dbt_run.py` (lance dbt en demandant la phrase de passe de la clé).
- CI : nouveau job `dbt`, qui exécute tout le projet sur une base DuckDB d'exemple (`dbt/ci/donnees_exemple.py`), sans Snowflake ni secret.
- `pyproject.toml` : groupe facultatif `[dbt]` (dbt 1.12, version stable fixée). 170 tests pytest.

### C1 à C3 : Snowflake, connexion par clé, chargement (16 décembre 2026)

- `snowflake/setup.sql` : moniteur de ressources (20 crédits par mois), entrepôt X-Small arrêté après 60 s, base `FINREQUEST`, schéma `RAW`, rôle `FINREQUEST_ROLE`.
- `snowflake/service_user.sql` : utilisateur technique `FINREQUEST_SVC` (type SERVICE, sans mot de passe), connexion par paire de clés.
- `src/finrequest/snowflake_io.py` : création de la paire de clés (PKCS#8 chiffrée), lecture et vérification de `~/.snowflake/connections.toml`, connexion, préparation et chargement des tables.
- Scripts : `snowflake_keypair.py` (clés et modèle de connexion), `snowflake_check.py` (test de connexion), `load_snowflake.py` (sauvegarde Parquet → `FINREQUEST.RAW`, comptes vérifiés).
- `pyproject.toml` : groupe facultatif `[snowflake]` ; `cryptography` dans `[dev]` pour les tests. `.gitignore` : clés et `connections.toml`.
- 29 tests sans connexion (`tests/test_snowflake_io.py`) : 169 tests au total.

## M2 : README à jour, dossier `config/` supprimé (12 décembre 2026)

- README : introduction qui décrit le projet tel qu'il est, badge CI, résumé « En bref » (données, texte, agent, tests), tableau d'état de la phase B, schéma de la phase B, structure complétée (`citations.py`, `evaluation.py`, scripts), démarrage de la phase B (notebooks 04 à 07), prochaines étapes selon la feuille de route.
- Suppression du dossier `config/` à la racine : ancienne copie de `companies.yml` et `indicators.yml`, différente des fichiers réellement utilisés (`src/finrequest/data/`) et lue par aucun code.

## M1 : maintenance (12 décembre 2026)

Petites corrections, sans changement du code du paquet ni des tests (140 tests).

- CI : `actions/checkout@v7` et `actions/setup-python@v7` (au lieu de v4 et v5).
- `.gitattributes` : fins de ligne LF dans le dépôt, quel que soit le système (supprime les avertissements LF/CRLF sous Windows).
- Notebooks 01 à 04 : deuxième ligne d'installation avec `--force-reinstall --no-deps`, comme dans les notebooks 06 et 07, pour que la dernière version du code poussée sur GitHub soit toujours installée.
- Ajout de ce fichier.

## Phase B : RAG et agent sur le texte des rapports 10-K

### Résultats dans le README (11 décembre 2026) : `daacc2a`

Section « Évaluation de l'agent » : GPT-OSS 120B réussit 60 réponses sur 63 (95 %), Llama 3.3 70B 50 sur 63 (79 %) ; temps moyen 7 s contre 17 s. Méthode et limites.

### B14 : version finale de l'évaluation (11 décembre 2026) : `07750b8`

Faits attendus revus, refus reconnus, règle de réussite testée. Mode `renoter` : recalcul des mesures à partir des réponses enregistrées, sans réinterroger les modèles. Exécution parallèle (environ 10 minutes) avec nouvelles tentatives sur 503 et 429.

### B13.1 (11 décembre 2026) : `b662425`

Citations placées après une conclusion, citations de variation, question q06 vérifiée sur le texte, reprise après une erreur 503.

### B13 : chiffres au code, texte aux juges (11 décembre 2026) : `1b0369f`

Les chiffres sont vérifiés par le code, le texte par les juges LLM. Montants répétés et citations de variation reconnus.

### B12 : évaluation corrigée (11 décembre 2026) : `3d3109f`

Arrondis, question q16, faits essentiels, refus, juge d'ancrage (`Guidelines`, affiché mais hors réussite).

### B11.2 (11 décembre 2026) : `a042c74`

Notebook 07 : affichage correct quand un tableau est vide (aucun échec, rien à vérifier).

### B11.1 (11 décembre 2026) : `d269b20`

Montants écrits à la française (« 6,3 milliards », « 6,3 G$ »), variations calculées, apostrophes typographiques.

### B11 : évaluation de l'agent (10 décembre 2026) : `57093a3`

Notebook 07, `evaluation.py` et `eval_questions.yml` : 21 questions en 7 catégories, posées 3 fois à chaque modèle. Valeurs attendues lues dans la table gold. Résultats dans la table `finrequest_gold.agent_evaluation` et une expérience MLflow.

### B10.1 (8 décembre 2026) : `255618b`

Les questions de risque de marché cherchent aussi dans `mdna` (les banques y placent leur « Market Risk Management »). Une recherche vide renvoie un conseil et ne compte pas. Citations en début de ligne, pertes écrites en valeur absolue.

### B10 : GPT-OSS 120B par défaut (8 décembre 2026) : `e0deddb`

Modèle par défaut `databricks-gpt-oss-120b` (Llama 3.3 70B inventait des « citations-calculs »). Une deuxième recherche est demandée si le modèle veut répondre après une seule ; une recherche identique est refusée. Vérification des citations élargie (crochets `【 】`, citations regroupées).

### B9.1 et B9.2 (8 décembre 2026) : `d5941ba`, `0e12ba5`

Clés des indicateurs écrites en texte, pour des traces MLflow lisibles.

### B9 : vérification des citations (8 décembre 2026) : `0bd289c`

`citations.py` : chaque citation `[XBRL:JPM:net_income:2024]` est comparée à la table gold, chaque `[S3]` aux passages retrouvés. Comparaison Llama / GPT-OSS dans le notebook 06.

### B8 : consignes de l'agent (8 décembre 2026) : `d780694`

6 passages par recherche, consignes en étapes, vérification des valeurs citées.

### Étape 4 : agent (8 décembre 2026) : `13cc4c2`

`agent.py` et notebook 06 : un LLM avec deux outils, `get_indicators` (table gold) et `search_filings` (index des 10-K, filtres ticker / année / section).

### Étape 3 : index vectoriel (7 décembre 2026) : `62f4301`

Notebook 05 : point de terminaison Vector Search `finrequest-vs` et index Delta Sync `finrequest_gold.filing_chunks_index` (embeddings `databricks-gte-large-en`, recherche hybride).

### Étape 2 : sections et passages (5 au 7 décembre 2026) : `08b72a7`, `f5028a5`, `a90cba9`, `0f022d6`

`sections.py` et notebook 04 : texte des 10-K découpé en sections (business, risk_factors, mdna, market_risk, financial_statements, other) puis en passages d'environ 4 000 caractères (table `finrequest_silver.filing_chunks`, 21 659 passages). Corrections : repli par titre pour les banques sans plan « Item », occurrence la plus longue d'une section, renvois courts ignorés, « Selected Financial Data », en-têtes de page répétés (Aflac, AIG).

### Étape 1 : téléchargement des 10-K (5 décembre 2026) : `b6fbd80`

`filings.py` et `scripts/ingest_filings_local.py` : 3 derniers 10-K de chaque entreprise et, s'il existe, le rapport annuel joint en annexe EX-13 (90 rapports, 102 documents).

## Phase A : chiffres XBRL de la SEC (médaillon bronze / silver / gold)

### Couche gold : un concept par série (5 décembre 2026) : `b05e1a4`

Un seul concept XBRL par série d'une entreprise, trésorerie au sens large.

### Couche gold : vraisemblance et limites (5 décembre 2026) : `2f5df10`

Contrôle de vraisemblance (`plausibility_flags`), noms officiels des entreprises, limites documentées dans le README.

### Couche gold : exercices, couverture, identité comptable (4 décembre 2026) : `69ad723`, `e0f9c11`

Exercices voisins, couverture des indicateurs par secteur, identité comptable actif = passif + capitaux propres. Contrôles de qualité silver complétés.

### CIK dans la configuration (4 décembre 2026) : `3971c0e`

Le CIK peut être indiqué dans `companies.yml` quand la recherche par ticker échoue (BK).

### Installation du paquet dans les notebooks (4 décembre 2026) : `932c1da`, `d60943e`, `8e81010`

Les notebooks installent le paquet depuis GitHub ; la configuration (`companies.yml`, `indicators.yml`) est livrée avec le paquet dans `src/finrequest/data`.

### Version initiale (4 décembre 2026) : `3bfcbea`

Pipeline XBRL bronze, silver et gold sur Databricks pour 30 banques et assureurs américains et 16 indicateurs. Client SEC, job décrit en code (`databricks.yml`), CI GitHub Actions (ruff et pytest).
