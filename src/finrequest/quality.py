"""Déduplication et contrôles de qualité de la couche silver.

Écrit en pandas pour être testable sans Spark ; le notebook silver l'applique
aux données d'une trentaine d'entreprises, ce qui tient en mémoire.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd

PERIOD_KEY = ["cik", "taxonomy", "concept", "unit", "period_start", "period_end"]
REQUIRED = ["cik", "concept", "unit", "period_end", "value", "form", "filed", "accession"]

# Seuls les rapports financiers périodiques font foi pour les états financiers.
# D'autres dépôts étiquettent aussi des chiffres en XBRL, parfois avec une autre
# échelle : depuis 2023, la circulaire de sollicitation de procurations (DEF 14A)
# reprend le résultat net dans son tableau « rémunération et performance »,
# souvent en millions. Exemple réel : Schwab 2023, 5 067 M$ déclaré 5,067 M$.
FINANCIAL_STATEMENT_FORMS = {
    "10-K",
    "10-K/A",
    "10-KT",
    "10-KT/A",
    "10-Q",
    "10-Q/A",
    "20-F",
    "20-F/A",
    "40-F",
    "40-F/A",
}


def keep_financial_statement_forms(facts: pd.DataFrame) -> pd.DataFrame:
    """Écarte les faits issus d'autres dépôts que les rapports financiers périodiques."""
    return facts[facts["form"].isin(FINANCIAL_STATEMENT_FORMS)].reset_index(drop=True)


def deduplicate(facts: pd.DataFrame) -> pd.DataFrame:
    """Un même fait est redéclaré dans plusieurs dépôts (ex. l'actif 2022 réapparaît
    dans le 10-K 2023 comme chiffre comparatif). On garde la déclaration la plus
    récente pour chaque période, ce qui intègre aussi les retraitements."""
    ordered = facts.sort_values(["filed", "accession"], ascending=[False, False])
    key = ordered[PERIOD_KEY].fillna("")  # period_start est vide pour les faits instantanés
    return ordered.loc[~key.duplicated()].sort_index().reset_index(drop=True)


@dataclass
class CheckResult:
    check: str
    failed_rows: int
    total_rows: int
    passed: bool
    detail: str = ""


def run_checks(facts: pd.DataFrame) -> list[CheckResult]:
    """Contrôles de qualité ; chaque résultat devient une ligne du rapport."""
    total = len(facts)
    results: list[CheckResult] = []

    for column in REQUIRED:
        missing = int(facts[column].isna().sum())
        results.append(CheckResult(f"not_null:{column}", missing, total, missing == 0))

    start = pd.to_datetime(facts["period_start"], errors="coerce")
    end = pd.to_datetime(facts["period_end"], errors="coerce")
    inverted = int((start > end).sum())
    results.append(CheckResult("period_start<=period_end", inverted, total, inverted == 0))

    unparsable = int((end.isna() & facts["period_end"].notna()).sum())
    results.append(CheckResult("period_end_is_date", unparsable, total, unparsable == 0))

    filed = pd.to_datetime(facts["filed"], errors="coerce")
    filed_before_end = int((filed < end).sum())
    results.append(
        CheckResult(
            "filed>=period_end",
            filed_before_end,
            total,
            filed_before_end == 0,
            "un dépôt ne peut pas précéder la fin de la période qu'il décrit",
        )
    )

    other_forms = int((~facts["form"].isin(FINANCIAL_STATEMENT_FORMS)).sum())
    results.append(
        CheckResult(
            "financial_statement_forms_only",
            other_forms,
            total,
            other_forms == 0,
            "faits issus d'autres dépôts que 10-K, 10-Q, 20-F ou 40-F",
        )
    )

    dupes = int(facts[PERIOD_KEY].fillna("").duplicated().sum())
    results.append(CheckResult("unique_period_key", dupes, total, dupes == 0))

    usd = facts[facts["unit"] == "USD"]
    negative_assets = int(((usd["concept"] == "Assets") & (usd["value"] < 0)).sum())
    results.append(CheckResult("assets_non_negative", negative_assets, total, negative_assets == 0))

    return results


def checks_to_frame(results: list[CheckResult]) -> pd.DataFrame:
    return pd.DataFrame([asdict(r) for r in results])


def to_records(df: pd.DataFrame) -> list[dict]:
    """Lignes prêtes pour spark.createDataFrame : les NaN de pandas deviennent None (NULL).

    Sans cela, un NaN dans une colonne texte arrive dans Spark comme la chaîne « nan ».
    Les entiers de pandas (numpy) sont aussi ramenés en types Python.
    """
    clean = df.astype(object).where(df.notna(), None)
    records = clean.to_dict("records")
    for row in records:
        for key, value in row.items():
            if hasattr(value, "item"):  # numpy.int64, numpy.float64, numpy.bool_
                row[key] = value.item()
    return records
