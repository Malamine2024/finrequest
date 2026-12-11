# FinRequest

Plateforme de données financières pour FinRAG : les indicateurs extraits des rapports annuels par un LLM sont comparés aux valeurs officielles XBRL de la SEC, ce qui mesure l'exactitude de l'extraction sur des milliers de valeurs.

| Couche | Outil | État |
|---|---|---|
| Ingestion | Databricks (puis Azure Data Factory) | ✅ phase A |
| Bronze → silver | Databricks, Delta Lake, Unity Catalog | ✅ phase A |
| Gold : indicateurs annuels | Databricks | ✅ phase A |
| Texte des 10-K : passages par section | Databricks | ✅ phase B, étapes 1-2 |
| Comparaison PDF / XBRL | Databricks, LLM de FinRAG | à venir |
| RAG et évaluation | Databricks Vector Search, MLflow | à venir |
| Entrepôt | Snowflake + dbt | à venir |
| Tableau de bord | Power BI | à venir |
| Automatisation | Databricks Asset Bundles, GitHub Actions, Terraform | ✅ job en code et CI ; Terraform à venir |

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
notebooks/     notebooks Databricks (format source .py)
databricks.yml job du pipeline décrit en code (Databricks Asset Bundle)
scripts/       ingestion depuis votre ordinateur (solution de repli)
tests/         tests pytest, lancés par GitHub Actions à chaque push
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

**Jeu de questions** (`src/finrequest/data/eval_questions.yml`) : 21 questions en 7 catégories — chiffres (dont une en français), variations et leurs causes, risques, événements, comparaisons, hors périmètre (RBC, Tesla, 2030) et cas limites (une année avec chiffres mais sans texte 10-K, une question sans année). Les valeurs attendues ne sont pas écrites à la main : elles sont lues dans la table gold au moment de l'évaluation. Les faits attendus sur le texte sont vérifiés dans les passages indexés avant l'évaluation. Chaque question est posée trois fois à chaque modèle, pour mesurer la variabilité.

**Mesures calculées par le code** (`src/finrequest/evaluation.py`) : fiabilité des citations XBRL, valeurs gold attendues présentes dans la réponse, refus hors périmètre (et absence de refus à tort), langue, année précisée, et deux contrôles de ce que la vérification des citations ne voit pas : un montant suivi de `[S4]` doit figurer dans le passage S4 (tableaux « en millions » compris), et un pourcentage écrit à côté de deux valeurs XBRL citées doit correspondre à leur variation réelle.

**Juges MLflow** (`mlflow.genai.scorers`) : `Correctness` compare la réponse aux faits attendus ; un juge `Guidelines` « ancrage » vérifie que les affirmations suivies de `[S…]` sont appuyées par le texte de ces passages.

**Premier essai (B11.1).** Sur trois questions, les trois réponses étaient justes, mais trois mesures du code les signalaient à tort : un montant écrit à la française (« 6,3 milliards », désormais lu par la vérification des citations, aussi « 6,3 G$ »), une variation calculée par le modèle (« about $8.9 billion », écart entre deux valeurs XBRL reçues, qui n'est plus cherché dans les passages) et une apostrophe typographique (« don’t ») dans un refus. Les trois cas sont dans les tests.

**Première évaluation complète (B12).** Sur 45 échecs, 29 venaient de l'évaluation elle-même, et non des modèles : le juge refusait des arrondis corrects (« $14.3 billion » face à « about $14.28 billion »), une question était ambiguë (« which earned more » compris comme primes acquises), certains faits attendus étaient des détails secondaires, et des formules de refus n'étaient pas reconnues. Corrections : faits chiffrés à trois chiffres significatifs avec tolérance d'arrondi explicite, question reformulée, faits réduits à l'essentiel, détection des refus élargie, et consigne au juge d'ancrage d'ignorer les chiffres cités `[XBRL:…]` (vérifiés par le code). Les vraies erreurs restent comptées : par exemple, Llama a écrit « 6,299 milliards de dollars » (mille fois trop) ; le code l'a détecté, le juge `Correctness` non. D'où le principe retenu : **les chiffres sont vérifiés par le code, le texte par les juges**.

**Deuxième évaluation (B13).** Le juge `Correctness` refusait encore des arrondis corrects (« $9.3 billion » face à « about $9.27 billion »), malgré une tolérance écrite, et le juge d'ancrage comprenait à l'envers la consigne d'ignorer les citations `[XBRL:…]`. Le principe est donc appliqué jusqu'au bout : le juge d'exactitude ne reçoit plus que des faits en mots (« Chubb had higher net income than Travelers »), les valeurs gold étant vérifiées par le code seul, et le juge d'ancrage reçoit la réponse sans ses citations XBRL. Côté code, un montant répété n'est contrôlé qu'une fois, et une citation d'une année sans montant écrit est acceptée quand elle appuie un pourcentage de la même phrase (statut « variation » ; le pourcentage est vérifié à part).

**Troisième évaluation (B13.1).** GPT-OSS : 62 réponses réussies sur 63, le seul échec étant une citation placée après une phrase de conclusion (désormais rattachée à toute la ligne précédente). Le point de terminaison de Llama est devenu indisponible en cours d'évaluation (erreur 503) : le notebook réessaie maintenant deux fois après 30 secondes. La question q06 attendait la provision pour pertes de Capital One, absente de la table gold (le concept XBRL utilisé par l'entreprise n'est pas retenu dans `indicators.yml`) : elle devient une question sur le texte, et le notebook s'arrête désormais si une valeur gold attendue manque. Llama, lui, avait cité ce chiffre lu dans un passage comme une valeur XBRL : citation inventée, détectée.

**Version finale de la mesure (B14).** Revue des 21 questions à partir des échecs des quatre évaluations précédentes : les faits attendus ne gardent que l'essentiel et ce qui est sans ambiguïté dans les 10-K (pour Capital One, le chiffre 2023 diffère selon les tableaux : seul le niveau 2024 est exigé), et la détection des refus couvre toutes les formules observées (vérifiée sur les 102 réponses réelles enregistrées : aucun refus manqué, aucun refus à tort). La règle de réussite est dans le module (`is_success`, testée). Chaque réponse est enregistrée avec tout son contexte (outils, valeurs et passages reçus), ce qui permet de **renoter** une évaluation sans réinterroger les modèles quand seule la mesure change ; les questions sont traitées en parallèle (une évaluation complète prend environ 10 minutes au lieu de 30).

Une réponse **réussit** si aucune mesure applicable n'échoue. Résultats : expérience MLflow `finrequest_evaluation` (un run par modèle) et table `finrequest_gold.agent_evaluation` (une ligne par réponse).

Limites : le contrôle des montants vérifie la présence du nombre dans le passage, pas son sens ; les juges sont eux-mêmes des LLM ; 21 questions donnent une tendance, pas une mesure statistiquement solide.

## Prochaines étapes (phase A, suite)

- [x] Couche gold : un indicateur annuel par entreprise, en choisissant le concept XBRL par ordre de préférence (`src/finrequest/data/indicators.yml`)
- [x] Job décrit en code (Databricks Asset Bundle)
- [ ] Extraction des mêmes indicateurs depuis les PDF des 10-K avec le LLM de FinRAG
- [ ] Table de comparaison PDF / XBRL et taux d'exactitude par indicateur

## Source des données

[SEC EDGAR — API XBRL](https://www.sec.gov/search-filings/edgar-application-programming-interfaces). Données publiques ; la SEC demande un User-Agent identifiable et au plus 10 requêtes par seconde.
