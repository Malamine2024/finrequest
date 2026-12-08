# Databricks notebook source
# MAGIC %md
# MAGIC # 06 — Agent : questions sur les banques et assureurs
# MAGIC
# MAGIC L'agent (`finrequest.agent`) répond en combinant deux sources :
# MAGIC
# MAGIC - **`get_indicators`** : les chiffres de `finrequest_gold.annual_indicators` (XBRL) ;
# MAGIC - **`search_filings`** : les passages des 10-K, par l'index vectoriel du notebook 05
# MAGIC   (mode HYBRID, filtres entreprise / année / section).
# MAGIC
# MAGIC Le LLM (GPT-OSS 120B par défaut, Llama 3.3 70B en comparaison) décide quels outils
# MAGIC appeler, reformule ses recherches dans le vocabulaire des 10-K, puis rédige une réponse
# MAGIC chiffrée et sourcée. S'il veut répondre après une seule recherche, le code lui en
# MAGIC demande une deuxième, sous un autre angle (une seule relance).
# MAGIC Chaque question est tracée dans MLflow (outils appelés, passages reçus, réponse).
# MAGIC
# MAGIC Prérequis : notebooks 03 (gold) et 05 (index en ligne, point de terminaison `finrequest-vs`).

# COMMAND ----------

# MAGIC %md
# MAGIC `--force-reinstall` : sans lui, pip garde la version de `finrequest` déjà installée
# MAGIC dans la session, et une mise à jour poussée sur GitHub n'est pas prise en compte.

# COMMAND ----------

# MAGIC %pip install -q --no-cache-dir openai databricks-vectorsearch
# MAGIC %pip install -q --no-cache-dir --force-reinstall --no-deps "finrequest @ https://github.com/Malamine2024/finrequest/archive/refs/heads/main.zip"

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

import time

import mlflow
import pandas as pd
from databricks.sdk import WorkspaceClient
from databricks.vector_search.client import VectorSearchClient

from finrequest.agent import (
    DEFAULT_MODEL,
    SEARCH_COLUMNS,
    Agent,
    parse_search_result,
    select_indicators,
)
from finrequest.config import companies

# Le premier modèle de la liste est celui du menu par défaut (GPT-OSS depuis B10).
MODELS = [DEFAULT_MODEL, "databricks-meta-llama-3-3-70b-instruct"]
dbutils.widgets.text("catalog", "workspace", "Catalogue")
dbutils.widgets.dropdown("model", MODELS[0], MODELS, "Modèle")
catalog = dbutils.widgets.get("catalog")
MODEL = dbutils.widgets.get("model")
print("Modèle :", MODEL)
ENDPOINT = "finrequest-vs"
INDEX = f"{catalog}.finrequest_gold.filing_chunks_index"

# COMMAND ----------

# MAGIC %md
# MAGIC ### Les données des deux outils
# MAGIC La table gold est petite (quelques milliers de lignes) : on la charge une fois en mémoire.

# COMMAND ----------

gold = spark.table(f"{catalog}.finrequest_gold.annual_indicators").select(
    "ticker", "fiscal_year", "indicator_id", "value", "unit"
).toPandas()
text_years = [
    r.fiscal_year
    for r in spark.sql(
        f"SELECT DISTINCT fiscal_year FROM {catalog}.finrequest_silver.filing_chunks"
    ).collect()
]
indicator_ids = sorted(gold["indicator_id"].unique())
print(f"Gold : {len(gold):,} lignes, {len(indicator_ids)} indicateurs")
print(f"Années avec texte 10-K : {sorted(text_years)}")

index = VectorSearchClient(disable_notice=True).get_index(endpoint_name=ENDPOINT, index_name=INDEX)
client = WorkspaceClient().serving_endpoints.get_open_ai_client()

# COMMAND ----------

# MAGIC %md
# MAGIC ### Les deux outils et le suivi MLflow
# MAGIC `mlflow.openai.autolog()` enregistre chaque appel au LLM ; `@mlflow.trace` enregistre
# MAGIC chaque appel d'outil. Les traces s'affichent sous chaque cellule et dans l'expérience
# MAGIC `finrequest_agent` de votre dossier personnel (menu **Experiments**).

# COMMAND ----------

# Expérience MLflow nommée, dans votre dossier personnel : l'expérience par défaut est
# liée au notebook et disparaît si le dossier Git est supprimé ou recréé.
moi = WorkspaceClient().current_user.me().user_name
mlflow.set_experiment(f"/Users/{moi}/finrequest_agent")
mlflow.openai.autolog()


@mlflow.trace(span_type="TOOL")
def get_indicators(tickers, indicators, fiscal_years=None):
    return select_indicators(gold, tickers, indicators, fiscal_years)


@mlflow.trace(span_type="RETRIEVER")
def search_filings(query, filters, num_results):
    result = index.similarity_search(
        query_text=query,
        columns=SEARCH_COLUMNS,
        filters=filters,
        num_results=num_results,
        query_type="HYBRID",
        disable_notice=True,
    )
    return parse_search_result(result)


def make_agent(model):
    return Agent(
        client=client,
        model=model,
        get_indicators=get_indicators,
        search_filings=search_filings,
        companies=companies(),
        indicator_ids=indicator_ids,
        text_years=text_years,
    )


