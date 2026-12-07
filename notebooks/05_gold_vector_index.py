# Databricks notebook source
# MAGIC %md
# MAGIC # 05 — Gold : index vectoriel des passages 10-K
# MAGIC
# MAGIC Rend les passages de `finrequest_silver.filing_chunks` (notebook 04) **recherchables par le sens** :
# MAGIC
# MAGIC 1. vérifie que le modèle d'embeddings `databricks-gte-large-en` répond ;
# MAGIC 2. crée le point de terminaison Vector Search `finrequest-vs` s'il n'existe pas (5 à 15 min la 1re fois) ;
# MAGIC 3. crée l'index `finrequest_gold.filing_chunks_index` (Delta Sync, embeddings gérés par Databricks),
# MAGIC    ou le synchronise s'il existe déjà ;
# MAGIC 4. attend la fin du calcul des vecteurs (15 à 30 min pour ~21 600 passages) ;
# MAGIC 5. vérifie le nombre de passages indexés et lance des recherches de test.
# MAGIC
# MAGIC Le notebook peut être relancé sans créer de doublons.
# MAGIC
# MAGIC **Coût :** le point de terminaison est facturé **tant qu'il existe**. Le supprimer après les tests
# MAGIC (dernière cellule).

# COMMAND ----------

# MAGIC %pip install -q databricks-vectorsearch

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

import time

from databricks.sdk import WorkspaceClient
from databricks.vector_search.client import VectorSearchClient

dbutils.widgets.text("catalog", "workspace", "Catalogue")
catalog = dbutils.widgets.get("catalog")

ENDPOINT = "finrequest-vs"
EMBEDDING_MODEL = "databricks-gte-large-en"
SOURCE_TABLE = f"{catalog}.finrequest_silver.filing_chunks"
INDEX = f"{catalog}.finrequest_gold.filing_chunks_index"
# Colonnes copiées dans l'index : filtres (ticker, année, section…) et citations (source_url).
COLUMNS = [
    "chunk_id", "ticker", "entity_name", "sector", "fiscal_year", "report_date",
    "accession", "document", "document_type", "source_url", "section", "item",
    "chunk_index", "text",
]

vsc = VectorSearchClient(disable_notice=True)

# COMMAND ----------

# MAGIC %md
# MAGIC ### 1. Le modèle d'embeddings répond-il ?
# MAGIC Une phrase envoyée au modèle doit revenir sous forme d'un vecteur de 1 024 nombres.
# MAGIC Si cette cellule échoue, **ne pas continuer** : rien n'a encore été créé ni facturé.

# COMMAND ----------

w = WorkspaceClient()
reponse = w.serving_endpoints.query(
    name=EMBEDDING_MODEL, input=["What drove net interest income in 2024?"]
)
taille = len(reponse.data[0].embedding)
print(f"{EMBEDDING_MODEL} répond : vecteur de {taille} nombres")
assert taille == 1024, f"taille inattendue : {taille}"

# COMMAND ----------

# MAGIC %md
# MAGIC ### 2. Point de terminaison Vector Search

# COMMAND ----------

existants = [e["name"] for e in vsc.list_endpoints().get("endpoints", [])]
if ENDPOINT in existants:
    print(f"Le point de terminaison {ENDPOINT} existe déjà")
else:
    print(f"Création de {ENDPOINT}…")
    vsc.create_endpoint(name=ENDPOINT, endpoint_type="STANDARD")

started = time.time()
while True:
    etat = vsc.get_endpoint(ENDPOINT).get("endpoint_status", {}).get("state", "INCONNU")
    print(f"  {time.time() - started:4.0f} s : {etat}")
    if etat == "ONLINE":
        break
    if etat in ("OFFLINE", "FAILED"):
        raise RuntimeError(f"Le point de terminaison est {etat} : {vsc.get_endpoint(ENDPOINT)}")
    time.sleep(30)

# COMMAND ----------

# MAGIC %md
# MAGIC ### 3. Index : création ou synchronisation
# MAGIC - **Delta Sync** : l'index suit la table `filing_chunks` grâce au flux de modifications activé
# MAGIC   dans le notebook 04 ; `sync()` ne traite que ce qui a changé.
# MAGIC - **Embeddings gérés** : Databricks calcule lui-même le vecteur de la colonne `text`
# MAGIC   avec `databricks-gte-large-en`.
# MAGIC - **TRIGGERED** : synchronisation à la demande (moins cher qu'en continu).

# COMMAND ----------

try:
    index = vsc.get_index(endpoint_name=ENDPOINT, index_name=INDEX)
    existe = True
except Exception:
    existe = False

