# Databricks notebook source
# MAGIC %md
# MAGIC # 07 — Évaluation de l'agent
# MAGIC
# MAGIC Le jeu de questions (`finrequest/data/eval_questions.yml`, 21 questions en 7 catégories)
# MAGIC est posé plusieurs fois à chaque modèle. Pour chaque réponse :
# MAGIC
# MAGIC - **mesures calculées par le code** (`finrequest.evaluation`) : fiabilité des citations
# MAGIC   XBRL, valeurs gold attendues présentes, montants cités `[S…]` présents dans le passage,
# MAGIC   pourcentages justes, refus hors périmètre, langue, année précisée ;
# MAGIC - **juges MLflow** (un LLM hébergé par Databricks) : `Correctness` (la réponse contient-elle
# MAGIC   les faits attendus ?) et `Guidelines` « ancrage » (les affirmations suivies de [S…]
# MAGIC   sont-elles appuyées par ces passages ?).
# MAGIC
# MAGIC Résultats : tableau par modèle et par catégorie, table Delta
# MAGIC `finrequest_gold.agent_evaluation` (une ligne par réponse) et expérience MLflow
# MAGIC `finrequest_evaluation` (un run par modèle).
# MAGIC
# MAGIC Prérequis : notebooks 03 (gold), 04 (passages) et 05 (index en ligne).
# MAGIC Les widgets sont réglés par défaut sur un **premier essai** : `q05,q07,q17`, 1 répétition,
# MAGIC GPT-OSS seul (environ 1 minute). **Évaluation complète** : vider `questions`, mettre
# MAGIC `repetitions` = 3 et `modeles` = « les deux » (environ 35 minutes).

# COMMAND ----------

# MAGIC %pip install -q --no-cache-dir openai databricks-vectorsearch
# MAGIC %pip install -q --no-cache-dir --force-reinstall --no-deps "finrequest @ https://github.com/Malamine2024/finrequest/archive/refs/heads/main.zip"

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

import json
import time
from datetime import datetime, timezone

import mlflow
import pandas as pd
from databricks.sdk import WorkspaceClient
from databricks.vector_search.client import VectorSearchClient
from mlflow.genai.scorers import Correctness, Guidelines

from finrequest.agent import (
    DEFAULT_MODEL,
    SEARCH_COLUMNS,
    Agent,
    parse_search_result,
    select_indicators,
)
from finrequest.citations import verify
from finrequest.config import companies
from finrequest.evaluation import (
    SUMMARY_COLUMNS,
    expected_facts,
    load_questions,
    score,
    without_xbrl,
)

LLAMA = "databricks-meta-llama-3-3-70b-instruct"
dbutils.widgets.text("catalog", "workspace", "Catalogue")
# Valeurs par défaut : le premier essai (3 questions, 1 fois, 1 modèle, environ 1 minute).
dbutils.widgets.text("questions", "q05,q07,q17", "Questions (vide = toutes)")
dbutils.widgets.text("repetitions", "1", "Répétitions")
dbutils.widgets.dropdown("modeles", DEFAULT_MODEL, ["les deux", DEFAULT_MODEL, LLAMA], "Modèles")
dbutils.widgets.dropdown("juges", "oui", ["oui", "non"], "Juges MLflow")

catalog = dbutils.widgets.get("catalog")
choix = [x.strip() for x in dbutils.widgets.get("questions").split(",") if x.strip()]
REPETITIONS = int(dbutils.widgets.get("repetitions"))
MODELES = [DEFAULT_MODEL, LLAMA] if dbutils.widgets.get("modeles") == "les deux" else [
    dbutils.widgets.get("modeles")
]
JUGES = dbutils.widgets.get("juges") == "oui"

QUESTIONS = [q for q in load_questions() if not choix or q.id in choix]
print(f"{len(QUESTIONS)} question(s) × {REPETITIONS} répétition(s) × {len(MODELES)} modèle(s)")
print("Modèles :", MODELES, "| juges :", JUGES)

# COMMAND ----------