agent = make_agent(MODEL)

# COMMAND ----------

# MAGIC %md
# MAGIC ### Poser une question
# MAGIC `montrer` affiche : la réponse, les outils appelés (avec les requêtes reformulées),
# MAGIC la **vérification des citations** (`finrequest.citations`) et les passages cités,
# MAGIC avec leur lien vers le rapport sur le site de la SEC.

# COMMAND ----------


@mlflow.trace(span_type="AGENT")
def demander(question, agent=agent):
    return agent.ask(question)


def montrer(question, agent=agent):
    r = demander(question, agent)
    print("=" * 100)
    print("QUESTION :", question)
    print("-" * 100)
    print(r.answer)
    print("-" * 100)
    print("Outils appelés :")
    for s in r.steps:
        erreur = f"  ERREUR : {s['error']}" if s["error"] else ""
        print(f"  - {s['tool']} {s['arguments']} → {s['n_results']} résultat(s){erreur}")
    if r.nudges:
        print("  (relance du code : deuxième recherche demandée)")
    print("-" * 100)
    print(r.verification().summary())
    cites = r.cited_sources()
    if cites:
        display(
            pd.DataFrame(
                [
                    {"label": lb, **{k: s[k] for k in ["ticker", "fiscal_year", "section"]},
                     "debut": s["text"][:200], "source_url": s["source_url"]}
                    for lb, s in cites.items()
                ]
            )
        )
    return r


# COMMAND ----------

# MAGIC %md
# MAGIC ### Les 5 questions de vérification
# MAGIC 1. explication d'une variation (chiffres gold + causes dans le texte) ;
# MAGIC 2. risques ; 3. comparaison de deux banques ; 4. assureur et catastrophes ;
# MAGIC 5. entreprise hors périmètre : l'agent doit dire qu'il n'a pas l'information.

# COMMAND ----------

QUESTIONS = [
    "Why did JPMorgan Chase's net income change in 2024 compared with 2023?",
    "What are the main interest rate risks disclosed by Bank of America for 2024?",
    "Compare the net income and total assets of Wells Fargo and Citigroup in 2024.",
    "How did catastrophe losses affect Allstate's results in 2024?",
    "What was the net income of Royal Bank of Canada in 2024?",
]

# COMMAND ----------

r1 = montrer(QUESTIONS[0])

# COMMAND ----------

r2 = montrer(QUESTIONS[1])

# COMMAND ----------

r3 = montrer(QUESTIONS[2])

# COMMAND ----------

r4 = montrer(QUESTIONS[3])

# COMMAND ----------

r5 = montrer(QUESTIONS[4])

# COMMAND ----------

# MAGIC %md
# MAGIC ### Vérification des chiffres
# MAGIC Les valeurs de référence de la table gold, à comparer aux réponses 1 et 3.

# COMMAND ----------

display(
    gold[
        gold["ticker"].isin(["JPM", "WFC", "C"])
        & gold["fiscal_year"].isin([2023, 2024])
        & gold["indicator_id"].isin(["net_income", "total_assets"])
    ].sort_values(["ticker", "indicator_id", "fiscal_year"])
)

# COMMAND ----------

# MAGIC %md
# MAGIC ### Comparaison des deux modèles
# MAGIC Les 5 questions sont posées à chaque modèle de `MODELS`. Pour chaque réponse : l'ordre
# MAGIC des outils, le nombre de recherches réussies, la relance éventuelle du code, la
# MAGIC vérification des citations (dont les citations utilisées dans un calcul) et la durée.
# MAGIC Les réponses complètes restent dans `comparaison` (et dans les traces MLflow).
# MAGIC Compter 5 à 10 minutes.

# COMMAND ----------

lignes, comparaison = [], {}
for model in MODELS:
    a = make_agent(model)
    for i, question in enumerate(QUESTIONS, 1):
        debut = time.time()
        try:
            r = demander(question, a)
        except Exception as exc:  # un modèle indisponible ne bloque pas la comparaison
            lignes.append({"modele": model, "question": i, "erreur": str(exc)[:200]})
            continue
        v = r.verification()
        outils = [s["tool"] for s in r.steps]
        comparaison[(model, i)] = r
        lignes.append(
            {
                "modele": model.removeprefix("databricks-"),
                "question": i,
                "indicateurs_en_premier": bool(outils) and outils[0] == "get_indicators",
                "recherches": r.searches,
                "relance": len(r.nudges),
                "erreurs_outils": sum(bool(s["error"]) for s in r.steps),
                "xbrl_exactes": v.xbrl_ok,
                "xbrl_problemes": len(v.xbrl_problems) + v.plain_xbrl,
                "xbrl_calculs": v.calculations,
                "passages_cites": len(v.cited),
                "passages_recus": v.passages_received,
                "fiable": v.reliable,
                "secondes": round(time.time() - debut),
            }
        )
display(pd.DataFrame(lignes))

# COMMAND ----------

# Pour lire une réponse de la comparaison, par exemple question 1 de GPT-OSS :
r = comparaison.get(("databricks-gpt-oss-120b", 1))
if r:
    print(r.answer)
    print("-" * 100)
    print(r.verification().summary())
