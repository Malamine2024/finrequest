import pandas as pd
import pytest

from finrequest.config import load_yaml
from finrequest.gold import annual_indicators, coverage, fiscal_year_ends

INDICATORS = [
    {"id": "total_assets", "name": "Actif total", "period": "instant", "concepts": ["Assets"]},
    {
        "id": "revenue",
        "name": "Revenus",
        "period": "duration",
        "concepts": ["Revenues", "RevenuesNetOfInterestExpense"],
    },
    {
        "id": "shares_outstanding",
        "name": "Actions en circulation",
        "period": "instant",
        "concepts": ["EntityCommonStockSharesOutstanding"],
    },
]


def fact(cik, concept, end, value, start=None, form="10-K", filed="2024-02-20", accn="A1"):
    return {
        "cik": cik,
        "entity_name": f"CO {cik}",
        "concept": concept,
        "unit": "USD",
        "period_start": start,
        "period_end": end,
        "value": value,
        "form": form,
        "filed": filed,
        "accession": accn,
    }


@pytest.fixture
def facts():
    return pd.DataFrame(
        [
            # Entreprise 1 : « Revenues » en 2023, seulement l'alternative en 2022
            fact(1, "Revenues", "2023-12-31", 100.0, start="2023-01-01"),
            fact(1, "RevenuesNetOfInterestExpense", "2023-12-31", 95.0, start="2023-01-01"),
            fact(1, "RevenuesNetOfInterestExpense", "2022-12-31", 90.0, start="2022-01-01"),
            # Trimestre : ne doit pas compter comme exercice
            fact(1, "Revenues", "2023-09-30", 26.0, start="2023-07-01", form="10-Q"),
            # Actif de fin d'exercice 2022, redéclaré dans un 10-Q (après déduplication)
            fact(1, "Assets", "2022-12-31", 1000.0, form="10-Q", filed="2023-05-01"),
            fact(1, "Assets", "2023-12-31", 1100.0),
            # Actif de fin de trimestre : exclu
            fact(1, "Assets", "2023-09-30", 1050.0, form="10-Q"),
            # Page couverture : 31 janv. 2024 → exercice 2023 ; 30 juin 2023 → trop loin de 2022
            fact(1, "EntityCommonStockSharesOutstanding", "2024-01-31", 50.0),
            fact(1, "EntityCommonStockSharesOutstanding", "2023-06-30", 49.0, form="10-Q"),
        ]
    )


def by_key(gold):
    return {(r.indicator_id, r.fiscal_year): r for r in gold.itertuples()}


def test_fiscal_year_ends_from_annual_durations(facts):
    ends = fiscal_year_ends(facts)
    assert ends["fiscal_year_end"].dt.strftime("%Y-%m-%d").tolist() == ["2022-12-31", "2023-12-31"]


def test_concept_preference_and_fallback(facts):
    g = by_key(annual_indicators(facts, INDICATORS))
    assert g[("revenue", 2023)].value == 100.0
    assert g[("revenue", 2023)].concept_used == "Revenues"
    assert g[("revenue", 2022)].value == 90.0
    assert g[("revenue", 2022)].concept_used == "RevenuesNetOfInterestExpense"
    assert g[("revenue", 2022)].concept_rank == 1


def test_quarterly_values_excluded(facts):
    gold = annual_indicators(facts, INDICATORS)
    assert 26.0 not in gold["value"].tolist()
    assert 1050.0 not in gold["value"].tolist()


def test_year_end_instant_kept_even_from_10q(facts):
    g = by_key(annual_indicators(facts, INDICATORS))
    assert g[("total_assets", 2022)].value == 1000.0
    assert g[("total_assets", 2023)].value == 1100.0


def test_cover_page_shares_mapped_to_previous_year_end(facts):
    g = by_key(annual_indicators(facts, INDICATORS))
    assert g[("shares_outstanding", 2023)].value == 50.0
    assert g[("shares_outstanding", 2023)].fiscal_year_end == "2023-12-31"
    assert ("shares_outstanding", 2022) not in g  # 30 juin 2023 : plus de 120 jours après


def test_one_row_per_company_year_indicator(facts):
    gold = annual_indicators(facts, INDICATORS)
    assert not gold.duplicated(["cik", "fiscal_year", "indicator_id"]).any()
    assert len(gold) == 5


def test_coverage(facts):
    cov = coverage(annual_indicators(facts, INDICATORS), INDICATORS).set_index("indicator_id")
    assert cov.loc["revenue", "coverage"] == 1.0
    assert cov.loc["shares_outstanding", "coverage"] == 0.5


def test_empty_input():
    empty = pd.DataFrame(columns=list(fact(1, "x", "2023-12-31", 0).keys()))
    assert annual_indicators(empty, INDICATORS).empty


def test_real_indicator_config_runs(facts):
    indicators = load_yaml("indicators.yml")["indicators"]
    gold = annual_indicators(facts, indicators)
    assert set(gold["indicator_id"]) == {"total_assets", "revenue", "shares_outstanding"}


def test_balance_sheet_check():
    from finrequest.gold import balance_sheet_check

    rows = []
    for year, assets, liab, equity in [(2022, 100.0, 90.0, 10.0), (2023, 100.0, 80.0, 10.0)]:
        for ind, val in [
            ("total_assets", assets),
            ("total_liabilities", liab),
            ("shareholders_equity", equity),
        ]:
            rows.append(
                {
                    "cik": 1,
                    "entity_name": "CO",
                    "fiscal_year": year,
                    "indicator_id": ind,
                    "value": val,
                }
            )
    check = balance_sheet_check(pd.DataFrame(rows)).set_index("fiscal_year")
    assert bool(check.loc[2022, "passed"]) is True
    assert bool(check.loc[2023, "passed"]) is False
    assert check.loc[2023, "gap_ratio"] == 0.1
