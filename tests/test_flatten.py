import json
from pathlib import Path

import pytest

from finrequest.flatten import FACT_COLUMNS, flatten_company_facts

FIXTURE = Path(__file__).parent / "fixtures" / "companyfacts_sample.json"


@pytest.fixture
def doc():
    return json.loads(FIXTURE.read_text())


def test_one_row_per_observation(doc):
    rows = flatten_company_facts(doc)
    # 1 (dei) + 3 (Assets) + 3 (NetIncomeLoss) + 1 (EPS) + 1 (OtherAssets)
    assert len(rows) == 9
    assert all(list(row) == FACT_COLUMNS for row in rows)


def test_instant_fact_has_no_start(doc):
    assets = [r for r in flatten_company_facts(doc) if r["concept"] == "Assets"]
    assert all(r["period_start"] is None for r in assets)
    assert {r["unit"] for r in assets} == {"USD"}


def test_values_are_floats_and_metadata_kept(doc):
    eps = next(r for r in flatten_company_facts(doc) if r["concept"] == "EarningsPerShareBasic")
    assert eps["value"] == pytest.approx(16.25)
    assert eps["unit"] == "USD/shares"
    assert eps["cik"] == 1234567
    assert eps["entity_name"] == "EXEMPLE BANCORP"
    assert eps["form"] == "10-K"


def test_concept_filter(doc):
    rows = flatten_company_facts(doc, concepts={"Assets", "NetIncomeLoss"})
    assert {r["concept"] for r in rows} == {"Assets", "NetIncomeLoss"}


def test_taxonomy_filter(doc):
    rows = flatten_company_facts(doc, taxonomies=("dei",))
    assert [r["concept"] for r in rows] == ["EntityCommonStockSharesOutstanding"]
