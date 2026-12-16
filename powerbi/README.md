# Rapport Power BI de FinRequest

Le rapport lit les tables d'analyse construites par dbt dans Snowflake (`FINREQUEST.MARTS`), avec un utilisateur en lecture seule (`FINREQUEST_BI`). Il est enregistré au format **Power BI Project** (`.pbip`) : le modèle et les pages sont des fichiers texte, versionnés dans Git comme le reste du code. Le cache de données (`.pbi/cache.abf`) n'est pas versionné.

Les mesures DAX sont dans [`MESURES.md`](MESURES.md).

## 1. Préparer Power BI Desktop

1. Installez **Power BI Desktop** depuis le Microsoft Store (gratuit, Windows).
2. **Fichier → Options et paramètres → Options → Fonctionnalités en préversion** : cochez **Enregistrement de projet Power BI (.pbip)** et **Stocker le modèle sémantique au format TMDL**. Redémarrez Power BI Desktop.

## 2. Se connecter à Snowflake

1. **Accueil → Obtenir les données → Plus… → Base de données → Snowflake → Se connecter.**
2. **Serveur** : `<ORGNAME-ACCOUNTNAME>.snowflakecomputing.com` (l'identifiant de `connections.toml`, suivi de `.snowflakecomputing.com`).
   **Entrepôt** : `FINREQUEST_WH`.
   **Options avancées** : Rôle `FINREQUEST_BI_ROLE`, Base de données `FINREQUEST`.
   **Mode de connectivité** : **Importer** (les données sont copiées dans le rapport).
3. **Authentification : onglet KeyPair.**
   - Nom d'utilisateur : `FINREQUEST_BI`
   - Clé privée : le contenu complet du fichier `C:\Users\alami\.snowflake\finrequest_svc_key.p8`, **y compris** les lignes `-----BEGIN ENCRYPTED PRIVATE KEY-----` et `-----END ENCRYPTED PRIVATE KEY-----`. Pour le copier : `Get-Content $HOME\.snowflake\finrequest_svc_key.p8 | Set-Clipboard` dans PowerShell, puis `Ctrl+V`.
   - Phrase de passe : celle de la clé.
4. Dans le **Navigateur**, ouvrez `FINREQUEST → MARTS`, cochez les **7 tables**, puis **Charger** :
   `DIM_COMPANY`, `DIM_FISCAL_YEAR`, `DIM_INDICATOR`, `FCT_ANNUAL_INDICATORS`, `MART_COMPANY_YEAR`, `MART_FINANCIAL_RATIOS`, `MART_AGENT_EVALUATION`.
   (`MART_AGENT_EVALUATION` n'aura de lien avec aucune autre table : c'est normal.)

## 3. Le modèle (vue **Modèle**, à gauche)

Power BI détecte certaines relations tout seul : **supprimez toute relation absente de cette liste** (clic droit sur la ligne → Supprimer), en particulier une relation directe entre `MART_COMPANY_YEAR` et `MART_FINANCIAL_RATIOS`.

| De (côté 1) | Vers (côté plusieurs) | Colonne |
|---|---|---|
| `DIM_COMPANY` | `FCT_ANNUAL_INDICATORS`, `MART_COMPANY_YEAR`, `MART_FINANCIAL_RATIOS` | `TICKER` |
| `DIM_FISCAL_YEAR` | `FCT_ANNUAL_INDICATORS`, `MART_COMPANY_YEAR`, `MART_FINANCIAL_RATIOS` | `FISCAL_YEAR` |
| `DIM_INDICATOR` | `FCT_ANNUAL_INDICATORS` | `INDICATOR_ID` |

Toutes en **plusieurs-à-un**, filtrage dans **une seule direction** (des dimensions vers les faits). Pour en créer une : glissez la colonne d'une table sur la même colonne de l'autre.

Ensuite :
- Dans les tables de faits et de marts, **masquez** (icône œil) `TICKER`, `FISCAL_YEAR`, `INDICATOR_ID`, `ENTITY_NAME` et `SECTOR` : les filtres et les axes doivent toujours utiliser les **dimensions** (`DIM_COMPANY[SECTOR]`, `DIM_FISCAL_YEAR[FISCAL_YEAR]`…), sinon un filtre ne s'appliquerait qu'à une table.
- Sélectionnez `DIM_FISCAL_YEAR[FISCAL_YEAR]` → Propriétés → **Résumer par : Aucun** (une année ne s'additionne pas).
- Créez les mesures de [`MESURES.md`](MESURES.md) (**Accueil → Nouvelle mesure**), dans la table indiquée, avec le format indiqué.

## 4. Les pages

### Page 1 : Vue d'ensemble

| Élément | Visuel | Champs |
|---|---|---|
| Filtres | Segments | `DIM_COMPANY[SECTOR]`, `DIM_FISCAL_YEAR[FISCAL_YEAR]` (style : liste déroulante ou curseur) |
| Indicateurs clés | 4 cartes | `Entreprises`, `Actif total (G$)`, `Résultat net (G$)`, `ROE pondéré` |
| Rentabilité dans le temps | Graphique en courbes | Axe X : `DIM_FISCAL_YEAR[FISCAL_YEAR]` ; Y : `ROE médian` ; Légende : `DIM_COMPANY[SECTOR]`. La crise de 2008 doit apparaître nettement |
| Classement | Graphique à barres | Axe : `DIM_COMPANY[ENTITY_NAME]` ; valeur : `ROE médian` ; trié par valeur |
| Qualité des données | Carte | `Identité comptable respectée` |

### Page 2 : Une entreprise

| Élément | Visuel | Champs |
|---|---|---|
| Choix | Segment (sélection unique) | `DIM_COMPANY[ENTITY_NAME]` |
| Profil | Carte multiligne | `DIM_COMPANY[TICKER]`, `[SECTOR]`, `[FIRST_FISCAL_YEAR]`, `[LAST_FISCAL_YEAR]` |
| Évolution | Graphique en courbes | X : `DIM_FISCAL_YEAR[FISCAL_YEAR]` ; Y : `Actif total (G$)`, `Résultat net (G$)` |
| Ratios | Matrice | Lignes : `DIM_FISCAL_YEAR[FISCAL_YEAR]` ; valeurs : `ROE médian`, `ROA médian`, `Fonds propres / actif`, `Taux de distribution médian` (une seule entreprise sélectionnée : la médiane est sa propre valeur) |
| Valeurs signalées | Tableau | `DIM_FISCAL_YEAR[FISCAL_YEAR]`, `DIM_INDICATOR[INDICATOR_NAME]`, `FCT_ANNUAL_INDICATORS[VALUE]`, `FCT_ANNUAL_INDICATORS[FLAG_REASON]` ; filtre du visuel : `IS_FLAGGED` = Vrai |

### Page 3 : L'agent IA

Filtre **de page** : `MART_AGENT_EVALUATION[IS_FINAL_EVALUATION]` = Vrai.

| Élément | Visuel | Champs |
|---|---|---|
| Résultat | Graphique à barres | Axe : `MART_AGENT_EVALUATION[MODELE]` ; valeur : `Taux de réussite` (attendu : 95 % et 79 %) |
| Par catégorie | Graphique à barres groupées | Axe : `[CATEGORIE]` ; légende : `[MODELE]` ; valeur : `Taux de réussite` |
| Rapidité | Cartes | `Temps moyen (s)` par modèle |
| Détail | Tableau | `[MODELE]`, `[CATEGORIE]`, `Réponses`, `Réussites`, `Taux de réussite` |

Ajoutez à chaque page un titre (zone de texte) et, en bas, la source : « Données : SEC EDGAR (XBRL), FinRequest — Databricks, Snowflake, dbt ».

## 5. Enregistrer et versionner

1. **Fichier → Enregistrer sous → Type : Fichiers de projet Power BI (*.pbip)**, dans `C:\Users\alami\Projects\finrequest\powerbi\`, nom : `finrequest`.
2. **Fichier → Exporter → Exporter au format PDF** : enregistrez `powerbi\finrequest.pdf` (version lisible sur GitHub).
3. Des captures d'écran de chaque page dans `docs\images\` (outil Capture d'écran de Windows : `Windows + Maj + S`).
4. `git status` doit montrer `powerbi/finrequest.pbip`, les dossiers `finrequest.Report/` et `finrequest.SemanticModel/`, le PDF et les images, mais **aucun** `cache.abf` ni `localSettings.json`.

## Limites

- **Pas de publication** sur le service Power BI (il demande un compte professionnel ou scolaire) : le PDF et les captures servent de vitrine.
- **Après la fin de l'essai Snowflake**, le rapport ne peut plus être actualisé. Gardez une copie `.pbix` locale (Enregistrer sous → `.pbix`, hors du dépôt), qui conserve les données importées.
- Les **dividendes de Chubb** déclarés en francs suisses n'entrent pas dans les colonnes en dollars ; son taux de distribution est vide pour ces années.