if existe:
    print(f"L'index {INDEX} existe déjà : synchronisation avec la table")
    index.sync()
else:
    print(f"Création de l'index {INDEX}…")
    index = vsc.create_delta_sync_index(
        endpoint_name=ENDPOINT,
        index_name=INDEX,
        source_table_name=SOURCE_TABLE,
        primary_key="chunk_id",
        pipeline_type="TRIGGERED",
        embedding_source_column="text",
        embedding_model_endpoint_name=EMBEDDING_MODEL,
        columns_to_sync=COLUMNS,
    )

# COMMAND ----------

# MAGIC %md
# MAGIC ### 4. Attente du calcul des vecteurs
# MAGIC Affiche l'état toutes les minutes. Si la cellule s'arrête (délai dépassé), la relancer :
# MAGIC le calcul continue côté Databricks.

# COMMAND ----------

n_table = spark.table(SOURCE_TABLE).count()
started = time.time()
while True:
    status = index.describe().get("status", {})
    etat = status.get("detailed_state", "INCONNU")
    n_index = status.get("indexed_row_count", 0)
    print(f"  {(time.time() - started) / 60:5.1f} min : {etat}, {n_index:,}/{n_table:,} passages indexés")
    if etat == "ONLINE_NO_PENDING_UPDATE":  # calcul terminé, rien en attente
        break
    if "FAILED" in etat:
        raise RuntimeError(status.get("message", status))
    time.sleep(60)

# COMMAND ----------

# MAGIC %md
# MAGIC ### 5. Vérifications
# MAGIC **5a. Nombre de passages** : l'index doit contenir autant de passages que la table.

# COMMAND ----------

n_index = index.describe()["status"].get("indexed_row_count", 0)
print(f"Table : {n_table:,} passages | index : {n_index:,} passages")
assert n_index == n_table, "l'index ne contient pas tous les passages : relancer la cellule 4"

# COMMAND ----------

# MAGIC %md
# MAGIC **5b. Recherches de test.** Pour chaque question : les 5 passages les plus proches.
# MAGIC À lire : les passages répondent-ils à la question ? Les filtres sont-ils respectés ?

# COMMAND ----------

import pandas as pd

AFFICHER = ["ticker", "fiscal_year", "section", "chunk_index", "text"]


def chercher(question, filters=None, query_type="ANN", n=5):
    """Renvoie les n passages les plus proches de la question, avec leur score."""
    res = index.similarity_search(
        query_text=question,
        columns=AFFICHER,
        filters=filters,
        num_results=n,
        query_type=query_type,
    )
    noms = [c["name"] for c in res["manifest"]["columns"]]
    df = pd.DataFrame(res["result"].get("data_array", []), columns=noms)
    df["text"] = df["text"].str.slice(0, 400)
    return df


QUESTIONS = [
    ("Why did net income change compared with the prior year?",
     {"ticker": "JPM", "fiscal_year": 2024, "section": "mdna"}),
    ("What are the main risks related to interest rates?",
     {"ticker": "BAC", "section": "risk_factors"}),
    ("What does the company do and how does it make money?",
     {"ticker": "MET", "section": "business"}),
    ("How did catastrophe losses affect underwriting results?",
     {"sector": "insurance"}),
]

for question, filters in QUESTIONS:
    print(f"\n=== {question}\n    filtres : {filters}")
    display(chercher(question, filters))

# COMMAND ----------

# MAGIC %md
# MAGIC **5c. Vecteurs seuls ou hybride ?** Même question, deux modes :
# MAGIC `ANN` (sens seulement) et `HYBRID` (sens + mots-clés, comme BM25 + vecteurs dans FinRAG).

# COMMAND ----------

question = "Net interest income outlook and deposit costs"
filters = {"ticker": "WFC", "fiscal_year": 2024}
for mode in ["ANN", "HYBRID"]:
    print(f"\n=== Mode {mode}")
    display(chercher(question, filters, query_type=mode))

# COMMAND ----------

# MAGIC %md
# MAGIC ### Nettoyage (à faire après les tests, avant la fin de l'essai)
# MAGIC Le point de terminaison est facturé tant qu'il existe. Pour le supprimer, mettre
# MAGIC `SUPPRIMER = True` et exécuter la cellule. L'index est supprimé avec lui ; la table
# MAGIC `filing_chunks` reste intacte, et relancer ce notebook recrée tout.

# COMMAND ----------

SUPPRIMER = False
if SUPPRIMER:
    vsc.delete_index(endpoint_name=ENDPOINT, index_name=INDEX)
    vsc.delete_endpoint(ENDPOINT)
    print("Index et point de terminaison supprimés")
else:
    print("Rien supprimé (SUPPRIMER = False)")
