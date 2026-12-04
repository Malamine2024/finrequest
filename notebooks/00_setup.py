# Databricks notebook source
# MAGIC %md
# MAGIC # 00 — Mise en place du catalogue
# MAGIC
# MAGIC Crée les schémas de l'architecture médaillon et le volume qui reçoit les fichiers bruts.
# MAGIC Dans Databricks Free Edition, le catalogue par défaut s'appelle `workspace`.

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace", "Catalogue Unity Catalog")
catalog = dbutils.widgets.get("catalog")

# COMMAND ----------

for schema in ["finrequest_bronze", "finrequest_silver", "finrequest_gold"]:
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.{schema}")

spark.sql(
    f"CREATE VOLUME IF NOT EXISTS {catalog}.finrequest_bronze.raw "
    "COMMENT 'Fichiers bruts téléchargés de la SEC (JSON XBRL, PDF)'"
)

display(spark.sql(f"SHOW SCHEMAS IN {catalog} LIKE 'finrequest*'"))
