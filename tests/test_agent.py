"""Tests de l'agent avec un faux LLM : on vérifie la boucle, pas l'intelligence du modèle."""

import dataclasses
import json
from types import SimpleNamespace

import pandas as pd

from finrequest.agent import (
    NUM_RESULTS,
    Agent,
    build_filters,
    parse_search_result,
    select_indicators,
    system_prompt,
    tool_specs,
)

COMPANIES = [{"ticker": "JPM", "name": "JPMorgan Chase & Co."}, {"ticker": "BAC", "name": "BofA"}]
INDICATORS = ["net_income", "total_assets"]


def _call(call_id, name, args):
    fn = SimpleNamespace(name=name, arguments=json.dumps(args))
    return SimpleNamespace(id=call_id, function=fn)


def _message(content=None, calls=None):
    return SimpleNamespace(content=content, tool_calls=calls)


class FakeLLM:
    """Rejoue une suite de réponses préparées et garde les requêtes reçues."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        # Copie de la liste des messages : l'agent continue de la remplir ensuite.
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return SimpleNamespace(choices=[SimpleNamespace(message=self.replies.pop(0))])


def _passage(chunk_id, text="Net income increased, driven by higher fees."):
    return {
        "chunk_id": chunk_id,
        "ticker": "JPM",
        "entity_name": "JPMorgan Chase & Co.",
        "fiscal_year": 2024,
        "section": "mdna",
        "source_url": "https://www.sec.gov/x.htm",
        "text": text,
        "score": 0.9,
    }


def _agent(llm, indicators=None, search=None, max_steps=6):
    return Agent(
        client=llm,
        model="test-model",
        get_indicators=indicators or (lambda **kw: []),
        search_filings=search or (lambda **kw: []),
        companies=COMPANIES,
        indicator_ids=INDICATORS,
        text_years=[2023, 2024],
        max_steps=max_steps,
    )


GOLD = pd.DataFrame(
    {
        "ticker": ["JPM", "JPM", "JPM", "BAC"],
        "fiscal_year": [2023, 2024, 2024, 2024],
        "indicator_id": ["net_income", "net_income", "total_assets", "net_income"],
        "value": [49.552e9, 58.471e9, float("nan"), 27.1e9],
        "unit": ["USD"] * 4,
    }
)


def test_select_indicators_filters_and_sorts():
    rows = select_indicators(GOLD, ["JPM"], ["net_income"], [2024, 2023])
    assert [(r["fiscal_year"], r["value"]) for r in rows] == [(2023, 49.552e9), (2024, 58.471e9)]


def test_select_indicators_all_years_and_missing_value():
    rows = select_indicators(GOLD, ["JPM"], ["total_assets"])
    assert rows == [
        {
            "ticker": "JPM",
            "fiscal_year": 2024,
            "indicator": "total_assets",
            "value": None,
            "unit": "USD",
        }
    ]


def test_build_filters_keeps_only_given_criteria():
    assert build_filters("JPM", 2024, "mdna") == {
        "ticker": "JPM",
        "fiscal_year": 2024,
        "section": "mdna",
    }
    assert build_filters(None, "2023", None) == {"fiscal_year": 2023}


def test_parse_search_result_maps_columns():
    raw = {
        "manifest": {"columns": [{"name": "chunk_id"}, {"name": "text"}, {"name": "score"}]},
        "result": {"data_array": [["a:1", "hello", 0.5]]},
    }
    assert parse_search_result(raw) == [{"chunk_id": "a:1", "text": "hello", "score": 0.5}]
    assert parse_search_result({"manifest": {"columns": []}, "result": {}}) == []


def test_tool_specs_and_prompt_list_companies_and_indicators():
    specs = {t["function"]["name"]: t["function"] for t in tool_specs(["JPM"], INDICATORS)}
    assert set(specs) == {"get_indicators", "search_filings"}
    assert specs["search_filings"]["parameters"]["required"] == ["query", "fiscal_year"]
    assert "num_results" not in specs["search_filings"]["parameters"]["properties"]
    prompt = system_prompt(COMPANIES, INDICATORS, [2024, 2023])
    assert "- JPM: JPMorgan Chase & Co." in prompt and "2023, 2024" in prompt


def test_answer_without_tools():
    llm = FakeLLM([_message("Hello")])
    result = _agent(llm).ask("Hi")
    assert result.answer == "Hello" and result.steps == []
    assert llm.requests[0]["messages"][0]["role"] == "system"


def test_tool_loop_runs_tools_and_labels_sources():
    seen = {}

    def indicators(**kw):
        seen["indicators"] = kw
        return select_indicators(GOLD, **kw)

    def search(**kw):
        seen.setdefault("first_search", kw)
        return [_passage("c1"), _passage("c2")]

    llm = FakeLLM(
        [
            _message(
                calls=[
                    _call(
                        "1",
                        "get_indicators",
                        {
                            "tickers": ["JPM"],
                            "indicators": ["net_income"],
                            "fiscal_years": [2023, 2024],
                        },
                    ),
                    _call(
                        "2",
                        "search_filings",
                        {
                            "query": "net income increased",
                            "ticker": "JPM",
                            "fiscal_year": 2024,
                            "section": "mdna",
                            "num_results": 50,
                        },
                    ),
                ]
            ),
            # Deuxième recherche (B10 : sinon le code la demande avant d'accepter la réponse).
            _message(
                calls=[_call("3", "search_filings", {"query": "expenses", "fiscal_year": 2024})]
            ),
            _message("Net income rose to $58.5 billion [XBRL], driven by fees [S2]."),
        ]
    )
    result = _agent(llm, indicators, search).ask("Why did JPM's profit rise?")

    assert seen["first_search"] == {
        "query": "net income increased",
        "filters": {"ticker": "JPM", "fiscal_year": 2024, "section": "mdna"},
        "num_results": NUM_RESULTS,  # fixé par le code, quoi que demande le LLM
    }
    assert [s["tool"] for s in result.steps] == [
        "get_indicators",
        "search_filings",
        "search_filings",
    ]
    assert result.nudges == []  # deux recherches spontanées : pas de relance
    assert list(result.sources) == ["S1", "S2"]
    assert list(result.cited_sources()) == ["S2"]
    # Le 2e appel au LLM contient l'historique : réponse assistant + 2 résultats d'outils.
    second = llm.requests[1]["messages"]
    assert [m["role"] for m in second] == ["system", "user", "assistant", "tool", "tool"]
    tool_output = json.loads(second[4]["content"])
    assert tool_output[0]["label"] == "S1" and "source_url" not in tool_output[0]


def test_same_passage_keeps_its_label():
    llm = FakeLLM(
        [
            _message(calls=[_call("1", "search_filings", {"query": "a", "fiscal_year": 2024})]),
            _message(calls=[_call("2", "search_filings", {"query": "b", "fiscal_year": 2024})]),
            _message("done"),
        ]
    )
    calls = iter([[_passage("c1")], [_passage("c2"), _passage("c1")]])
    result = _agent(llm, search=lambda **kw: next(calls)).ask("q")
    assert {k: v["chunk_id"] for k, v in result.sources.items()} == {"S1": "c1", "S2": "c2"}


def test_tool_error_is_reported_to_llm():
    def broken(**kw):
        raise RuntimeError("index offline")

    llm = FakeLLM(
        [
            _message(calls=[_call("1", "search_filings", {"query": "a", "fiscal_year": 2024})]),
            _message("I could not search the filings."),
        ]
    )
    result = _agent(llm, search=broken).ask("q")
    assert result.steps[0]["error"] == "RuntimeError: index offline"
    assert "index offline" in llm.requests[1]["messages"][-1]["content"]
    assert result.answer == "I could not search the filings."


def test_max_steps_forces_a_final_answer_without_tools():
    loop = _message(
        calls=[_call("1", "get_indicators", {"tickers": ["JPM"], "indicators": ["net_income"]})]
    )
    llm = FakeLLM([loop, loop, _message("final")])
    result = _agent(llm, max_steps=2).ask("q")
    assert result.answer == "final"
    assert "tools" not in llm.requests[-1] and len(result.steps) == 2


def _one_call_then(name, args, answer="done"):
    return FakeLLM([_message(calls=[_call("1", name, args)]), _message(answer)])


def test_unknown_ticker_is_refused_with_allowed_values():
    called = []
    llm = _one_call_then("get_indicators", {"tickers": ["RFB"], "indicators": ["net_income"]})
    result = _agent(llm, indicators=lambda **kw: called.append(kw) or []).ask("RBC?")
    assert called == []  # l'outil n'est pas exécuté
    error = result.steps[0]["error"]
    assert "tickers not covered: RFB" in error and "JPM, BAC" in error
    assert "not covered" in llm.requests[1]["messages"][-1]["content"]


def test_unknown_section_and_indicator_are_refused():
    llm = _one_call_then("search_filings", {"query": "a", "fiscal_year": 2024, "section": "mda"})
    assert "section not covered: mda" in _agent(llm).ask("q").steps[0]["error"]
    llm = _one_call_then("get_indicators", {"tickers": ["JPM"], "indicators": ["profit"]})
    assert "indicators not covered: profit" in _agent(llm).ask("q").steps[0]["error"]


def test_missing_indicators_means_all_indicators():
    seen = {}
    llm = _one_call_then("get_indicators", {"tickers": ["JPM"]})
    _agent(llm, indicators=lambda **kw: seen.update(kw) or []).ask("q")
    assert seen["indicators"] == INDICATORS


def test_prompt_asks_for_figures_first_and_two_searches():
    prompt = system_prompt(COMPANIES, INDICATORS, [2024])
    assert "call get_indicators FIRST" in prompt
    assert "search_filings at least twice" in prompt


def test_get_indicators_returns_all_indicators_and_feeds_verification():
    seen = {}

    def indicators(**kw):
        seen.update(kw)
        return select_indicators(GOLD, **kw)

    llm = FakeLLM(
        [
            _message(
                calls=[
                    _call("1", "get_indicators", {"tickers": ["JPM"], "fiscal_years": [2024]}),
                    _call("2", "search_filings", {"query": "a", "fiscal_year": 2024}),
                    _call("3", "search_filings", {"query": "b", "fiscal_year": 2024}),
                ]
            ),
            _message(
                "Net income was $58.5 billion [XBRL:JPM:net_income:2024], "
                "driven by fees [S1, S2]. Revenue was $90 billion [XBRL:JPM:revenue:2024]."
            ),
        ]
    )
    result = _agent(llm, indicators, lambda **kw: [_passage("c1"), _passage("c2")]).ask("q")
    assert seen["indicators"] == INDICATORS
    assert result.indicators["JPM:net_income:2024"] == 58.471e9
    # MLflow enregistre le résultat dans la trace : il doit être convertible en JSON.
    json.dumps(dataclasses.asdict(result))
    assert list(result.cited_sources()) == ["S1", "S2"]  # la forme [S1, S2] est lue
    v = result.verification()
    assert [c["status"] for c in v.xbrl] == ["exact", "not_received"]
    assert not v.reliable


def test_rejected_call_keeps_readable_arguments():
    llm = _one_call_then("get_indicators", {"tickers": ["RFB"]})
    assert _agent(llm).ask("q").steps[0]["arguments"] == {"tickers": ["RFB"]}


def test_message_text_handles_block_lists():
    from finrequest.agent import message_text

    blocks = [
        {"type": "reasoning", "summary": [{"type": "summary_text", "text": "thinking"}]},
        {"type": "text", "text": "Final answer [S1]."},
    ]
    assert message_text(blocks) == "Final answer [S1]."
    assert message_text(None) == "" and message_text("plain") == "plain"
    llm = FakeLLM([_message(blocks)])
    assert _agent(llm).ask("q").answer == "Final answer [S1]."


# --- B10 : deuxième recherche imposée, formats tolérés -------------------------------


def _search(call_id, query, section=None):
    args = {"query": query, "ticker": "JPM", "fiscal_year": 2024}
    if section:
        args["section"] = section
    return _message(calls=[_call(call_id, "search_filings", args)])


def test_single_search_gets_one_nudge_then_answer_is_accepted():
    # Observé avec les deux modèles (B10) : une seule recherche, puis la réponse.
    llm = FakeLLM(
        [
            _search("1", "interest rate risk", "risk_factors"),
            _message("Draft answer [S1]."),
            _search("2", "interest rate sensitivity net interest income", "market_risk"),
            _message("Final answer [S1][S7]."),
        ]
    )
    calls = iter([[_passage(f"c{i}") for i in range(6)], [_passage("c9")]])
    result = _agent(llm, search=lambda **kw: next(calls)).ask("BAC rate risks?")
    assert result.answer == "Final answer [S1][S7]."
    assert result.searches == 2 and len(result.nudges) == 1
    # Le LLM a reçu son brouillon puis la relance, avant de chercher à nouveau.
    third = llm.requests[2]["messages"]
    assert third[-2] == {"role": "assistant", "content": "Draft answer [S1]."}
    assert third[-1]["role"] == "user" and "search_filings again" in third[-1]["content"]


def test_nudge_is_sent_only_once():
    llm = FakeLLM(
        [
            _search("1", "a"),
            _message("Draft."),
            _message("Still one search."),  # le LLM refuse : sa réponse est acceptée
        ]
    )
    result = _agent(llm, search=lambda **kw: [_passage("c1")]).ask("q")
    assert result.answer == "Still one search." and len(result.nudges) == 1


def test_no_nudge_without_search_or_after_a_failed_one():
    # Question purement chiffrée (WFC vs C) : aucune recherche, aucune relance.
    llm = _one_call_then("get_indicators", {"tickers": ["JPM"]}, "Figures only.")
    result = _agent(llm).ask("q")
    assert result.answer == "Figures only." and result.nudges == []
    # Une recherche en erreur ne compte pas comme une recherche faite.
    llm = _one_call_then("search_filings", {"query": "a", "fiscal_year": 2024, "section": "x"})
    result = _agent(llm).ask("q")
    assert result.searches == 0 and result.nudges == []


def test_identical_search_is_refused():
    llm = FakeLLM(
        [
            _search("1", "net income increased"),
            _search("2", "Net  income increased"),  # mêmes mots, mêmes filtres
            _search("3", "net income increased", "mdna"),  # autre section : accepté
            _message("done"),
        ]
    )
    result = _agent(llm, search=lambda **kw: [_passage("c1")]).ask("q")
    assert [bool(s["error"]) for s in result.steps] == [False, True, False]
    assert "already done" in result.steps[1]["error"]


def test_single_ticker_and_year_are_accepted_as_lists():
    # GPT-OSS (B10) : « "tickers": "JPM" » faisait échouer pandas.
    seen = {}
    llm = _one_call_then("get_indicators", {"tickers": "JPM, BAC", "fiscal_years": 2024})
    result = _agent(llm, indicators=lambda **kw: seen.update(kw) or []).ask("q")
    assert result.steps[0]["error"] is None
    assert seen["tickers"] == ["JPM", "BAC"] and seen["fiscal_years"] == [2024]


def test_answer_brackets_are_normalized():
    llm = FakeLLM([_message("Rates rose\u3010S1\u3011.")])
    assert _agent(llm).ask("q").answer == "Rates rose[S1]."


def test_prompt_forbids_calculated_citations():
    prompt = system_prompt(COMPANIES, INDICATORS, [2024])
    assert "Never combine citations with + or -" in prompt


def test_default_model_is_gpt_oss():
    from finrequest.agent import DEFAULT_MODEL

    assert DEFAULT_MODEL == "databricks-gpt-oss-120b"


# --- B10.1 : recherche vide, section market_risk ----------------------------------


def test_empty_search_gets_advice_and_does_not_count():
    # BAC (B10) : la relance menait à market_risk, vide pour 22 entreprises sur 30.
    llm = FakeLLM(
        [
            _search("1", "interest rate risk", "risk_factors"),
            _search("2", "interest rate risk", "market_risk"),
            _message("Draft."),
            _search("3", "interest rate risk management", "mdna"),
            _message("Final [S1][S7]."),
        ]
    )
    calls = iter([[_passage(f"c{i}") for i in range(6)], [], [_passage("c9")]])
    result = _agent(llm, search=lambda **kw: next(calls)).ask("BAC rate risks?")
    empty = result.steps[1]
    assert empty["n_results"] == 0 and empty["error"] is None  # pas une erreur d'outil
    advice = json.loads(llm.requests[2]["messages"][-1]["content"])["no_results"]
    assert 'use section "mdna"' in advice  # le conseil est reçu par le LLM
    # La recherche vide ne compte pas : la relance a eu lieu, puis la recherche mdna.
    assert len(result.nudges) == 1 and result.searches == 2
    assert result.answer == "Final [S1][S7]."


def test_prompt_and_nudge_point_to_mdna_for_interest_rate_risk():
    from finrequest.agent import SECOND_SEARCH

    prompt = system_prompt(COMPANIES, INDICATORS, [2024])
    assert 'search both "risk_factors" and "mdna"' in prompt
    assert "mdna if you searched risk_factors" in SECOND_SEARCH
    assert "market_risk if you searched" not in SECOND_SEARCH
