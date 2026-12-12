# Databricks notebook source
# MAGIC %md
# MAGIC # 04 — Silver : passages de texte des rapports 10-K
# MAGIC
# MAGIC Pour chaque rapport téléchargé (`raw/filings/…`, voir `scripts/ingest_filings_local.py`) :
# MAGIC
# MAGIC 1. extrait le texte du HTML (sans les données XBRL cachées, tableaux aplatis) ;
# MAGIC 2. repère les sections : activités (Item 1), risques (1A), rapport de gestion (7),
# MAGIC    états financiers (8) ; à défaut d'« Item 7 », le rapport de gestion est cherché par son titre ;
# MAGIC 3. découpe en passages d'environ 4 000 caractères, avec leurs métadonnées.
# MAGIC
# MAGIC Écrit `finrequest_silver.filing_chunks` (une ligne par passage, clé `chunk_id`, flux de
# MAGIC modifications activé pour l'index vectoriel) et `finrequest_silver.filing_sections_report`
# MAGIC (sections trouvées dans chaque rapport).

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
import time
from pathlib import Path

import pandas as pd

from finrequest.config import companies
from finrequest.quality import to_records
from finrequest.sections import document_chunks

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace", "Catalogue")
catalog = dbutils.widgets.get("catalog")
root = Path(f"/Volumes/{catalog}/finrequest_bronze/raw/filings")
config = {c["ticker"]: c for c in companies()}

# COMMAND ----------

manifests = sorted(root.glob("cik=*/accession=*/manifest.json"))
print(f"{len(manifests)} rapports trouvés dans {root}")

rows, report = [], []
started = time.time()
for n, path in enumerate(manifests, 1):
    manifest = json.loads(path.read_text(encoding="utf-8"))
    company = config.get(manifest["ticker"], {})
    for doc in manifest["documents"]:
        meta = {
            "cik": manifest["cik"],
            "ticker": manifest["ticker"],
            "entity_name": company.get("name"),
            "sector": company.get("sector"),
            "fiscal_year": manifest["fiscal_year"],
            "report_date": manifest["report_date"],
            "filing_date": manifest["filing_date"],
            "accession": manifest["accession"],
            "document": doc["document"],
            "document_type": doc["type"],
            "source_url": manifest["source_url"] + doc["document"],
        }
        chunks = document_chunks((path.parent / doc["document"]).read_bytes(), meta)
        rows.extend(chunks)
        sections = {c["section"] for c in chunks}
        report.append(
            meta
            | {
                "n_chunks": len(chunks),
                "n_chars": sum(c["n_chars"] for c in chunks),
                "has_mdna": "mdna" in sections,
                "has_risk_factors": "risk_factors" in sections,
                "has_business": "business" in sections,
            }
        )
    if n % 10 == 0:
        print(f"  {n}/{len(manifests)} rapports traités ({time.time() - started:.0f} s)")

chunks = pd.DataFrame(rows)
chunks["chunk_id"] = (
    chunks["accession"] + ":" + chunks["document"] + ":" + chunks["chunk_index"].astype(str)
)
assert chunks["chunk_id"].is_unique, "chunk_id doit être unique (clé de l'index vectoriel)"
report = pd.DataFrame(report)
print(f"{len(chunks):,} passages, {chunks['n_chars'].sum() / 1e6:.1f} millions de caractères")

# COMMAND ----------

# Couverture des sections : un rapport sans rapport de gestion trouvé mérite un coup d'œil.
by_filing = report.groupby(["ticker", "fiscal_year", "accession"])[
    ["has_mdna", "has_risk_factors", "has_business"]
].any()
print(f"Rapport de gestion trouvé : {by_filing['has_mdna'].mean():.0%} des rapports")
print(f"Facteurs de risque trouvés : {by_filing['has_risk_factors'].mean():.0%} des rapports")
display(by_filing.reset_index().sort_values(["has_mdna", "ticker"]))

# COMMAND ----------

CHUNK_SCHEMA = (
    "chunk_id STRING, cik BIGINT, ticker STRING, entity_name STRING, sector STRING, "
    "fiscal_year INT, report_date STRING, filing_date STRING, accession STRING, "
    "document STRING, document_type STRING, source_url STRING, section STRING, item STRING, "
    "chunk_index INT, char_start BIGINT, n_chars INT, text STRING"
)
columns = [c.split()[0] for c in CHUNK_SCHEMA.split(", ")]
table = f"{catalog}.finrequest_silver.filing_chunks"
(
    spark.createDataFrame(to_records(chunks[columns]), schema=CHUNK_SCHEMA)
    .write.mode("overwrite")
    .option("overwriteSchema", "true")
    .saveAsTable(table)
)
# Le flux de modifications (Change Data Feed) permet à l'index vectoriel de se synchroniser.
spark.sql(f"ALTER TABLE {table} SET TBLPROPERTIES (delta.enableChangeDataFeed = true)")

spark.createDataFrame(to_records(report)).write.mode("overwrite").option(
    "overwriteSchema", "true"
).saveAsTable(f"{catalog}.finrequest_silver.filing_sections_report")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Aperçu : un passage du rapport de gestion

# COMMAND ----------

display(
    spark.sql(f"""
        SELECT ticker, fiscal_year, section, chunk_index, n_chars, left(text, 600) AS debut
        FROM {table}
        WHERE section = 'mdna'
        ORDER BY ticker, fiscal_year DESC, chunk_index
        LIMIT 20
    """)
)