# MAGIC %md
# MAGIC ### Données, outils et expérience MLflow
# MAGIC Les mêmes outils que le notebook 06.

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
GOLD_VALUES = {
    f"{r.ticker}:{r.indicator_id}:{int(r.fiscal_year)}": (None if pd.isna(r.value) else r.value)
    for r in gold.itertuples()
}
NAMES = {c["ticker"]: c["name"] for c in companies()}

index = VectorSearchClient(disable_notice=True).get_index(
    endpoint_name="finrequest-vs", index_name=f"{catalog}.finrequest_gold.filing_chunks_index"
)
client = WorkspaceClient().serving_endpoints.get_open_ai_client()

moi = WorkspaceClient().current_user.me().user_name
mlflow.set_experiment(f"/Users/{moi}/finrequest_evaluation")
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

# COMMAND ----------

# MAGIC %md
# MAGIC ### Vérification du jeu de questions
# MAGIC Avant d'interroger les modèles : les valeurs gold attendues existent-elles, et les faits
# MAGIC attendus figurent-ils dans les passages indexés (`fact_checks`) ? Une ligne « NON »
# MAGIC signale une question à corriger : l'agent ne peut pas trouver ce qui n'est pas indexé.

# COMMAND ----------

lignes = []
for q in QUESTIONS:
    for key in q.indicators:
        lignes.append({"question": q.id, "controle": f"gold {key}", "present": key in GOLD_VALUES})
    for fc in q.fact_checks:
        n = spark.sql(
            f"""SELECT COUNT(*) AS n FROM {catalog}.finrequest_silver.filing_chunks
                WHERE ticker = :t AND fiscal_year = :y AND lower(text) LIKE lower(:p)""",
            args={"t": fc["ticker"], "y": int(fc["year"]), "p": f"%{fc['phrase']}%"},
        ).first().n
        lignes.append(
            {"question": q.id, "controle": f"texte {fc['ticker']} {fc['year']} « {fc['phrase']} »",
             "present": n > 0}
        )
gold_absent = [l["controle"] for l in lignes if l["controle"].startswith("gold") and not l["present"]]
if lignes:
    controles = pd.DataFrame(lignes)
    controles["present"] = controles["present"].map({True: "oui", False: "NON"})
    display(controles)
else:
    print("Rien à vérifier pour ces questions (ni valeur gold ni fait attendu).")
# B13.1 : une valeur gold attendue absente fausse la mesure (q06 attendait la provision de
# Capital One, absente de gold) : on s'arrête avant d'interroger les modèles.
if gold_absent:
    raise ValueError(f"Valeurs gold attendues absentes, corriger le jeu : {gold_absent}")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Les juges
# MAGIC **Les chiffres sont vérifiés par le code, le texte par les juges.** `Correctness` compare
# MAGIC la réponse aux faits attendus **en mots** (jamais de valeur chiffrée) ; une question
# MAGIC purement chiffrée n'a pas de juge. « Ancrage » ne juge que les réponses qui citent des
# MAGIC passages : il reçoit le texte des passages cités et la réponse sans ses citations
# MAGIC `[XBRL:…]`.

# COMMAND ----------

exactitude = Correctness()
ancrage = Guidelines(
    name="ancrage",
    guidelines=[
        "Every figure and factual claim in the response that is followed by a passage label "
        "such as [S2] must be supported by the text of that passage, given in inputs.passages.",
        "A figure attributed to the wrong item (for example a gain presented as charge-offs, "
        "or one table line read as another) is not supported.",
    ],
)


def ask_with_retry(agent, question, essais=3, pause=30):
    """B13.1 : une indisponibilité passagère du service (503, 429) n'est pas une réponse.

    On attend puis on réessaie (2 fois) ; une autre erreur, ou un 3e échec, est notée."""
    for essai in range(1, essais + 1):
        try:
            return agent.ask(question)
        except Exception as e:
            passagere = any(t in str(e) for t in ("503", "429", "temporarily unavailable"))
            if not passagere or essai == essais:
                raise
            print(f"   service indisponible, nouvel essai dans {pause} s ({essai}/{essais - 1})")
            time.sleep(pause)


