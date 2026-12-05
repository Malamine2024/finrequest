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


def test_series_concept_keeps_one_definition(facts):
    # « RevenuesNetOfInterestExpense » couvre 2022 et 2023, « Revenues » seulement 2023 :
    # la série garde le premier pour les deux années, même s'il est moins préféré.
    g = by_key(annual_indicators(facts, INDICATORS))
    assert g[("revenue", 2023)].value == 95.0
    assert g[("revenue", 2023)].concept_used == "RevenuesNetOfInterestExpense"
    assert g[("revenue", 2022)].value == 90.0
    assert not g[("revenue", 2023)].concept_fallback
    assert not g[("revenue", 2022)].concept_fallback


def test_preferred_concept_wins_a_tie_and_gaps_fall_back():
    facts = pd.DataFrame(
        [
            fact(1, "Revenues", "2022-12-31", 100.0, start="2022-01-01"),
            fact(1, "Revenues", "2023-12-31", 110.0, start="2023-01-01"),
            fact(1, "RevenuesNetOfInterestExpense", "2022-12-31", 95.0, start="2022-01-01"),
            fact(1, "RevenuesNetOfInterestExpense", "2023-12-31", 104.0, start="2023-01-01"),
            fact(1, "RevenuesNetOfInterestExpense", "2021-12-31", 90.0, start="2021-01-01"),
            fact(1, "Revenues", "2020-12-31", 80.0, start="2020-01-01"),
        ]
    )
    g = by_key(annual_indicators(facts, INDICATORS))
    # 3 exercices chacun : à égalité, le concept préféré (« Revenues ») fait la série
    assert g[("revenue", 2023)].value == 110.0
    assert not g[("revenue", 2023)].concept_fallback
    # 2021 n'a que l'autre concept : repli signalé
    assert g[("revenue", 2021)].value == 90.0
    assert g[("revenue", 2021)].concept_fallback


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


def _wide_rows(year, **values):
    return [
        {"cik": 1, "entity_name": "CO", "fiscal_year": year, "indicator_id": k, "value": v}
        for k, v in values.items()
    ]


def test_balance_sheet_check():
    from finrequest.gold import balance_sheet_check

    rows = _wide_rows(
        2022, total_assets=100.0, total_liabilities=90.0, shareholders_equity=10.0
    ) + _wide_rows(2023, total_assets=100.0, total_liabilities=80.0, shareholders_equity=10.0)
    check = balance_sheet_check(pd.DataFrame(rows)).set_index("fiscal_year")
    assert bool(check.loc[2022, "passed"]) is True
    assert bool(check.loc[2023, "passed"]) is False
    assert check.loc[2023, "gap_ratio"] == 0.1


def test_balance_sheet_uses_minority_and_temporary_equity():
    from finrequest.gold import balance_sheet_check

    # Capitaux propres du groupe 10, minoritaires 5, temporaires 3 : 82 + 3 + 15 = 100
    rows = _wide_rows(
        2023,
        total_assets=100.0,
        total_liabilities=82.0,
        shareholders_equity=10.0,
        total_equity=15.0,
        temporary_equity=3.0,
    )
    check = balance_sheet_check(pd.DataFrame(rows))
    assert bool(check.iloc[0]["passed"]) is True


def test_balance_sheet_zero_assets_is_not_infinite():
    from finrequest.gold import balance_sheet_check

    rows = _wide_rows(2008, total_assets=0.0, total_liabilities=5.0, shareholders_equity=1.0)
    check = balance_sheet_check(pd.DataFrame(rows))
    assert pd.isna(check.iloc[0]["gap_ratio"])
    assert bool(check.iloc[0]["passed"]) is False


def test_nearby_year_ends_are_merged():
    # Goldman Sachs 2008 : des faits annuels finissent le 28 nov., d'autres le 30 nov.
    facts = pd.DataFrame(
        [
            fact(7, "NetIncomeLoss", "2008-11-28", 2.0, start="2007-12-01"),
            fact(7, "Revenues", "2008-11-28", 22.0, start="2007-12-01"),
            fact(7, "Assets", "2008-11-30", 885.0),
            fact(7, "NetIncomeLoss", "2007-11-30", 11.0, start="2006-12-01"),
        ]
    )
    indicators = INDICATORS + [
        {
            "id": "net_income",
            "name": "Résultat net",
            "period": "duration",
            "concepts": ["NetIncomeLoss"],
        },
    ]
    gold = annual_indicators(facts, indicators)
    y2008 = gold[gold["fiscal_year"] == 2008]
    assert set(y2008["fiscal_year_end"]) == {"2008-11-28"}
    assert set(y2008["indicator_id"]) == {"revenue", "net_income", "total_assets"}
    assert not gold.duplicated(["cik", "fiscal_year", "indicator_id"]).any()


def test_coverage_by_sector():
    gold = pd.DataFrame(
        [
            {"cik": 1, "fiscal_year": 2023, "sector": "insurance", "indicator_id": "premiums"},
            {"cik": 1, "fiscal_year": 2023, "sector": "insurance", "indicator_id": "assets"},
            {"cik": 2, "fiscal_year": 2023, "sector": "bank", "indicator_id": "assets"},
        ]
    )
    indicators = [
        {"id": "premiums", "name": "Primes", "sectors": ["insurance"]},
        {"id": "assets", "name": "Actif"},
    ]
    cov = coverage(gold, indicators).set_index("indicator_id")
    assert cov.loc["premiums", "coverage"] == 1.0
    assert cov.loc["premiums", "total_company_years"] == 1
    assert cov.loc["assets", "coverage"] == 1.0
    assert cov.loc["assets", "total_company_years"] == 2


def test_plausibility_flags():
    from finrequest.gold import plausibility_flags

    def row(year, value, concept="NetIncomeLoss", indicator="net_income"):
        return {
            "cik": 316709,
            "ticker": "SCHW",
            "entity_name": "SCHWAB",
            "fiscal_year": year,
            "indicator_id": indicator,
            "value": value,
            "concept_used": concept,
        }

    gold = pd.DataFrame(
        [
            row(2020, 3.3e9),
            row(2021, 5.8e6),  # ÷ 570 : signalé (cas Schwab)
            row(2022, -1.0e6),  # changement de signe : normal, non signalé
            row(2019, 1.0e9, "CashAndCashEquivalentsAtCarryingValue", "cash"),
            row(2020, 1.1e9, "CashAndDueFromBanks", "cash"),  # changement de concept
        ]
    )
    flags = plausibility_flags(gold)
    assert set(zip(flags["reason"], flags["fiscal_year"], flags["indicator_id"], strict=True)) == {
        ("order_of_magnitude", 2021, "net_income"),
        ("concept_change", 2020, "cash"),
    }


def test_plausibility_ignores_gaps_between_years():
    from finrequest.gold import plausibility_flags

    gold = pd.DataFrame(
        [
            {"cik": 1, "fiscal_year": 2010, "indicator_id": "x", "value": 1.0, "concept_used": "A"},
            {
                "cik": 1,
                "fiscal_year": 2015,
                "indicator_id": "x",
                "value": 100.0,
                "concept_used": "A",
            },
        ]
    )
    assert plausibility_flags(gold).empty
