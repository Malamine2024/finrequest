# Databricks notebook source
# MAGIC %md
# MAGIC # 02 — Silver : faits XBRL nettoyés
# MAGIC
# MAGIC 1. Lit, pour chaque entreprise, le fichier bronze le plus récent.
# MAGIC 2. Aplatit le JSON en une ligne par fait, en gardant les concepts de `src/finrequest/data/indicators.yml`.
# MAGIC 3. Ne garde que les rapports financiers (10-K, 10-Q…), puis déduplique : un fait redéclaré
# MAGIC    dans plusieurs rapports garde sa déclaration la plus récente.
# MAGIC 4. Lance les contrôles de qualité, les consigne dans `finrequest_silver.quality_checks`,
# MAGIC    et arrête le pipeline si un contrôle bloquant échoue.
# MAGIC 5. Écrit la table Delta `finrequest_silver.xbrl_facts`.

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
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from pyspark.sql import functions as F

from finrequest.config import indicator_concepts
from finrequest.flatten import FACT_COLUMNS, FACT_SCHEMA_DDL, flatten_company_facts
from finrequest.quality import (
    checks_to_frame,
    deduplicate,
    keep_financial_statement_forms,
    run_checks,
    to_records,
)

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace", "Catalogue")
catalog = dbutils.widgets.get("catalog")
root = Path(f"/Volumes/{catalog}/finrequest_bronze/raw/xbrl")
run_id = str(uuid.uuid4())

# COMMAND ----------

# Fichier le plus récent par entreprise : cik=.../ingest_date=YYYY-MM-DD/companyfacts.json
latest: dict[str, Path] = {}
for path in sorted(root.glob("cik=*/ingest_date=*/companyfacts.json")):
    latest[path.parts[-3]] = path  # tri lexical = tri chronologique sur les dates ISO

print(f"{len(latest)} entreprises trouvées dans {root}")

concepts = indicator_concepts()
rows = []
for path in latest.values():
    doc = json.loads(path.read_text(encoding="utf-8"))
    for row in flatten_company_facts(doc, concepts=concepts):
        row["source_file"] = str(path)
        rows.append(row)

raw = pd.DataFrame(rows, columns=FACT_COLUMNS + ["source_file"])
statements = keep_financial_statement_forms(raw)
print(f"{len(raw) - len(statements):,} faits écartés : hors rapports financiers (DEF 14A, 8-K…)")
facts = deduplicate(statements)
print(f"{len(raw):,} faits bruts → {len(statements):,} issus des rapports → {len(facts):,} après déduplication")

# COMMAND ----------

# Contrôles de qualité
BLOCKING = {
    "not_null:cik",
    "not_null:concept",
    "not_null:value",
    "unique_period_key",
    "period_end_is_date",
    "financial_statement_forms_only",
}

report = checks_to_frame(run_checks(facts))
report["run_id"] = run_id
report["checked_at"] = datetime.now(UTC).isoformat()
report["blocking"] = report["check"].isin(BLOCKING)

REPORT_SCHEMA = (
    "check STRING, failed_rows BIGINT, total_rows BIGINT, passed BOOLEAN, detail STRING, "
    "run_id STRING, checked_at STRING, blocking BOOLEAN"
)
spark.createDataFrame(to_records(report), schema=REPORT_SCHEMA).write.mode("append").saveAsTable(f"{catalog}.finrequest_silver.quality_checks")
display(report)

blocking_failures = report[report["blocking"] & ~report["passed"]]
if not blocking_failures.empty:
    raise ValueError(f"Contrôles bloquants en échec : {blocking_failures['check'].tolist()}")

# COMMAND ----------

records = to_records(facts.astype({"fiscal_year": "Int64"}))
silver = (
    spark.createDataFrame(records, schema=f"{FACT_SCHEMA_DDL}, source_file STRING")
    .withColumn("period_start", F.to_date("period_start"))
    .withColumn("period_end", F.to_date("period_end"))
    .withColumn("filed", F.to_date("filed"))
    .withColumn("period_type", F.when(F.col("period_start").isNull(), "instant").otherwise("duration"))
    .withColumn("run_id", F.lit(run_id))
    .withColumn("processed_at", F.current_timestamp())
)

(
    silver.write.mode("overwrite")
    .option("overwriteSchema", "true")
    .saveAsTable(f"{catalog}.finrequest_silver.xbrl_facts")
)

# COMMAND ----------

# MAGIC %md
# MAGIC ### Vérification rapide : actif total et résultat net annuels par entreprise

# COMMAND ----------

display(
    spark.sql(f"""
        SELECT entity_name, concept, year(period_end) AS annee, value / 1e9 AS milliards_usd
        FROM {catalog}.finrequest_silver.xbrl_facts
        WHERE concept IN ('Assets', 'NetIncomeLoss')
          AND form = '10-K' AND unit = 'USD'
          AND (period_type = 'instant' OR datediff(period_end, period_start) BETWEEN 350 AND 380)
        ORDER BY entity_name, concept, annee DESC
    """)
)
