# Databricks notebook source
# MAGIC %md
# MAGIC # 01 — Bronze : ingestion des faits XBRL de la SEC
# MAGIC
# MAGIC Télécharge le JSON `companyfacts` de chaque entreprise de `src/finrequest/data/companies.yml`
# MAGIC dans le volume `finrequest_bronze.raw`, sans transformation, et consigne chaque
# MAGIC téléchargement dans la table `finrequest_bronze.ingestion_log`.
# MAGIC
# MAGIC **Si l'accès à data.sec.gov est refusé** depuis votre calcul Databricks, lancez
# MAGIC `scripts/ingest_local.py` sur votre ordinateur, puis téléversez le dossier
# MAGIC `data/bronze/xbrl` dans le volume, et passez directement au notebook 02.

# COMMAND ----------

# MAGIC %md
# MAGIC Le code et la configuration de FinRequest sont installés comme un paquet Python,
# MAGIC directement depuis GitHub (branche `main`). Une modification de `src/` doit donc
# MAGIC être poussée sur GitHub (`git push`) avant d'être visible ici.

# COMMAND ----------

# MAGIC %pip install -q --no-cache-dir "finrequest @ https://github.com/Malamine2024/finrequest/archive/refs/heads/main.zip"
# MAGIC %pip install -q --no-cache-dir --force-reinstall --no-deps "finrequest @ https://github.com/Malamine2024/finrequest/archive/refs/heads/main.zip"

# COMMAND ----------

from pathlib import Path

from finrequest.config import companies
from finrequest.edgar import EdgarClient
from finrequest.ingest import ingest_companies

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace", "Catalogue")
dbutils.widgets.text("user_agent", "", "User-Agent SEC (nom + courriel)")
dbutils.widgets.text("limit", "", "Nombre d'entreprises (vide = toutes)")

catalog = dbutils.widgets.get("catalog")
user_agent = dbutils.widgets.get("user_agent")
limit = int(dbutils.widgets.get("limit")) if dbutils.widgets.get("limit") else None

root = Path(f"/Volumes/{catalog}/finrequest_bronze/raw")

# COMMAND ----------

log = ingest_companies(EdgarClient(user_agent), companies()[:limit], root)

LOG_SCHEMA = (
    "ticker STRING, sector STRING, cik BIGINT, ingest_date STRING, ingested_at STRING, "
    "path STRING, bytes BIGINT, status STRING, error STRING"
)
log_df = spark.createDataFrame(log, schema=LOG_SCHEMA)
log_df.write.mode("append").saveAsTable(f"{catalog}.finrequest_bronze.ingestion_log")
display(log_df)

# COMMAND ----------

failed = [r for r in log if r["status"] != "ok"]
if len(failed) == len(log):
    raise RuntimeError("Aucune entreprise téléchargée : vérifiez le User-Agent et l'accès à data.sec.gov.")
print(f"{len(log) - len(failed)}/{len(log)} entreprises téléchargées.")
