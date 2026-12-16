# Mesures DAX du rapport

Pour chaque mesure : sélectionnez la **table indiquée** dans le volet Données, **Accueil → Nouvelle mesure**, collez la formule, puis réglez le **format** (onglet Outils de mesure).

Une mesure se recalcule selon les filtres en cours (segments, axes, lignes d'un tableau) : c'est le **contexte de filtre**. Les valeurs propres à chaque entreprise et exercice (le ROE de JPM en 2024, par exemple) sont calculées à l'avance par dbt ; les mesures agrègent ces valeurs selon la sélection.

## Table `MART_COMPANY_YEAR`

```dax
Entreprises = DISTINCTCOUNT ( MART_COMPANY_YEAR[TICKER] )
```
Format : nombre entier. Nombre d'entreprises dans la sélection.

```dax
Actif total (G$) = DIVIDE ( SUM ( MART_COMPANY_YEAR[TOTAL_ASSETS] ), 1e9 )
```
Format : nombre décimal, 1 décimale. Total en milliards de dollars. À n'utiliser qu'avec un exercice choisi (ou en fonction de l'année) : additionner l'actif de plusieurs années n'a pas de sens.

```dax
Résultat net (G$) = DIVIDE ( SUM ( MART_COMPANY_YEAR[NET_INCOME] ), 1e9 )
```
Format : nombre décimal, 1 décimale.

```dax
ROE pondéré =
DIVIDE (
    SUM ( MART_COMPANY_YEAR[NET_INCOME] ),
    SUM ( MART_COMPANY_YEAR[SHAREHOLDERS_EQUITY] )
)
```
Format : pourcentage, 1 décimale. Résultat total / capitaux propres totaux de fin d'exercice des entreprises sélectionnées : les grandes entreprises pèsent plus lourd. (Le ROE de dbt utilise la moyenne début-fin d'exercice ; cette mesure en donne une vue d'ensemble simple.)

```dax
Identité comptable respectée =
DIVIDE (
    CALCULATE ( COUNTROWS ( MART_COMPANY_YEAR ), MART_COMPANY_YEAR[BALANCE_CHECK_PASSED] = TRUE () ),
    CALCULATE ( COUNTROWS ( MART_COMPANY_YEAR ), NOT ISBLANK ( MART_COMPANY_YEAR[BALANCE_CHECK_PASSED] ) )
)
```
Format : pourcentage, 1 décimale. Part des exercices contrôlés où actif = passif + capitaux propres (environ 97 %).

## Table `MART_FINANCIAL_RATIOS`

```dax
ROE médian = MEDIAN ( MART_FINANCIAL_RATIOS[ROE] )
```
Format : pourcentage, 1 décimale. Chaque entreprise compte autant : la médiane résiste aux valeurs extrêmes (AIG en 2008).

```dax
ROA médian = MEDIAN ( MART_FINANCIAL_RATIOS[ROA] )
```
Format : pourcentage, 2 décimales.

```dax
Fonds propres / actif = MEDIAN ( MART_FINANCIAL_RATIOS[EQUITY_TO_ASSETS] )
```
Format : pourcentage, 1 décimale.

```dax
Taux de distribution médian = MEDIAN ( MART_FINANCIAL_RATIOS[PAYOUT_RATIO] )
```
Format : pourcentage, 0 décimale.

## Table `FCT_ANNUAL_INDICATORS`

```dax
Valeurs signalées =
CALCULATE ( COUNTROWS ( FCT_ANNUAL_INDICATORS ), FCT_ANNUAL_INDICATORS[IS_FLAGGED] = TRUE () )
```
Format : nombre entier. Valeurs marquées par la couche gold (variation d'un facteur 10 ou changement de concept).

## Table `MART_AGENT_EVALUATION`

```dax
Réponses = SUM ( MART_AGENT_EVALUATION[REPONSES] )
```
```dax
Réussites = SUM ( MART_AGENT_EVALUATION[REUSSITES] )
```
Format : nombre entier.

```dax
Taux de réussite = DIVIDE ( [Réussites], [Réponses] )
```
Format : pourcentage, 0 décimale. Avec le filtre `IS_FINAL_EVALUATION` = Vrai : 95 % (GPT-OSS) et 79 % (Llama).

```dax
Temps moyen (s) =
DIVIDE (
    SUMX ( MART_AGENT_EVALUATION, MART_AGENT_EVALUATION[SECONDES_MOYENNES] * MART_AGENT_EVALUATION[REPONSES] ),
    [Réponses]
)
```
Format : nombre décimal, 1 décimale. Moyenne pondérée par le nombre de réponses : une moyenne simple des moyennes par catégorie donnerait autant de poids à une catégorie de 2 questions qu'à une de 5.