def juger(q, result, facts):
    out = {"juge_exactitude": None, "juge_exactitude_explication": "",
           "juge_ancrage": None, "juge_ancrage_explication": "", "juge_erreur": ""}
    try:
        if facts:
            f = exactitude(
                inputs={"question": q.question},
                outputs=result.answer,
                expectations={"expected_facts": facts},
            )
            out["juge_exactitude"] = str(f.value).lower() == "yes"
            out["juge_exactitude_explication"] = f.rationale or ""
        cites = result.cited_sources()
        if cites:
            f = ancrage(
                inputs={"question": q.question,
                        "passages": {lb: s.get("text") for lb, s in cites.items()}},
                # B13 : sans les citations [XBRL:…] (chiffres de la table gold, vérifiés par
                # le code), que le juge prenait pour des affirmations non appuyées.
                outputs=without_xbrl(result.answer),
            )
            out["juge_ancrage"] = str(f.value).lower() == "yes"
            out["juge_ancrage_explication"] = f.rationale or ""
    except Exception as e:  # un juge en panne ne doit pas arrêter l'évaluation
        out["juge_erreur"] = f"{type(e).__name__}: {e}"[:500]
    return out

# COMMAND ----------

# MAGIC %md
# MAGIC ### Évaluation
# MAGIC Un run MLflow par modèle. Chaque réponse est tracée (outils, passages, réponse).

# COMMAND ----------

EVALUATION_ID = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
rows = []
for model in MODELES:
    agent = make_agent(model)
    with mlflow.start_run(run_name=f"{model.replace('databricks-', '')} {EVALUATION_ID}"):
        mlflow.log_params({"modele": model, "questions": len(QUESTIONS), "repetitions": REPETITIONS})
        for q in QUESTIONS:
            facts = expected_facts(q)
            for rep in range(1, REPETITIONS + 1):
                row = {"evaluation_id": EVALUATION_ID, "modele": model.replace("databricks-", ""),
                       "question_id": q.id, "categorie": q.category, "repetition": rep,
                       "question": q.question, "reponse": "", "erreur": ""}
                t0 = time.time()
                try:
                    result = ask_with_retry(agent, q.question)
                    row["secondes"] = round(time.time() - t0, 1)
                    row["reponse"] = result.answer
                    v = verify(result.answer, result.indicators, result.sources)
                    row.update(score(q, result, v, GOLD_VALUES))
                    if JUGES:
                        row.update(juger(q, result, facts))
                except Exception as e:
                    row["secondes"] = round(time.time() - t0, 1)
                    row["erreur"] = f"{type(e).__name__}: {e}"[:500]
                rows.append(row)
                print(f"{model[11:25]:14} {q.id} #{rep} {row['secondes']:>5}s "
                      f"fiable={row.get('fiable')} valeurs={row.get('valeurs_ok')} "
                      f"juge={row.get('juge_exactitude')} {row['erreur'][:60]}")
        modele = pd.DataFrame([r for r in rows if r["modele"] == model.replace("databricks-", "")])
        for col in SUMMARY_COLUMNS:
            if col in modele and modele[col].notna().any():
                mlflow.log_metric(col, float(modele[col].dropna().astype(float).mean()))
        mlflow.log_metric("secondes_moyennes", float(modele["secondes"].mean()))
        mlflow.log_table(modele.astype(str), "evaluation.json")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Réussite d'une réponse
# MAGIC Une réponse **réussit** si aucune mesure applicable n'échoue : citations fiables, valeurs
# MAGIC attendues présentes, montants des passages retrouvés, pourcentages justes, refus correct,
# MAGIC pas de refus à tort, bonne langue, année précisée, et juge d'exactitude favorable.

# COMMAND ----------

df = pd.DataFrame(rows)
for col in SUMMARY_COLUMNS:
    if col not in df:
        df[col] = None


def applicable(x):
    """Mesure renseignée (ni None ni NaN) : pandas peut changer True en numpy.bool_."""
    return x is not None and not (isinstance(x, float) and pd.isna(x))


def faux(x):
    return applicable(x) and not bool(x)


