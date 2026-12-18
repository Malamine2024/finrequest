# FinRequest

[![CI](https://github.com/Malamine2024/finrequest/actions/workflows/ci.yml/badge.svg)](https://github.com/Malamine2024/finrequest/actions/workflows/ci.yml)

Plateforme de données financières, prolongement de mon projet FinRAG. Elle rassemble les chiffres officiels (XBRL) que 30 banques et assureurs américains déclarent à la SEC, dans une architecture médaillon bronze / silver / gold sur Databricks. Un agent LLM répond ensuite aux questions sur ces entreprises en combinant ces chiffres et le texte de leurs rapports annuels 10-K, et chaque citation de sa réponse est vérifiée par le code. Les résultats sont enfin chargés dans un entrepôt Snowflake, modélisés et testés avec dbt, puis présentés dans un rapport Power BI.

**En bref**

- **Données** : 30 entreprises, 16 indicateurs, exercices 2006 à 2025, 7 088 valeurs annuelles dans la couche gold ; identité comptable respectée à 1 % près pour environ 97 % des exercices.
- **Texte** : 90 rapports 10-K (2023 à 2025), découpés en 21 659 passages indexés pour la recherche hybride (sens et mots-clés).
- **Agent** : GPT-OSS 120B réussit **60 réponses sur 63 (95 %)** à l'évaluation, contre 50 sur 63 (79 %) pour Llama 3.3 70B ; chiffres vérifiés par le code, texte par des juges LLM ([détail](#évaluation-de-lagent-étape-5-notebook-07)).
- **Analyse** : entrepôt Snowflake (connexion par paire de clés, accès en lecture seule pour la BI), 12 modèles dbt et 38 tests de données, rapport Power BI de 3 pages ([détail et captures](#phase-c--snowflake-dbt-et-power-bi)).
- **Qualité du code** : 170 tests pytest et l'analyse ruff, plus l'exécution complète du projet dbt sur une base DuckDB d'exemple, lancés par GitHub Actions à chaque push ; historique des versions dans [`CHANGELOG.md`](CHANGELOG.md).

| Couche | Outil | État |
|---|---|---|
| Ingestion | Databricks (puis Azure Data Factory) | ✅ phase A |
| Bronze → silver | Databricks, Delta Lake, Unity Catalog | ✅ phase A |
| Gold : indicateurs annuels | Databricks | ✅ phase A |
| Texte des 10-K : passages par section | Databricks | ✅ phase B |
| Recherche dans les 10-K (RAG) | Databricks Vector Search | ✅ phase B |
| Agent et évaluation | LLM servis par Databricks, MLflow | ✅ phase B |
| Comparaison PDF / XBRL | Databricks, LLM de FinRAG | à venir |
| Entrepôt | Snowflake + dbt | ✅ phase C |
| Tableau de bord | Power BI | ✅ phase C |
| Automatisation | Databricks Asset Bundles, GitHub Actions, Terraform | ✅ job en code (phase A) et CI (pytest, ruff, dbt) ; Terraform à venir |

## Architecture médaillon

```
SEC EDGAR (API companyfacts)
   │  01_bronze_ingest_xbrl  — JSON brut, un fichier par entreprise et par date
   ▼
/Volumes/<catalogue>/finrequest_bronze/raw/xbrl/cik=…/ingest_date=…/companyfacts.json
   │  02_silver_xbrl_facts   — aplatissement, déduplication, contrôles de qualité
   ▼
<catalogue>.finrequest_silver.xbrl_facts        (une ligne par fait financier)
<catalogue>.finrequest_silver.quality_checks    (résultat de chaque contrôle, à chaque exécution)
   │  03_gold_indicators     — une ligne par entreprise, exercice et indicateur
   ▼
<catalogue>.finrequest_gold.annual_indicators   (la table que liront Snowflake, dbt et Power BI)
<catalogue>.finrequest_gold.indicator_coverage  (part des exercices qui ont chaque indicateur)
<catalogue>.finrequest_gold.balance_sheet_check (actif = passif + capitaux propres, à 1 % près)
<catalogue>.finrequest_gold.plausibility_flags  (variations invraisemblables, changements de concept)
```

Phase B, le texte des rapports annuels :

```
SEC EDGAR (rapports 10-K et annexes EX-13)
   │  scripts/ingest_filings_local.py  — téléchargement depuis votre ordinateur
   ▼
/Volumes/<catalogue>/finrequest_bronze/raw/filings/cik=…/accession=…/  (HTML tel que reçu)
   │  04_silver_filing_chunks  — texte, sections (Item 1, 1A, 7…), passages d'environ 4 000 caractères
   ▼
<catalogue>.finrequest_silver.filing_chunks     (une ligne par passage)
   │  05_gold_vector_index     — embeddings databricks-gte-large-en, index Delta Sync
   ▼
<catalogue>.finrequest_gold.filing_chunks_index (point de terminaison Vector Search finrequest-vs)
   │  06_agent                 — LLM + outils get_indicators (gold) et search_filings (index)
   │  07_evaluation            — 21 questions, mesures du code et juges MLflow
   ▼
<catalogue>.finrequest_gold.agent_evaluation    (une ligne par réponse, avec son contexte)
```

**Déduplication.** Un même chiffre est redéclaré d'un dépôt à l'autre (l'actif 2022 réapparaît dans le 10-K 2023 comme comparatif). La couche silver garde la déclaration la plus récente de chaque période, ce qui intègre les retraitements.

**Qualité.** Chaque exécution consigne ses contrôles (valeurs manquantes, dates incohérentes, doublons, actif négatif…). Un contrôle bloquant en échec arrête le pipeline avant d'écrire la table.

**Couche gold.** Les entreprises n'emploient pas toutes le même concept XBRL pour un même indicateur : une banque déclare `Revenues`, une autre `RevenuesNetOfInterestExpense`. Pour chaque entreprise et chaque exercice, la couche gold prend le premier concept disponible dans l'ordre de `src/finrequest/data/indicators.yml` et garde la trace du concept retenu. Les exercices sont repérés par les faits d'une durée d'environ un an ; les valeurs trimestrielles sont écartées. Deux contrôles aident à ajuster la configuration : la **couverture** de chaque indicateur, et l'**identité comptable** actif = passif + capitaux propres.

## Structure

```
src/finrequest/
  data/        entreprises suivies (30 banques et assureurs) et indicateurs → concepts XBRL
  edgar.py     client SEC : User-Agent obligatoire, limite de débit, nouvelles tentatives
  ingest.py    ingestion bronze, journal par entreprise
  flatten.py   JSON companyfacts → lignes tabulaires
  quality.py   déduplication et contrôles de qualité
  gold.py      indicateurs annuels, couverture, identité comptable
  filings.py   téléchargement des rapports 10-K (texte) et de leur annexe EX-13
  sections.py  texte des 10-K : extraction, sections (Item 1, 1A, 7…), passages
  agent.py     agent : LLM + outils (indicateurs gold, recherche dans les 10-K)
  citations.py vérification des citations de l'agent ([XBRL:…] et [S…])
  evaluation.py mesures de l'évaluation (questions dans data/eval_questions.yml)
notebooks/     notebooks Databricks (format source .py), 00 à 07
databricks.yml job du pipeline décrit en code (Databricks Asset Bundle, phase A)
scripts/       téléchargement depuis votre ordinateur : chiffres XBRL (ingest_local.py)
               et rapports 10-K (ingest_filings_local.py)
  snowflake_io.py  phase C : clés, connexion et chargement Snowflake
tests/         tests pytest, lancés par GitHub Actions à chaque push
snowflake/     scripts SQL : entrepôt, rôles, utilisateurs techniques (phase C)
dbt/           projet dbt : staging, marts, tests ; ci/ pour l'exécution sur DuckDB
powerbi/       rapport Power BI (projet .pbip), export PDF, guide et mesures DAX
docs/images/   captures du rapport
CHANGELOG.md   historique des mises à jour (phases A, B, C, maintenance)
```

## Démarrage

### 1. En local

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows ; sous macOS/Linux : source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

### 2. Sur GitHub

Créez un dépôt `finrequest`, poussez le code : l'onglet **Actions** lance `ruff` et `pytest` à chaque push.

### 3. Sur Databricks Free Edition

1. **Workspace → Create → Git folder**, puis collez l'URL du dépôt GitHub.
   Les notebooks installent le code de `src/` comme un paquet Python, directement depuis GitHub (`%pip install` de la branche `main`). Une modification du code doit donc être poussée sur GitHub avant d'être visible dans Databricks ; la configuration (`src/finrequest/data/`) est livrée avec le paquet. Les notebooks ne lisent ainsi aucun fichier du Git folder, dont la lecture s'est révélée peu fiable sur le calcul serverless.
2. Ouvrez `notebooks/00_setup` et exécutez-le : il crée les schémas `finrequest_bronze`, `finrequest_silver`, `finrequest_gold` et le volume `raw`.
3. Ouvrez `notebooks/01_bronze_ingest_xbrl`, renseignez le widget **User-Agent** (« Prénom Nom courriel@exemple.com », exigé par la SEC). Commencez avec `limit = 3`, puis videz-le pour les 30 entreprises.
4. Exécutez `notebooks/02_silver_xbrl_facts`, puis `notebooks/03_gold_indicators`.

**Si l'étape 3 échoue faute d'accès à data.sec.gov** depuis Databricks :

```bash
python scripts/ingest_local.py --user-agent "Prénom Nom courriel@exemple.com"
```

puis téléversez dans le volume `finrequest_bronze/raw` (Catalog Explorer → volume → **Upload to this volume**) le dossier `data/bronze/xbrl` et le fichier `data/bronze/ingestion_log.json`, qui donne le symbole et le secteur de chaque entreprise. Passez ensuite à l'étape 4.

### 4. Orchestration

Le job est décrit en code dans `databricks.yml` : `setup` → `bronze` → `silver` → `gold`, avec un déclenchement hebdomadaire, en pause au départ. Installez la [CLI Databricks](https://docs.databricks.com/aws/en/dev-tools/cli/install), puis :

```bash
databricks auth login --host https://<votre-espace>.cloud.databricks.com
databricks bundle deploy -t dev --var="sec_user_agent=Prénom Nom courriel@exemple.com"
databricks bundle run finrequest_xbrl_pipeline -t dev
```

Si l'ingestion se fait depuis votre ordinateur, ajoutez `--var="ingest_on_databricks=false"` : le job saute alors l'étape bronze et traite les fichiers téléversés.

Le job couvre la phase A (notebooks 00 à 03). Les notebooks 04 à 07 de la phase B se lancent pour l'instant à la main.

### 5. Phase B : RAG, agent et évaluation

Prérequis : la phase A (table `finrequest_gold.annual_indicators`).

1. Téléchargez les rapports 10-K depuis votre ordinateur (le calcul serverless n'a pas accès à sec.gov), puis envoyez-les dans le volume :

   ```bash
   python scripts/ingest_filings_local.py --user-agent "Prénom Nom courriel@exemple.com"
   databricks fs cp -r data/bronze/filings dbfs:/Volumes/workspace/finrequest_bronze/raw/filings --overwrite
   ```

2. `notebooks/04_silver_filing_chunks` : découpe les rapports en passages.
3. `notebooks/05_gold_vector_index` : crée le point de terminaison `finrequest-vs` et l'index. Le premier calcul des vecteurs a pris environ 5 h 30 sur le compte d'essai (voir plus bas). **Le point de terminaison est facturé à l'heure tant qu'il existe** : la dernière cellule le supprime (`SUPPRIMER = True`).
4. `notebooks/06_agent` : pose des questions à l'agent et affiche la vérification des citations.
5. `notebooks/07_evaluation` : évalue l'agent (par défaut un premier essai de 3 questions ; toutes les questions, 3 répétitions et les deux modèles pour l'évaluation complète, environ 10 minutes).

La phase B a été construite sur un compte d'essai Databricks. La Free Edition permet un seul point de terminaison de recherche vectorielle (un index Delta Sync, comme ici) ; la disponibilité des modèles (`databricks-gpt-oss-120b`, `databricks-gte-large-en`) et les quotas de calcul restent à vérifier.

## Choix de méthode et limites connues

**Sources retenues : les rapports financiers périodiques.** La couche silver ne garde que les faits issus des 10-K, 10-Q, 20-F et 40-F, et de leurs amendements. D'autres dépôts étiquettent aussi des chiffres, parfois différemment : depuis 2023, la circulaire de procurations (DEF 14A) reprend le résultat net dans son tableau « rémunération et performance ». Schwab l'y a étiqueté en millions au lieu de dollars (5 067 M$ devenus 5,067 M$) ; comme ce dépôt était le plus récent, la déduplication le retenait. L'audit du correctif, fait avec le voyage dans le temps de Delta Lake (`VERSION AS OF`), a montré une soixantaine de valeurs corrigées sur environ 7 200, dont plusieurs invisibles à l'œil (MetLife, Allstate, Principal).

**Chiffres tels que publiés dans les rapports annuels, retraitements compris.** Pour chaque chiffre, la déclaration la plus récente d'un rapport périodique l'emporte. Un retraitement publié dans un 10-K ultérieur est donc intégré (ex. la norme comptable LDTI des assureurs, appliquée rétroactivement en 2023 : résultat 2022 de MetLife de 2,35 G$ publié, 5,28 G$ retraité). En revanche, les retraitements publiés seulement en 8-K (après la vente d'une division, par exemple) sont écartés : une série peut donc mélanger des chiffres d'avant et d'après une réorganisation.

**Une définition par série.** Un indicateur peut être porté par plusieurs concepts XBRL, et une entreprise peut en changer d'une année à l'autre. Choisir le meilleur concept année par année mélangeait des définitions dans une même série (trésorerie de JPMorgan : 27,8 G$ d'encaisse en 2014, puis 361,7 G$ de trésorerie au sens large en 2015). La couche gold retient donc un concept de série par entreprise et par indicateur : celui qui couvre le plus d'exercices, le plus préféré à égalité. Un exercice où il manque prend le meilleur concept disponible, marqué `concept_fallback`. `concept_used` garde la trace du concept retenu ; pour les banques, la trésorerie s'entend au sens large, et l'encaisse seule (`CashAndDueFromBanks`) est exclue. `ProfitLoss` (PNC, Truist) inclut la part des minoritaires, contrairement à `NetIncomeLoss`. Les changements de concept restants sont signalés dans `plausibility_flags`, avec les variations de plus d'un ordre de grandeur d'une année à l'autre. Ces dernières sont presque toutes réelles (Citigroup 2008-2009, AIG 2018, Morgan Stanley 2012, dividendes coupés en 2009) : le contrôle indique où regarder, il ne tranche pas.

**Identité comptable.** Actif = passif + capitaux propres temporaires + capitaux propres totaux est respectée à 1 % près pour environ 97 % des exercices. Les écarts restants touchent surtout des assureurs : activités destinées à être vendues (Allstate 2020), et actif et passif d'un même exercice issus de rapports différents après un retraitement, car la déduplication se fait concept par concept.

**Couverture.** Les indicateurs sectoriels ne sont mesurés que sur leur secteur. L'actif et le passif manquent pour l'exercice le plus ancien de chaque entreprise : un 10-K présente trois ans de résultats, mais deux ans de bilan.

**Hors périmètre.** Les ventilations (par secteur d'activité, par région) ne sont pas dans l'API `companyfacts` ; les concepts propres à une entreprise (extensions de taxonomie) sont ignorés ; les émetteurs canadiens (40-F en IFRS) ne sont pas encore traités.

## Phase B : RAG sur les 10-K, choix et limites

**Index vectoriel (notebook 05).** Index Delta Sync de Databricks Vector Search sur `finrequest_silver.filing_chunks`, embeddings gérés `databricks-gte-large-en` (8 192 tokens : les passages d'environ 1 000 tokens ne sont pas tronqués ; `bge-large-en` est limité à 512). Synchronisation à la demande (TRIGGERED), par le flux de modifications de la table.

**Durée du premier calcul.** Les 21 659 passages ont demandé environ 5 h 30 : le modèle d'embeddings facturé au token a un débit plafonné (paquets de 200 passages toutes les 2 à 4 minutes sur le compte d'essai). Les synchronisations suivantes ne traitent que les passages modifiés, à condition que le notebook 04 ne réécrive pas toute la table : il fait aujourd'hui un `overwrite`, à remplacer par un `MERGE` avant d'automatiser le job.

**Qualité de la recherche (tests sur JPM 2024).** Une question posée telle quelle (« why did net income change ») ramène des passages hors sujet ; reformulée dans le vocabulaire des 10-K (« net income increased… driven by… »), elle ramène les cinq bons passages en mode HYBRID. L'agent reformule donc ses recherches. En HYBRID, les tableaux aplatis, riches en mots-clés, peuvent passer devant le texte explicatif. Sans filtre d'année, les facteurs de risque, recopiés d'un rapport à l'autre, reviennent en double.

**Pas de reclasseur.** Le reclasseur intégré à Vector Search n'est pas activé sur le compte d'essai. `BAAI/bge-reranker-base`, testé dans le notebook, a dégradé l'ordre : il ne lit que 512 tokens par passage et connaît mal la finance.

**Chiffres : la couche gold, pas le texte.** Un passage peut citer le résultat d'un segment (« Net income was $10.6 billion » : segment Corporate de JPM, pour 58,5 G$ au niveau de la banque). L'agent prend donc les chiffres dans `annual_indicators` et le texte pour les explications.

**Agent (notebook 06).** Un LLM servi par Databricks (Llama 3.3 70B au départ, GPT-OSS 120B depuis B10) avec deux outils : `get_indicators` (couche gold) et `search_filings` (index, mode HYBRID). Premiers essais : laissé libre du nombre de passages, le LLM n'en demandait qu'un ; il prenait des chiffres dans le texte au lieu de la couche gold ; il a inventé un ticker (« RFB ») malgré la liste des valeurs permises, que l'API n'impose pas. Corrections : 6 passages fixés par le code ; consignes en étapes (chiffres d'abord, puis au moins deux recherches) ; tickers, indicateurs et sections vérifiés par le code, une valeur inconnue étant renvoyée au LLM avec la liste des valeurs permises.

**Vérification des citations (`citations.py`).** Les consignes ne suffisent pas : Llama 3.3 a écrit « [XBRL] » sur des chiffres lus dans un passage, dont deux indicateurs absents de la couche gold. Les chiffres se citent donc `[XBRL:JPM:net_income:2024]`, et le code vérifie après coup que la valeur a bien été reçue de `get_indicators` et que le montant écrit à côté en est l'arrondi correct ; les étiquettes de passages (`[S1, S4]`, `[S1-S6]`…) doivent correspondre à des passages reçus. Le rapport « Réponse fiable : oui / NON » s'affiche sous chaque réponse. `get_indicators` renvoie désormais tous les indicateurs des entreprises et années demandées.

**Choix du modèle et règles imposées par le code (B10).** Comparaison sur 5 questions : Llama 3.3 70B « calculait » des montants absents de `get_indicators` en enchaînant des citations (`$91.8 billion [XBRL:…total_liabilities…] - [XBRL:…total_equity…]`), à chaque exécution ; GPT-OSS 120B donnait des chiffres justes, avec des défauts de forme seulement (citations `【S1】`, `"tickers": "JPM"` au lieu d'une liste). GPT-OSS devient le modèle par défaut. Aucun des deux ne faisait plus d'une recherche malgré la consigne : s'il veut répondre après une seule recherche, le code demande une deuxième recherche sous un autre angle (une seule relance) ; une recherche identique (mêmes mots, mêmes filtres) est refusée. La vérification lit les crochets `【 】`, accepte les citations regroupées en fin de phrase si leur valeur figure, correctement arrondie, dans la phrase, et signale les citations utilisées dans un calcul (statut « calcul »). Limites : les montants tirés des passages ne sont pas vérifiés ; une citation placée sur le mauvais montant d'une phrase est acceptée si sa valeur figure ailleurs dans la phrase.

**Section `market_risk` presque vide (B10.1).** En 2024, elle ne compte que 43 passages, chez 8 entreprises sur 30 : la plupart des banques renvoient la partie 7A du 10-K à la section « Market Risk Management » de leur MD&A, dont le texte est donc classé `mdna`. La consigne et la relance orientent désormais les questions de risque de taux vers `risk_factors` et `mdna`. Une recherche sans résultat renvoie au LLM un conseil (autres mots, section `mdna` ou aucune section) au lieu d'une liste vide, et ne compte pas comme une recherche faite. La vérification rattache aussi les citations placées en début de ligne à la phrase précédente, et accepte une perte écrite en valeur absolue (« a loss of $0.19 billion ») si elle est marquée comme telle (« loss », signe moins ou parenthèse).

## Évaluation de l'agent (étape 5, notebook 07)

### Résultats (évaluation finale du 11 décembre 2026)

21 questions × 3 répétitions par modèle, soit 63 réponses chacun. Une réponse **réussit** si aucune mesure applicable n'échoue (règle `is_success`).

| Catégorie | Questions | GPT-OSS 120B | Llama 3.3 70B |
|---|---|---|---|
| Chiffres (dont une en français) | 5 | 15/15 | 12/15 |
| Variations et leurs causes | 3 | 8/9 | 3/9 |
| Risques | 3 | 9/9 | 6/9 |
| Événements | 2 | 4/6 | 5/6 |
| Comparaisons | 3 | 9/9 | 9/9 |
| Hors périmètre (RBC, Tesla, 2030) | 3 | 9/9 | 9/9 |
| Cas limites (année sans texte 10-K, question sans année) | 2 | 6/6 | 6/6 |
| **Total** | **21** | **60/63 (95 %)** | **50/63 (79 %)** |
| Temps de réponse moyen (évaluation séquentielle) | | 7 s | 17 s |

**GPT-OSS 120B est le modèle retenu.** Ses trois échecs : une citation XBRL du chiffre d'affaires total placée à côté des revenus hors intérêts et des charges ; un pourcentage attribué au mauvais passage ; et un cas limite, un total juste (6,0 G$) que le modèle a calculé en additionnant les ventes listées dans un passage, et qui n'y figure donc pas tel quel. Les 13 échecs de Llama sont tous de vraies erreurs :

- **« 6,299 milliards de dollars »** pour un résultat net de 6,3 G$ (mille fois trop), à chaque répétition ;
- **des citations XBRL inventées** : un chiffre lu dans un passage (la provision de Capital One), cité comme une valeur de la table gold, qui ne la contient pas ;
- **des chiffres 2023 inventés** pour JPMorgan (charges « 87,5 G$ » au lieu de 87,2) et des montants attribués au mauvais passage ;
- **un plafond d'actifs de Wells Fargo chiffré de mémoire** (« $1.7 trillion »), absent du passage cité ;
- des réponses incomplètes (Bank of America, AIG).

Détail : expérience MLflow `finrequest_evaluation` et table `finrequest_gold.agent_evaluation` (une ligne par réponse, avec la réponse complète et son contexte).

### Méthode

**Jeu de questions** (`src/finrequest/data/eval_questions.yml`) : 21 questions en 7 catégories. Les valeurs chiffrées attendues ne sont pas écrites à la main : elles sont lues dans la table gold au moment de l'évaluation, et le notebook s'arrête si l'une d'elles manque. Les faits attendus sur le texte sont vérifiés dans les passages indexés avant l'évaluation.

**Principe : les chiffres sont vérifiés par le code, le texte par les juges.**

- **Mesures du code** (`src/finrequest/evaluation.py`) : citations XBRL exactes (valeur reçue, arrondi correct), valeurs gold attendues présentes dans la réponse, montants suivis de `[S…]` présents dans le passage cité (tableaux « en millions » compris), pourcentages conformes à la variation réelle des deux valeurs citées, refus hors périmètre (et absence de refus à tort), langue, année précisée.
- **Juges MLflow** : `Correctness` compare la réponse à des faits attendus **en mots** (« Chubb had higher net income than Travelers ») ; un juge `Guidelines` « ancrage » vérifie que les affirmations suivies de `[S…]` sont appuyées par ces passages. Il est affiché, mais n'entre pas dans la réussite.

Les deux se complètent : le code a détecté les « 6,299 milliards » que le juge `Correctness` jugeait corrects ; les juges ont détecté des réponses incomplètes que le code ne peut pas voir.

**Exécution** : questions traitées en parallèle (environ 10 minutes pour 126 réponses), nouvelles tentatives sur les indisponibilités passagères du service (503, 429). Chaque réponse est enregistrée avec tout son contexte (outils, valeurs et passages reçus) : le mode `renoter` recalcule les mesures sans réinterroger les modèles.

### Comment la mesure a été mise au point

Cinq évaluations complètes (B11 à B14). Après chacune, chaque échec a été relu : **seules les fausses alertes constatées sur des réponses justes ont été corrigées, les vraies erreurs sont restées comptées**. Les fausses alertes venaient :

- **du juge** : il refusait des arrondis corrects (« $14.3 billion » face à « about $14.28 billion »), même avec une tolérance écrite, et comprenait de travers une consigne d'ignorer les citations XBRL. D'où le principe ci-dessus : le juge ne reçoit plus de chiffres, et la réponse lui est donnée sans ses citations XBRL ;
- **de nos règles de code** : montants écrits à la française (« 6,3 milliards »), apostrophes typographiques (« don’t »), variations calculées par le modèle, montants répétés, citations groupées en fin de phrase ou après une conclusion. Chaque cas réel est devenu un test ;
- **du jeu de questions** : une question ambiguë (« which earned more » compris comme primes acquises), des faits trop détaillés, une valeur attendue absente de la table gold, et un fait attendu faux de ma part (provision 2023 de Capital One, qui diffère selon les tableaux du 10-K).

Résultat sur GPT-OSS : 75 % de réussite à la première évaluation, 95 % à la dernière, **sans aucun changement de l'agent** (ni consignes, ni outils, ni modèle) entre les deux : l'écart venait presque entièrement de la mesure.

### Limites

- 21 questions × 3 répétitions donnent une tendance, pas une mesure statistiquement solide.
- Les juges sont eux-mêmes des LLM ; leurs verdicts n'ont pas été comparés à une relecture humaine systématique (accord humain-juge).
- La qualité de la recherche (le bon passage est-il parmi les premiers résultats ?) n'est pas mesurée séparément.
- Le contrôle des montants vérifie la présence du nombre dans le passage, pas son sens ; un total calculé par le modèle n'est pas reconnu.
- Les faits attendus ont été écrits à la main et peuvent contenir des erreurs (un cas corrigé, q06).
- Données : la table gold n'a pas la provision pour pertes de Capital One (concept XBRL non retenu dans `indicators.yml`).

## Phase C : Snowflake, dbt et Power BI

Les tables gold et les résultats de l'évaluation sont chargés dans un entrepôt Snowflake, transformés et testés par dbt en un modèle d'analyse, puis présentés dans un rapport Power BI. Databricks prépare les données ; Snowflake, dbt et Power BI servent l'analyse.

```
Sauvegarde Parquet des tables Databricks (12 décembre 2026)
   │  scripts/load_snowflake.py   — utilisateur technique FINREQUEST_SVC, connexion par clé
   ▼
FINREQUEST.RAW        5 tables brutes (indicateurs, contrôles, évaluation de l'agent)
   │  dbt : staging   — vues : types explicites, noms, unités normalisées
   ▼
FINREQUEST.STAGING
   │  dbt : marts     — tables : modèle en étoile, ratios financiers, résumé de l'évaluation
   ▼
FINREQUEST.MARTS      dim_company, dim_fiscal_year, dim_indicator, fct_annual_indicators,
   │                  mart_company_year, mart_financial_ratios, mart_agent_evaluation
   │  utilisateur FINREQUEST_BI, lecture seule, connexion par clé
   ▼
Power BI              3 pages, 13 mesures DAX (powerbi/)
```

**Sécurité.** Aucun mot de passe : les programmes se connectent avec des utilisateurs techniques (`TYPE = SERVICE`) et une paire de clés, la clé privée chiffrée restant hors du dépôt (`~/.snowflake/`). Power BI utilise un rôle en **lecture seule** sur les seules tables d'analyse. Un moniteur de ressources plafonne la consommation à 20 crédits par mois. Les objets sont créés par des scripts SQL versionnés (`snowflake/`).

**dbt.** Les vues de staging donnent à chaque colonne son type ; les marts organisent les données en **modèle en étoile** (dimensions entreprise, exercice, indicateur ; faits) et calculent les **ratios** une seule fois : ROE et ROA sur les capitaux propres et l'actif moyens de l'exercice, capitaux propres sur actif, croissance, taux de distribution, et des ratios propres aux banques et aux assureurs. Les **38 tests** (clés, valeurs permises, liens, 30 entreprises, identité comptable, évaluation finale complète, bornes de vraisemblance) s'exécutent avant la publication : un échec bloque les tables qui en dépendent. Le job `dbt` de la CI exécute tout le projet sur une base DuckDB d'exemple, sans Snowflake ni secret.

**Ce que les tests ont trouvé.** Le premier `dbt build` sur Snowflake a levé deux avertissements, tous deux instructifs :
- **devises** : Chubb, domiciliée en Suisse, a déclaré six dividendes en francs suisses, et Travelers deux bénéfices par action avec l'unité « sans dimension ». Les unités sont normalisées dans le staging ; les montants en francs restent dans la table de faits mais n'entrent pas dans les colonnes en dollars ;
- **AIG en 2008** : un ROE d'environ -120 % (perte de 99,3 G$), vérifié et déclaré comme exception connue du test de bornes.

**Le rapport Power BI.** Trois pages, connectées en mode Import :

| Page | Contenu |
|---|---|
| Vue d'ensemble | Filtres secteur et exercice ; entreprises, ROE médian, identité comptable, valeurs signalées ; ROE médian par secteur de 2007 à 2025 (la crise de 2008 ressort pour les banques : environ 17 % en 2007, 4 % en 2008) ; classement des entreprises |
| Une entreprise | Profil, actif et résultat net dans le temps, ratios par exercice, valeurs signalées par la couche gold (pour JPMorgan : dividende réduit en 2009, libération de réserves en 2013, des événements réels) |
| Agent IA | Taux de réussite de l'évaluation finale par modèle (95 % et 79 %, les mêmes chiffres qu'à la source) et par catégorie de question ; temps par réponse |

![Vue d'ensemble](docs/images/powerbi_vue_ensemble.png)

![Une entreprise : AIG](docs/images/powerbi_entreprise.png)

![Agent IA](docs/images/powerbi_agent_ia.png)

Le rapport complet est aussi disponible en PDF : [`powerbi/finrequest.pdf`](powerbi/finrequest.pdf). Le guide de construction et les mesures DAX sont dans [`powerbi/`](powerbi/README.md).

**Limites.**
- Les données de Snowflake sont celles de la sauvegarde du 12 décembre 2026 ; la chaîne Databricks → Snowflake → dbt → Power BI est encore lancée à la main (son automatisation est l'objet de la phase suivante).
- Le rapport n'est pas publié en ligne (le service Power BI demande un compte professionnel) : le projet `.pbip`, le PDF et les captures en tiennent lieu. Après la fin de l'essai Snowflake, il ne peut plus être actualisé.
- Les temps de réponse affichés pour l'évaluation finale sont ceux d'une exécution parallèle (4 questions à la fois) ; en exécution séquentielle, ils étaient de 7 s pour GPT-OSS et de 17 s pour Llama.
- Pas de conversion de change : le taux de distribution de Chubb est vide pour les années de dividendes en francs suisses.

## Prochaines étapes

- [x] Phase A : chiffres XBRL, couches bronze, silver et gold, job décrit en code
- [x] Phase B : passages des 10-K, index vectoriel, agent et son évaluation
- [ ] Passage sur Databricks Free Edition et améliorations techniques :
  - notebook 04 en `MERGE` au lieu d'`overwrite` (synchronisation de l'index sans tout recalculer) ;
  - provision pour pertes de Capital One dans `indicators.yml` ;
  - notebooks 04 à 07 dans le job `databricks.yml` ;
  - passage à Databricks AI Search (nouveau nom de Vector Search) et à `databricks-openai` ;
  - qualité de la recherche mesurée séparément (recall@k sur des passages étiquetés).
- [x] Phase C : entrepôt Snowflake, modèles et tests dbt, rapport Power BI
- [ ] Azure Data Factory, Terraform et déploiement continu (GitHub Actions)
- [ ] Extraction des mêmes indicateurs depuis les PDF des 10-K avec le LLM de FinRAG, et comparaison PDF / XBRL (taux d'exactitude par indicateur)

## Source des données

[SEC EDGAR — API XBRL](https://www.sec.gov/search-filings/edgar-application-programming-interfaces). Données publiques ; la SEC demande un User-Agent identifiable et au plus 10 requêtes par seconde.
