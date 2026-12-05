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
- Fins d'exercice voisines : deux fins à moins de 7 jours d'écart (ex. Goldman
  Sachs 2008 : 28 et 30 novembre) désignent le même exercice ; on garde celle
  qui porte le plus de faits, et tous les faits y sont rattachés.
- Plusieurs concepts XBRL possibles : pour que la série d'une entreprise garde
  une même définition d'une année à l'autre, on choisit un « concept de série »
  par entreprise et par indicateur : celui qui couvre le plus d'exercices (à
  égalité, le premier dans l'ordre de data/indicators.yml). Un exercice où il
  manque prend le meilleur concept disponible, marqué concept_fallback = True.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

ANNUAL_MIN_DAYS = 350
ANNUAL_MAX_DAYS = 380
COVER_PAGE_MAX_LAG_DAYS = 120
YEAR_END_TOLERANCE_DAYS = 7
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
    "concept_fallback",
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
    """Les fins d'exercice de chaque entreprise : (cik, fiscal_year_end).

    Les dates à moins de YEAR_END_TOLERANCE_DAYS d'écart sont regroupées : on
    garde, pour chaque groupe, la date qui porte le plus de faits annuels.
    """
    df = _prepare(facts)
    annual = df[df["duration_days"].between(ANNUAL_MIN_DAYS, ANNUAL_MAX_DAYS)]
    counts = (
        annual.groupby(["cik", "period_end"])
        .size()
        .rename("n")
        .reset_index()
        .sort_values(["cik", "period_end"])
    )
    tolerance = pd.Timedelta(days=YEAR_END_TOLERANCE_DAYS)
    gap = counts.groupby("cik")["period_end"].diff()
    counts["group"] = (gap.isna() | (gap > tolerance)).cumsum()
    best = counts.sort_values(["group", "n", "period_end"], ascending=[True, False, False])
    return (
        best.drop_duplicates("group")[["cik", "period_end"]]
        .rename(columns={"period_end": "fiscal_year_end"})
        .sort_values(["cik", "fiscal_year_end"])
        .reset_index(drop=True)
    )


def _attach_year_end(
    rows: pd.DataFrame, year_ends: pd.DataFrame, direction: str, max_days: int
) -> pd.DataFrame:
    """Rattache chaque fait à une fin d'exercice proche (merge_asof par entreprise)."""
    if rows.empty:
        return rows.assign(fiscal_year_end=pd.Series(dtype="datetime64[ns]"))
    attached = pd.merge_asof(
        rows.sort_values("period_end"),
        year_ends.sort_values("fiscal_year_end"),
        left_on="period_end",
        right_on="fiscal_year_end",
        by="cik",
        direction=direction,
        tolerance=pd.Timedelta(days=max_days),
    )
    return attached.dropna(subset=["fiscal_year_end"])


