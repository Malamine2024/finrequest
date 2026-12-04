"""Couche gold : un indicateur annuel par entreprise et par exercice.

Règles :
- Fin d'exercice : les dates de fin des faits « durée » d'environ un an
  (entre 350 et 380 jours). On ne filtre pas sur le formulaire (10-K, 10-Q) :
  après déduplication, l'actif de fin d'année peut venir d'un 10-Q qui le
  redéclare comme comparatif, avec la même valeur.
- Indicateur « durée » (revenus, résultat net…) : le fait annuel qui se termine
  à la fin d'exercice.
- Indicateur « instant » (actif, capitaux propres…) : le fait daté de la fin
  d'exercice.
- Exception : les actions en circulation (page couverture du 10-K) sont datées
  quelques semaines après la fin d'exercice ; on les rattache à la fin
  d'exercice qui précède, dans un délai de 120 jours.
- Plusieurs concepts XBRL possibles : on prend le premier disponible, dans
  l'ordre de préférence de config/indicators.yml, et on garde la trace du
  concept retenu.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

ANNUAL_MIN_DAYS = 350
ANNUAL_MAX_DAYS = 380
COVER_PAGE_MAX_LAG_DAYS = 120
COVER_PAGE_CONCEPTS = {"EntityCommonStockSharesOutstanding"}

GOLD_COLUMNS = [
    "cik",
    "entity_name",
    "fiscal_year",
    "fiscal_year_end",
    "indicator_id",
    "indicator_name",
    "value",
    "unit",
    "concept_used",
    "concept_rank",
    "accession",
    "filed",
]


def _prepare(facts: pd.DataFrame) -> pd.DataFrame:
    df = facts.copy()
    df["period_start"] = pd.to_datetime(df["period_start"], errors="coerce")
    df["period_end"] = pd.to_datetime(df["period_end"], errors="coerce")
    df["duration_days"] = (df["period_end"] - df["period_start"]).dt.days
    return df


def fiscal_year_ends(facts: pd.DataFrame) -> pd.DataFrame:
    """Les fins d'exercice de chaque entreprise : (cik, fiscal_year_end)."""
    df = _prepare(facts)
    annual = df[df["duration_days"].between(ANNUAL_MIN_DAYS, ANNUAL_MAX_DAYS)]
    return (
        annual[["cik", "period_end"]]
        .drop_duplicates()
        .rename(columns={"period_end": "fiscal_year_end"})
        .sort_values(["cik", "fiscal_year_end"])
        .reset_index(drop=True)
    )


def _candidates(
    df: pd.DataFrame, year_ends: pd.DataFrame, indicator: dict[str, Any]
) -> pd.DataFrame:
    """Faits qui peuvent porter l'indicateur, rattachés à une fin d'exercice."""
    concepts = indicator["concepts"]
    rows = df[df["concept"].isin(concepts)]

    if indicator["period"] == "duration":
        rows = rows[rows["duration_days"].between(ANNUAL_MIN_DAYS, ANNUAL_MAX_DAYS)]
        rows = rows.assign(fiscal_year_end=rows["period_end"])
    elif set(concepts) & COVER_PAGE_CONCEPTS:
        rows = rows[rows["period_start"].isna()].sort_values("period_end")
        rows = pd.merge_asof(
            rows,
            year_ends.sort_values("fiscal_year_end"),
            left_on="period_end",
            right_on="fiscal_year_end",
            by="cik",
            direction="backward",
            tolerance=pd.Timedelta(days=COVER_PAGE_MAX_LAG_DAYS),
        )
        rows = rows.dropna(subset=["fiscal_year_end"])
        # Plusieurs dates de couverture possibles pour un même exercice : la plus proche.
        rows = rows.sort_values("period_end").drop_duplicates(["cik", "concept", "fiscal_year_end"])
    else:
        rows = rows[rows["period_start"].isna()]
        rows = rows.assign(fiscal_year_end=rows["period_end"])

    rows = rows.merge(year_ends, on=["cik", "fiscal_year_end"], how="inner")
    rank = {concept: i for i, concept in enumerate(concepts)}
    return rows.assign(
        concept_rank=rows["concept"].map(rank),
        indicator_id=indicator["id"],
        indicator_name=indicator["name"],
    )


def annual_indicators(facts: pd.DataFrame, indicators: list[dict[str, Any]]) -> pd.DataFrame:
    """Table gold : une ligne par (entreprise, exercice, indicateur)."""
    df = _prepare(facts)
    year_ends = fiscal_year_ends(facts)
    parts = [_candidates(df, year_ends, ind) for ind in indicators]
    parts = [p for p in parts if not p.empty]
    if not parts:
        return pd.DataFrame(columns=GOLD_COLUMNS)

    candidates = pd.concat(parts, ignore_index=True)
    best = (
        candidates.sort_values(["concept_rank", "filed"], ascending=[True, False])
        .drop_duplicates(["cik", "fiscal_year_end", "indicator_id"])
        .rename(columns={"concept": "concept_used"})
    )
    best["fiscal_year"] = best["fiscal_year_end"].dt.year
    # Exercice qui finit en janvier (ex. 31 janv. 2024) : il couvre surtout l'année précédente.
    best.loc[best["fiscal_year_end"].dt.month <= 2, "fiscal_year"] -= 1
    best["fiscal_year_end"] = best["fiscal_year_end"].dt.date.astype(str)
    best["filed"] = pd.to_datetime(best["filed"]).dt.date.astype(str)
    return (
        best[GOLD_COLUMNS]
        .sort_values(["cik", "indicator_id", "fiscal_year"])
        .reset_index(drop=True)
    )


def coverage(gold: pd.DataFrame, indicators: list[dict[str, Any]]) -> pd.DataFrame:
    """Part des (entreprise, exercice) qui ont chaque indicateur : repère les trous."""
    pairs = gold[["cik", "fiscal_year"]].drop_duplicates()
    total = len(pairs)
    counts = gold.groupby("indicator_id").size()
    return pd.DataFrame(
        [
            {
                "indicator_id": ind["id"],
                "indicator_name": ind["name"],
                "company_years": int(counts.get(ind["id"], 0)),
                "total_company_years": total,
                "coverage": round(counts.get(ind["id"], 0) / total, 3) if total else 0.0,
            }
            for ind in indicators
        ]
    )


def balance_sheet_check(gold: pd.DataFrame, tolerance: float = 0.01) -> pd.DataFrame:
    """Vérifie l'identité comptable actif = passif + capitaux propres, par exercice.

    Contrôle non bloquant : un écart signale souvent un concept mal choisi
    (capitaux propres sans la part des minoritaires, passif total non déclaré…).
    """
    wide = gold.pivot_table(
        index=["cik", "entity_name", "fiscal_year"],
        columns="indicator_id",
        values="value",
        aggfunc="first",
    )
    needed = ["total_assets", "total_liabilities", "shareholders_equity"]
    if not set(needed) <= set(wide.columns):
        return pd.DataFrame(columns=["cik", "entity_name", "fiscal_year", "gap_ratio", "passed"])
    wide = wide.dropna(subset=needed).reset_index()
    gap = wide["total_assets"] - (wide["total_liabilities"] + wide["shareholders_equity"])
    wide["gap_ratio"] = (gap / wide["total_assets"]).abs().round(4)
    wide["passed"] = wide["gap_ratio"] <= tolerance
    return wide[["cik", "entity_name", "fiscal_year", "gap_ratio", "passed"]]
