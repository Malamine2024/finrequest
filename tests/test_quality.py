import json
from pathlib import Path

import pandas as pd

from finrequest.flatten import flatten_company_facts
from finrequest.quality import deduplicate, run_checks

FIXTURE = Path(__file__).parent / "fixtures" / "companyfacts_sample.json"


def facts() -> pd.DataFrame:
    return pd.DataFrame(flatten_company_facts(json.loads(FIXTURE.read_text())))


def by_name(results):
    return {r.check: r for r in results}


def test_deduplicate_keeps_latest_filing():
    deduped = deduplicate(facts())
    assets_2022 = deduped[(deduped.concept == "Assets") & (deduped.period_end == "2022-12-31")]
    assert len(assets_2022) == 1
    assert assets_2022.iloc[0]["accession"] == "0001234567-24-000010"
    assert len(deduped) == 7  # 9 lignes moins 2 redéclarations


def test_clean_data_passes_all_checks():
    results = run_checks(deduplicate(facts()))
    failed = [r.check for r in results if not r.passed]
    assert failed == []


def test_duplicates_detected_before_dedup():
    assert not by_name(run_checks(facts()))["unique_period_key"].passed


def test_detects_bad_rows():
    df = deduplicate(facts())
    bad = df.copy()
    bad.loc[bad.index[bad.concept == "EarningsPerShareBasic"][0], "value"] = None
    i = bad.index[(bad.concept == "NetIncomeLoss")][0]
    bad.loc[i, "period_start"] = "2024-06-30"  # début après la fin
    j = bad.index[(bad.concept == "Assets")][0]
    bad.loc[j, "value"] = -1.0
    bad.loc[j, "filed"] = "2020-01-01"  # déposé avant la fin de période

    results = by_name(run_checks(bad))
    assert results["not_null:value"].failed_rows == 1
    assert results["period_start<=period_end"].failed_rows == 1
    assert results["assets_non_negative"].failed_rows == 1
    assert results["filed>=period_end"].failed_rows == 1


def test_to_records_turns_nan_into_none():
    from finrequest.quality import to_records

    df = deduplicate(facts()).astype({"fiscal_year": "Int64"})
    records = to_records(df)
    assets = next(r for r in records if r["concept"] == "Assets")
    assert assets["period_start"] is None  # et non la chaîne « nan »
    assert isinstance(assets["fiscal_year"], int)
    assert isinstance(assets["value"], float)


def test_proxy_statement_facts_are_excluded_before_dedup():
    # Cas réel (Schwab 2023) : la circulaire DEF 14A, déposée en dernier, reprend
    # le résultat net en millions ; sans filtre, la déduplication la garderait.
    from finrequest.quality import keep_financial_statement_forms

    base = {
        "cik": 316709,
        "taxonomy": "us-gaap",
        "concept": "NetIncomeLoss",
        "unit": "USD",
        "period_start": "2023-01-01",
        "period_end": "2023-12-31",
    }
    raw = pd.DataFrame(
        [
            {**base, "value": 5.067e9, "form": "10-K", "filed": "2026-02-25", "accession": "K"},
            {**base, "value": 5.067e6, "form": "DEF 14A", "filed": "2026-04-06", "accession": "P"},
        ]
    )
    assert deduplicate(raw).iloc[0]["form"] == "DEF 14A"  # le piège, sans filtre
    kept = deduplicate(keep_financial_statement_forms(raw))
    assert len(kept) == 1
    assert kept.iloc[0]["value"] == 5.067e9


def test_check_flags_other_forms():
    df = deduplicate(facts())
    df.loc[0, "form"] = "DEF 14A"
    assert by_name(run_checks(df))["financial_statement_forms_only"].failed_rows == 1