def reussite(r):
    if r["erreur"]:
        return False
    echecs = [
        faux(r["fiable"]),
        faux(r["valeurs_ok"]),
        faux(r["montants_ok"]),
        applicable(r.get("pourcentages_faux")) and r["pourcentages_faux"] > 0,
        faux(r["refus_ok"]),
        applicable(r["refus_a_tort"]) and bool(r["refus_a_tort"]),
        faux(r["langue_ok"]),
        faux(r["annee_precisee"]),
        faux(r["juge_exactitude"]),
    ]
    return not any(echecs)


df["reussite"] = df.apply(reussite, axis=1)


def taux(g):
    out = {"reponses": len(g), "reussite_%": round(100 * g["reussite"].mean())}
    for col in SUMMARY_COLUMNS:
        s = g[col].dropna()
        out[f"{col}_%"] = round(100 * s.astype(float).mean()) if len(s) else None
    out["secondes"] = round(g["secondes"].mean(), 1)
    return pd.Series(out)


print("Par modèle (refus_a_tort : plus bas = mieux ; les autres : plus haut = mieux)")
display(df.groupby("modele").apply(taux, include_groups=False).reset_index())
print("Par modèle et par catégorie")
display(df.groupby(["modele", "categorie"]).apply(taux, include_groups=False).reset_index())

# COMMAND ----------

# MAGIC %md
# MAGIC ### Stabilité : réussite de chaque question sur les répétitions
# MAGIC 100 = réussie à chaque fois ; une valeur intermédiaire = le modèle ne répond pas deux fois
# MAGIC pareil.

# COMMAND ----------

display(
    df.pivot_table(index=["question_id", "categorie"], columns="modele", values="reussite",
                   aggfunc=lambda s: round(100 * s.mean()))
    .reset_index()
)

# COMMAND ----------

# MAGIC %md
# MAGIC ### Les échecs, à relire
# MAGIC Pour chaque réponse qui échoue : les mesures en cause, les montants absents des passages,
# MAGIC les pourcentages faux et l'explication des juges.

# COMMAND ----------

colonnes = ["modele", "question_id", "repetition", "fiable", "valeurs_ok", "montants_ok",
            "detail_montants", "detail_pourcentages", "refus_ok", "refus_a_tort", "langue_ok",
            "juge_exactitude", "juge_exactitude_explication", "juge_ancrage",
            "juge_ancrage_explication", "juge_erreur", "erreur", "reponse"]
echecs = df.loc[~df["reussite"], [c for c in colonnes if c in df]]
if echecs.empty:
    # display() refuse un tableau vide (CANNOT_INFER_EMPTY_SCHEMA, B11.2).
    print(f"Aucun échec sur {len(df)} réponse(s).")
else:
    display(echecs)

# COMMAND ----------

# MAGIC %md
# MAGIC ### Enregistrement
# MAGIC Une ligne par réponse dans `finrequest_gold.agent_evaluation` (ajout : les évaluations
# MAGIC successives se distinguent par `evaluation_id`). Les mesures oui / non sont enregistrées
# MAGIC en 1 / 0 (vide si la mesure ne s'applique pas).

# COMMAND ----------

TEXTE = ["evaluation_id", "modele", "question_id", "categorie", "question", "reponse", "erreur",
         "gold_manquant", "detail_montants", "detail_pourcentages", "juge_exactitude_explication",
         "juge_ancrage_explication", "juge_erreur"]
table = df.copy()
for col in ["detail_montants", "detail_pourcentages"]:
    if col in table:
        table[col] = table[col].map(
            lambda x: json.dumps(x, ensure_ascii=False) if isinstance(x, list) else ""
        )
for col in SUMMARY_COLUMNS + ["reussite"]:
    table[col] = table[col].map(lambda x: float(bool(x)) if applicable(x) else None)
# Types imposés : une colonne entièrement vide n'a pas de type pour Spark.
for col in table.columns:
    if col in TEXTE:
        table[col] = table[col].map(lambda x: "" if not applicable(x) else str(x))
    else:
        table[col] = pd.to_numeric(table[col], errors="coerce").astype("float64")
(
    spark.createDataFrame(table)
    .write.mode("append")
    .option("mergeSchema", "true")
    .saveAsTable(f"{catalog}.finrequest_gold.agent_evaluation")
)
print(f"{len(table)} lignes ajoutées à {catalog}.finrequest_gold.agent_evaluation ({EVALUATION_ID})")
