"""Crée une base DuckDB avec des données d'exemple dans le schéma raw, pour exécuter
le projet dbt sans Snowflake (CI GitHub Actions, essais locaux).

Les tables ont les mêmes colonnes que FINREQUEST.RAW. Les valeurs sont inventées mais
cohérentes : 30 entreprises (18 banques, 12 assureurs), 3 exercices, identité comptable
respectée, un dividende en CHF et un BPA « pure » (comme Chubb et Travelers), une évaluation
complète de l'agent (60 et 50 réussites sur 63) et une partielle.

Usage : python ci/donnees_exemple.py [chemin.duckdb]   (défaut : target/finrequest.duckdb)
"""

from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

import duckdb
import pandas as pd

YEARS = [2022, 2023, 2024]
BANK_ONLY = {"deposits", "net_interest_income", "credit_loss_provision"}
INSURANCE_ONLY = {"premiums_earned"}
UNITS = {
    "eps_basic": "USD/shares",
    "eps_diluted": "USD/shares",
    "dividends_per_share": "USD/shares",
    "shares_outstanding": "shares",
}
CATEGORIES = (
    ["chiffre"] * 5
    + ["comparaison"] * 3
    + ["variation"] * 3
    + ["risque"] * 3
    + ["evenement"] * 2
    + ["hors_perimetre"] * 3
    + ["cas_limite"] * 2
)
GPT, LLAMA = "databricks-gpt-oss-120b", "databricks-meta-llama-3-3-70b-instruct"


def companies() -> list[tuple[str, str]]:
    return [(f"B{i:02d}", "bank") for i in range(18)] + [
        (f"I{i:02d}", "insurance") for i in range(12)
    ]


def indicators_rows() -> pd.DataFrame:
    rows = []
    for n, (ticker, sector) in enumerate(companies()):
        for y in YEARS:
            g = 1 + 0.05 * (y - YEARS[0])
            assets = (100 + 10 * n) * 1e9 * g
            equity = assets * 0.1
            values = {
                "total_assets": assets,
                "total_liabilities": assets - equity,
                "shareholders_equity": equity,
                "total_equity": equity,
                "temporary_equity": 0.0,
                "cash": assets * 0.05,
                "revenue": assets * 0.06,
                "net_income": equity * 0.11 * g,
                "eps_basic": 5.0 * g,
                "eps_diluted": 4.9 * g,
                "dividends_per_share": 1.5,
                "shares_outstanding": 1e9,
                "deposits": assets * 0.7,
                "net_interest_income": assets * 0.025,
                "credit_loss_provision": assets * 0.003,
                "premiums_earned": assets * 0.2,
            }
            for ind, value in values.items():
                if (ind in BANK_ONLY and sector != "bank") or (
                    ind in INSURANCE_ONLY and sector != "insurance"
                ):
                    continue
                rows.append(
                    {
                        "cik": 1000 + n,
                        "entity_name": f"Entreprise {ticker}",
                        "fiscal_year": y,
                        "fiscal_year_end": date(y, 12, 31),
                        "indicator_id": ind,
                        "indicator_name": ind.replace("_", " ").title(),
                        "value": value,
                        "unit": UNITS.get(ind, "USD"),
                        "concept_used": f"us-gaap:{ind}",
                        "concept_rank": 1,
                        "concept_fallback": False,
                        "accession": f"0000-{y}-{n}",
                        "filed": date(y + 1, 2, 15),
                        "ticker": ticker,
                        "sector": sector,
                        "processed_at": datetime(2026, 12, 12),
                    }
                )
    df = pd.DataFrame(rows)
    # Particularités réelles des déclarations, pour tester leur traitement :
    # dividende en francs suisses (comme Chubb) et bénéfice par action étiqueté « pure »
    # (comme Travelers).
    chf = (
        (df.ticker == "I00") & (df.fiscal_year == 2022) & (df.indicator_id == "dividends_per_share")
    )
    df.loc[chf, "unit"] = "CHF"
    pure = (df.ticker == "I01") & (df.fiscal_year == 2023) & (df.indicator_id == "eps_basic")
    df.loc[pure, "unit"] = "pure"
    return df


def evaluation_rows() -> pd.DataFrame:
    rows = []

    def add(evaluation_id, modele, successes, questions=21, repetitions=3):
        k = 0
        for q in range(questions):
            for r in range(1, repetitions + 1):
                rows.append(
                    {
                        "evaluation_id": evaluation_id,
                        "modele": modele,
                        "question_id": f"q{q + 1:02d}",
                        "categorie": CATEGORIES[q],
                        "repetition": float(r),
                        "question": "…",
                        "reponse": "…",
                        "erreur": "",
                        "secondes": 7.0,
                        "fiable": 1.0,
                        "valeurs_ok": 1.0,
                        "montants_ok": None,
                        "pourcentages_faux": 0.0,
                        "refus_ok": None,
                        "refus_a_tort": 0.0,
                        "langue_ok": 1.0,
                        "annee_precisee": 1.0,
                        "juge_exactitude": 1.0,
                        "juge_ancrage": 1.0,
                        "recherches": 2.0,
                        "relance": 0.0,
                        "reussite": 1.0 if k < successes else 0.0,
                        "resultat_json": "{}",
                    }
                )
                k += 1

    add("2026-12-11 15:00", GPT, 60)
    add("2026-12-11 15:00", LLAMA, 50)
    add("2026-12-11 16:00", GPT, 2, questions=3, repetitions=1)  # essai partiel, plus récent
    return pd.DataFrame(rows)


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "target/finrequest.duckdb")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    ind = indicators_rows()
    keys = ind[["ticker", "fiscal_year", "cik", "entity_name"]].drop_duplicates()
    tables = {
        "annual_indicators": ind,
        "indicator_coverage": pd.DataFrame(
            {
                "indicator_id": ind["indicator_id"].unique(),
                "indicator_name": "x",
                "scope": "all",
                "company_years": 90,
                "total_company_years": 90,
                "coverage": 1.0,
            }
        ),
        "balance_sheet_check": keys.assign(gap_ratio=0.0, passed=True),
        "plausibility_flags": pd.DataFrame(
            [
                {
                    "cik": 1000,
                    "ticker": "B00",
                    "entity_name": "Entreprise B00",
                    "indicator_id": "net_income",
                    "fiscal_year": 2023,
                    "value": 1.0,
                    "previous_value": 20.0,
                    "ratio": 20.0,
                    "concept_used": "a",
                    "previous_concept": "b",
                    "reason": "variation",
                }
            ]
        ),
        "agent_evaluation": evaluation_rows(),
    }
    con = duckdb.connect(str(path))
    con.execute("create schema raw")
    for name, df in tables.items():
        con.register("df", df)
        con.execute(f"create table raw.{name} as select * from df")
        con.unregister("df")
    con.close()
    print(f"Base d'exemple créée : {path} ({', '.join(tables)})")


if __name__ == "__main__":
    main()