def _candidates(
    df: pd.DataFrame, year_ends: pd.DataFrame, indicator: dict[str, Any]
) -> pd.DataFrame:
    """Faits qui peuvent porter l'indicateur, rattachés à une fin d'exercice."""
    concepts = indicator["concepts"]
    rows = df[df["concept"].isin(concepts)]

    if indicator["period"] == "duration":
        rows = rows[rows["duration_days"].between(ANNUAL_MIN_DAYS, ANNUAL_MAX_DAYS)]
        rows = _attach_year_end(rows, year_ends, "nearest", YEAR_END_TOLERANCE_DAYS)
    elif set(concepts) & COVER_PAGE_CONCEPTS:
        rows = rows[rows["period_start"].isna()]
        rows = _attach_year_end(rows, year_ends, "backward", COVER_PAGE_MAX_LAG_DAYS)
    else:
        rows = rows[rows["period_start"].isna()]
        rows = _attach_year_end(rows, year_ends, "nearest", YEAR_END_TOLERANCE_DAYS)

    # Plusieurs faits pour un même exercice et un même concept (dates voisines,
    # dates de couverture successives) : le plus proche de la fin d'exercice.
    rows = (
        rows.assign(_distance=(rows["period_end"] - rows["fiscal_year_end"]).abs())
        .sort_values(["_distance", "filed"], ascending=[True, False])
        .drop_duplicates(["cik", "concept", "fiscal_year_end"])
        .drop(columns="_distance")
    )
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

    # Concept de série : celui qui couvre le plus d'exercices pour l'entreprise.
    years = (
        candidates.groupby(["cik", "indicator_id", "concept", "concept_rank"])["fiscal_year_end"]
        .nunique()
        .rename("years")
        .reset_index()
        .sort_values(["years", "concept_rank"], ascending=[False, True])
        .drop_duplicates(["cik", "indicator_id"])
        .rename(columns={"concept": "series_concept"})[["cik", "indicator_id", "series_concept"]]
    )
    candidates = candidates.merge(years, on=["cik", "indicator_id"])
    candidates["concept_fallback"] = candidates["concept"] != candidates["series_concept"]

    best = (
        candidates.sort_values(
            ["concept_fallback", "concept_rank", "filed"], ascending=[True, True, False]
        )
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
    """Part des (entreprise, exercice) qui ont chaque indicateur : repère les trous.

    Un indicateur propre à un secteur (clé « sectors » dans indicators.yml) n'est
    mesuré que sur les entreprises de ce secteur : les primes acquises ne
    concernent que les assureurs. Nécessite la colonne « sector » pour en tenir compte.
    """
    pairs = gold[["cik", "fiscal_year"] + (["sector"] if "sector" in gold else [])]
    pairs = pairs.drop_duplicates(["cik", "fiscal_year"])
    rows = []
    for ind in indicators:
        scope = pairs
        sectors = ind.get("sectors")
        if sectors and "sector" in pairs:
            scope = pairs[pairs["sector"].isin(sectors)]
        have = gold[gold["indicator_id"] == ind["id"]][["cik", "fiscal_year"]].drop_duplicates()
        have = have.merge(scope[["cik", "fiscal_year"]], on=["cik", "fiscal_year"])
        total = len(scope)
        rows.append(
            {
                "indicator_id": ind["id"],
                "indicator_name": ind["name"],
                "scope": ", ".join(sectors) if sectors else "all",
                "company_years": len(have),
                "total_company_years": total,
                "coverage": round(len(have) / total, 3) if total else 0.0,
            }
        )
    return pd.DataFrame(rows)


def balance_sheet_check(gold: pd.DataFrame, tolerance: float = 0.01) -> pd.DataFrame:
    """Vérifie l'identité comptable, par exercice :

        actif = passif + capitaux propres temporaires + capitaux propres totaux

    Les capitaux propres totaux incluent la part des minoritaires (indicateur
    total_equity ; à défaut, shareholders_equity). Les capitaux propres
    temporaires (actions rachetables, fréquentes chez les assureurs) valent 0
    s'ils ne sont pas déclarés. Contrôle non bloquant : un écart signale un
    concept manquant ou mal choisi.
    """
    keys = [c for c in ["cik", "ticker", "entity_name", "fiscal_year"] if c in gold]
    columns = keys + ["gap_ratio", "passed"]
    wide = gold.assign(**{k: gold[k].fillna("") for k in keys if gold[k].dtype == object})
    wide = wide.pivot_table(index=keys, columns="indicator_id", values="value", aggfunc="first")
    if not {"total_assets", "total_liabilities"} <= set(wide.columns):
        return pd.DataFrame(columns=columns)
    equity = wide.get("total_equity", pd.Series(index=wide.index, dtype=float))
    if "shareholders_equity" in wide:
        equity = equity.fillna(wide["shareholders_equity"])
    temporary = wide.get("temporary_equity", pd.Series(0.0, index=wide.index)).fillna(0.0)
    wide = wide.assign(_equity=equity, _temporary=temporary)
    wide = wide.dropna(subset=["total_assets", "total_liabilities", "_equity"]).reset_index()
    gap = wide["total_assets"] - (wide["total_liabilities"] + wide["_temporary"] + wide["_equity"])
    assets = wide["total_assets"].where(wide["total_assets"] > 0)  # actif nul : écart indéfini
    wide["gap_ratio"] = (gap / assets).abs().round(4)
    wide["passed"] = wide["gap_ratio"] <= tolerance  # NaN → False
    return wide[columns]


PLAUSIBILITY_FACTOR = 10.0
PLAUSIBILITY_COLUMNS = [
    "cik",
    "ticker",
    "entity_name",
    "indicator_id",
    "fiscal_year",
    "value",
    "previous_value",
    "ratio",
    "concept_used",
    "previous_concept",
    "reason",
]


def plausibility_flags(gold: pd.DataFrame, factor: float = PLAUSIBILITY_FACTOR) -> pd.DataFrame:
    """Signale les valeurs invraisemblables d'une année à l'autre (contrôle non bloquant).

    - « order_of_magnitude » : même signe que l'exercice précédent, mais valeur
      multipliée ou divisée par plus de `factor`. Exemple réel : Schwab, résultat
      net passé de 3,3 G$ à 0,006 G$ à cause d'une circulaire étiquetée en millions.
      Un changement de signe (bénéfice → perte) n'est pas signalé : il est normal.
    - « concept_change » : le concept XBRL retenu change d'un exercice à l'autre ;
      la série mélange alors deux définitions (ex. trésorerie de Wells Fargo).
    """
    if gold.empty:
        return pd.DataFrame(columns=PLAUSIBILITY_COLUMNS)
    df = gold.sort_values(["cik", "indicator_id", "fiscal_year"]).copy()
    for col in ["ticker", "entity_name"]:
        if col not in df:
            df[col] = None
    group = df.groupby(["cik", "indicator_id"])
    df["previous_value"] = group["value"].shift()
    df["previous_concept"] = group["concept_used"].shift()
    df["previous_year"] = group["fiscal_year"].shift()
    consecutive = df["fiscal_year"] == df["previous_year"] + 1

    same_sign = (df["value"] * df["previous_value"]) > 0
    df["ratio"] = (df["value"] / df["previous_value"]).where(same_sign)
    jump = same_sign & ((df["ratio"] > factor) | (df["ratio"] < 1 / factor))
    concept_change = df["previous_concept"].notna() & (df["concept_used"] != df["previous_concept"])

    flags = [
        df[consecutive & jump].assign(reason="order_of_magnitude"),
        df[consecutive & concept_change].assign(reason="concept_change"),
    ]
    out = pd.concat(flags, ignore_index=True)
    out["ratio"] = out["ratio"].round(4)
    return out[PLAUSIBILITY_COLUMNS].sort_values(["reason", "cik", "indicator_id", "fiscal_year"])
