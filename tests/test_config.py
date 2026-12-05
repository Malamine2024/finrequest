from finrequest.config import companies, indicator_concepts, load_yaml


def test_companies_unique_and_valid():
    rows = companies()
    tickers = [c["ticker"] for c in rows]
    assert len(tickers) == len(set(tickers)) == 30
    assert {c["sector"] for c in rows} <= {"bank", "insurance"}


def test_indicators_well_formed():
    indicators = load_yaml("indicators.yml")["indicators"]
    ids = [i["id"] for i in indicators]
    assert len(ids) == len(set(ids))
    for ind in indicators:
        assert ind["period"] in {"instant", "duration"}
        assert ind["concepts"], ind["id"]
    assert "Assets" in indicator_concepts()


def test_companies_have_display_names():
    names = [c["name"] for c in companies()]
    assert all(names) and len(set(names)) == len(names)
