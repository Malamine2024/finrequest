# Databricks notebook source
# MAGIC %md
# MAGIC # 03 — Gold : indicateurs financiers annuels
# MAGIC
# MAGIC À partir de `finrequest_silver.xbrl_facts`, construit une ligne par entreprise,
# MAGIC exercice et indicateur (`src/finrequest/data/indicators.yml`) :
# MAGIC
# MAGIC - `finrequest_gold.annual_indicators` : la table que liront Snowflake, dbt et Power BI ;
# MAGIC - `finrequest_gold.indicator_coverage` : la part des exercices qui ont chaque indicateur,
# MAGIC   mesurée sur les seules entreprises concernées pour un indicateur sectoriel ;
# MAGIC - `finrequest_gold.balance_sheet_check` : l'identité actif = passif + capitaux propres
# MAGIC   temporaires + capitaux propres totaux (y compris minoritaires) ;
# MAGIC - `finrequest_gold.plausibility_flags` : les valeurs invraisemblables d'une année à
# MAGIC   l'autre (ordre de grandeur, changement de concept XBRL).

# COMMAND ----------

# MAGIC %md
# MAGIC Le code et la configuration de FinRequest sont installés comme un paquet Python,
# MAGIC directement depuis GitHub (branche `main`). Une modification de `src/` doit donc
# MAGIC être poussée sur GitHub (`git push`) avant d'être visible ici.

# COMMAND ----------

# MAGIC %pip install -q --no-cache-dir "finrequest @ https://github.com/Malamine2024/finrequest/archive/refs/heads/main.zip"
# MAGIC %pip install -q --no-cache-dir --force-reinstall --no-deps "finrequest @ https://github.com/Malamine2024/finrequest/archive/refs/heads/main.zip"

# COMMAND ----------

import json
from pathlib import Path

import pandas as pd
from pyspark.sql import functions as F

from finrequest.config import companies, load_yaml
from finrequest.gold import (
    annual_indicators,
    balance_sheet_check,
    coverage,
    plausibility_flags,
)
from finrequest.quality import to_records

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace", "Catalogue")
catalog = dbutils.widgets.get("catalog")
indicators = load_yaml("indicators.yml")["indicators"]

# COMMAND ----------

silver = spark.table(f"{catalog}.finrequest_silver.xbrl_facts").select(
    "cik", "entity_name", "concept", "unit", "period_start", "period_end",
    "value", "form", "filed", "accession",
)
facts = silver.toPandas()
print(f"{len(facts):,} faits silver")

gold = annual_indicators(facts, indicators)
print(f"{len(gold):,} lignes gold, {gold['cik'].nunique()} entreprises")

# COMMAND ----------

# Symbole et secteur : correspondance CIK → symbole tirée du journal d'ingestion
# (table bronze si l'ingestion s'est faite sur Databricks, sinon le fichier
# ingestion_log.json téléversé avec les données).
try:
    log = (
        spark.table(f"{catalog}.finrequest_bronze.ingestion_log")
        .where("status = 'ok'")
        .select("cik", "ticker", "sector")
        .dropDuplicates(["cik"])
        .toPandas()
    )
except Exception:
    log_file = Path(f"/Volumes/{catalog}/finrequest_bronze/raw/ingestion_log.json")
    rows = json.loads(log_file.read_text()) if log_file.exists() else []
    log = pd.DataFrame(
        [r for r in rows if r["status"] == "ok"], columns=["cik", "ticker", "sector"]
    ).drop_duplicates("cik")

if log.empty:
    print("Journal d'ingestion introuvable : symbole et secteur resteront vides.")
gold = gold.merge(log[["cik", "ticker"]].astype({"cik": "int64"}), on="cik", how="left")

# Nom affiché et secteur : la configuration fait foi (le nom que la SEC associe au
# fichier XBRL n'est pas toujours celui de la société mère).
config = {c["ticker"]: c for c in companies()}
gold["entity_name"] = gold["ticker"].map(lambda t: config.get(t, {}).get("name")).fillna(
    gold["entity_name"]
)
gold["sector"] = gold["ticker"].map(lambda t: config.get(t, {}).get("sector"))

expected = set(config)
missing = expected - set(gold["ticker"].dropna())
if missing:
    print(f"Entreprises sans données gold : {sorted(missing)}")

# COMMAND ----------

GOLD_SCHEMA = (
    "cik BIGINT, entity_name STRING, fiscal_year INT, fiscal_year_end STRING, "
    "indicator_id STRING, indicator_name STRING, value DOUBLE, unit STRING, "
    "concept_used STRING, concept_rank INT, concept_fallback BOOLEAN, accession STRING, "
    "filed STRING, "
    "ticker STRING, sector STRING"
)
gold_df = (
    spark.createDataFrame(to_records(gold), schema=GOLD_SCHEMA)
    .withColumn("fiscal_year_end", F.to_date("fiscal_year_end"))
    .withColumn("filed", F.to_date("filed"))
    .withColumn("processed_at", F.current_timestamp())
)
(
    gold_df.write.mode("overwrite")
    .option("overwriteSchema", "true")
    .saveAsTable(f"{catalog}.finrequest_gold.annual_indicators")
)

# COMMAND ----------

# Couverture : un indicateur peu couvert signale un concept XBRL manquant dans indicators.yml
cov = coverage(gold, indicators)
spark.createDataFrame(to_records(cov)).write.mode("overwrite").option(
    "overwriteSchema", "true"
).saveAsTable(f"{catalog}.finrequest_gold.indicator_coverage")
display(cov.sort_values("coverage"))

# COMMAND ----------

# Identité comptable (contrôle non bloquant)
bs = balance_sheet_check(gold)
if not bs.empty:
    spark.createDataFrame(to_records(bs)).write.mode("overwrite").option(
        "overwriteSchema", "true"
    ).saveAsTable(f"{catalog}.finrequest_gold.balance_sheet_check")
    print(f"Identité respectée à 1 % près : {bs['passed'].mean():.0%} des exercices")
    display(bs[~bs["passed"]].sort_values("gap_ratio", ascending=False))

# COMMAND ----------

# Vraisemblance d'une année à l'autre (contrôle non bloquant)
flags = plausibility_flags(gold)
FLAGS_SCHEMA = (
    "cik BIGINT, ticker STRING, entity_name STRING, indicator_id STRING, fiscal_year INT, "
    "value DOUBLE, previous_value DOUBLE, ratio DOUBLE, concept_used STRING, "
    "previous_concept STRING, reason STRING"
)
spark.createDataFrame(to_records(flags), schema=FLAGS_SCHEMA).write.mode("overwrite").option(
    "overwriteSchema", "true"
).saveAsTable(f"{catalog}.finrequest_gold.plausibility_flags")
print(flags["reason"].value_counts().to_string() if not flags.empty else "Aucune valeur signalée.")
display(flags[flags["reason"] == "order_of_magnitude"])

# COMMAND ----------

# MAGIC %md
# MAGIC ### Aperçu : résultat net annuel par entreprise (milliards USD)

# COMMAND ----------

display(
    spark.sql(f"""
        SELECT ticker, entity_name, fiscal_year, round(value / 1e9, 2) AS milliards_usd, concept_used
        FROM {catalog}.finrequest_gold.annual_indicators
        WHERE indicator_id = 'net_income' AND fiscal_year >= year(current_date()) - 6
        ORDER BY ticker, fiscal_year DESC
    """)
)
