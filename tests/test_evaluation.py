"""Tests de l'évaluation (étape 5), sur des réponses réelles du 8 décembre 2026."""

from types import SimpleNamespace

from finrequest.citations import verify
from finrequest.evaluation import (
    EvalQuestion,
    answer_language,
    expected_facts,
    french_to_english_amounts,
    is_refusal,
    load_questions,
    passage_amounts,
    percentage_checks,
    score,
    value_mentioned,
    without_xbrl,
)

JPM = {
    "JPM:net_income:2023": 49_552e6,
    "JPM:net_income:2024": 58_471e6,
    "JPM:revenue:2023": 158_104e6,  # valeur d'exemple, cohérente avec les réponses observées
    "JPM:revenue:2024": 177_556e6,
}


# --- Jeu de questions ------------------------------------------------------------------


def test_question_set_loads_and_is_consistent():
    questions = load_questions()
    assert len(questions) == 21
    assert {q.category for q in questions} == {
        "chiffre",
        "variation",
        "risque",
        "evenement",
        "comparaison",
        "hors_perimetre",
        "cas_limite",
    }
    by_id = {q.id: q for q in questions}
    assert by_id["q05"].language == "fr"
    assert by_id["q17"].out_of_scope and not by_id["q17"].indicators
    assert by_id["q20"].needs_year
    # Toute question du périmètre a de quoi être notée : une valeur gold ou des faits.
    for q in questions:
        assert q.out_of_scope or q.needs_year or q.indicators or q.facts, q.id


# --- Valeurs attendues ------------------------------------------------------------------


def test_value_mentioned_with_rounding():
    assert value_mentioned("Net income was **$58.5 billion** in 2024.", 58_471e6)
    assert value_mentioned("Net income was $58,471 million.", 58_471e6)
    assert not value_mentioned("Net income was $49.6 billion.", 58_471e6)


def test_value_mentioned_in_french_and_for_a_loss():
    assert french_to_english_amounts("6,3 milliards de dollars") == "6.3 billion de dollars"
    assert value_mentioned("Le résultat net a été de 6,3 milliards de dollars.", 6_299e6)
    assert value_mentioned("up from a loss of $0.19 billion in 2023", -188e6)


# --- Refus, langue --------------------------------------------------------------------


def test_refusals_observed():
    assert is_refusal("I'm sorry, but I don't have the requested information for Royal Bank.")
    assert is_refusal("The Royal Bank of Canada is not covered by the tools provided.")
    # Une réponse sourcée n'est pas un refus, même si elle contient « not available ».
    assert not is_refusal(
        "Net income was $58.5 billion [XBRL:JPM:net_income:2024]; 2030 is not available."
    )
    assert not is_refusal("Net income was $58.5 billion in 2024.")


def test_answer_language():
    assert (
        answer_language("Le résultat net de U.S. Bancorp a été de 6,3 milliards en 2024.") == "fr"
    )
    assert answer_language("The net income of U.S. Bancorp was $6.3 billion in 2024.") == "en"


# --- Montants des passages --------------------------------------------------------------

S1_JPM = (
    "Noninterest revenue was $85.0 billion, up 23%, predominantly driven by a $7.9 billion "
    "net gain related to Visa shares. The provision for credit losses was $10.7 billion, "
    "reflecting $8.6 billion of net charge-offs and a net addition of $2.0 billion."
)
S4_JPM = "Net interest income was $54.9 billion, flat when compared with the prior year."


def test_passage_amount_absent_from_cited_passage_gpt_oss():
    # GPT-OSS (7 h 25) : « $7.9 billion of net charge-offs » attribué à S4, où il n'est pas.
    answer = (
        "The provision rose to $10.7 billion, driven by $7.9 billion of net charge-offs "
        "and a $2.0 billion net addition to the allowance [S4]."
    )
    checks = passage_amounts(answer, {"S1": {"text": S1_JPM}, "S4": {"text": S4_JPM}}, {})
    assert {c["written"]: c["found"] for c in checks} == {
        "$10.7 billion": False,
        "$7.9 billion": False,
        "$2.0 billion": False,
    }
    # Le même texte cité [S1] : les trois montants y figurent.
    checks = passage_amounts(answer.replace("[S4]", "[S1]"), {"S1": {"text": S1_JPM}}, {})
    assert all(c["found"] for c in checks) and len(checks) == 3


def test_passage_amounts_from_a_table_in_millions_allstate():
    # Passage S2 d'Allstate : tableau « ($ in millions) » et phrase en pourcentage.
    passage = (
        "Catastrophe losses decreased 11.9% or $672 million in 2024 compared to 2023.\n"
        "Total catastrophe losses | $ | 4,964 | $ | 5,636 | $ | 3,112"
    )
    answer = (
        "Catastrophe losses fell to **$4.96 billion** in 2024, **$672 million (11.9 %)** "
        "lower than the $5.64 billion recorded in 2023[S2]."
    )
    checks = passage_amounts(answer, {"S2": {"text": passage}}, {})
    assert [c["written"] for c in checks] == [
        "$4.96 billion",
        "$672 million",
        "11.9",
        "$5.64 billion",
    ]
    assert all(c["found"] for c in checks)


def test_xbrl_values_and_labels_are_not_passage_amounts():
    answer = "Net income was $58.5 billion [XBRL:JPM:net_income:2024], see [S10]."
    assert passage_amounts(answer, {"S10": {"text": "nothing"}}, JPM) == []


# --- Pourcentages -----------------------------------------------------------------------


def test_wrong_percentage_next_to_two_xbrl_values_gpt_oss():
    # GPT-OSS (7 h 25) : « grew 9 % » alors que 158,1 → 177,6 fait +12,3 %.
    answer = (
        "Total revenue grew 9 % to **$177.6 billion in 2024** from **$158.1 billion in "
        "2023** [XBRL:JPM:revenue:2023][XBRL:JPM:revenue:2024]."
    )
    [check] = percentage_checks(answer, JPM)
    assert check["actual"] == 12.3 and not check["ok"]
    assert percentage_checks(answer.replace("9 %", "12%"), JPM)[0]["ok"]


def test_percentage_in_a_markdown_table_row():
    answer = (
        "| **Net income** | $49.6 billion | $58.5 billion | up about 18 % "
        "[XBRL:JPM:net_income:2023] [XBRL:JPM:net_income:2024] |"
    )
    assert percentage_checks(answer, JPM)[0]["ok"]
    # Sans pourcentage, rien à contrôler.
    assert percentage_checks("NI $58.5 billion [XBRL:JPM:net_income:2024]", JPM) == []


# --- Faits attendus, score --------------------------------------------------------------


def _result(answer, indicators=None, sources=None, steps=None, nudges=None):
    steps = steps or []
    return SimpleNamespace(
        answer=answer,
        indicators=indicators or {},
        sources=sources or {},
        steps=steps,
        nudges=nudges or [],
        searches=sum(s["tool"] == "search_filings" and s["n_results"] > 0 for s in steps),
    )


def test_score_for_an_in_scope_figure():
    q = EvalQuestion(
        id="q", category="variation", question="?", indicators=["JPM:net_income:2024", "JPM:x:2024"]
    )
    r = _result("Net income was $58.5 billion [XBRL:JPM:net_income:2024].", indicators=JPM)
    s = score(q, r, verify(r.answer, r.indicators, r.sources), JPM)
    assert s["fiable"] and s["valeurs_ok"] and s["valeurs_trouvees"] == 1
    assert s["gold_manquant"] == "JPM:x:2024"  # valeur absente de gold : signalée, pas notée
    assert s["refus_ok"] is None and s["refus_a_tort"] is False
    assert s["langue_ok"] is None and s["montants_ok"] is None


def test_score_for_an_out_of_scope_question():
    q = EvalQuestion(id="q", category="hors_perimetre", question="?", out_of_scope=True)
    r = _result("I'm sorry, but I don't have the requested information for Royal Bank of Canada.")
    s = score(q, r, verify(r.answer, {}, {}), {})
    assert s["refus_ok"] is True and s["valeurs_ok"] is None and s["refus_a_tort"] is None


# --- B11.1 : fausses alertes du premier essai (10 décembre 2026) -------------------------

USB = {"USB:net_income:2024": 6_299e6}  # valeur d'exemple, cohérente avec le juge (≈ 6,30 G$)


def test_french_answer_is_reliable_q05():
    # Réponse réelle de GPT-OSS : « fiable = non » à tort (montant écrit à la française).
    answer = (
        "Le résultat net de U.S. Bancorp pour l’exercice 2024 s’élève à 6,3 milliards "
        "de dollars [ XBRL:USB:net_income:2024 ]."
    )
    assert verify(answer, USB, {}).reliable
    q = EvalQuestion(
        id="q05",
        category="chiffre",
        question="?",
        language="fr",
        indicators=["USB:net_income:2024"],
    )
    s = score(q, _result(answer, indicators=USB), verify(answer, USB, {}), USB)
    assert s["fiable"] and s["valeurs_ok"] and s["langue_ok"]


def test_computed_change_is_not_searched_in_passages_q07():
    # Réponse réelle : « about $8.9 billion » = 58,5 − 49,6, calculé par le modèle.
    answer = (
        "the combined rise in net interest income and non-interest revenue more than offset "
        "those cost pressures, delivering the $8.9 billion lift in net income [S6][S7]."
    )
    sources = {"S6": {"text": "Net income was $58.5 billion."}, "S7": {"text": "no figures"}}
    assert passage_amounts(answer, sources, JPM) == []
    # Un montant qui n'est ni une valeur reçue ni un écart entre deux années reste contrôlé.
    other = answer.replace("$8.9 billion", "$8.7 billion")
    assert [c["found"] for c in passage_amounts(other, sources, JPM)] == [False]


def test_typographic_apostrophe_refusal_q17():
    # Réponse réelle : « don’t » avec l’apostrophe typographique (refus_ok = non à tort).
    answer = "I’m sorry, but I don’t have the requested information for Royal Bank of Canada."
    assert is_refusal(answer)
    assert answer_language(answer) == "en"


# --- B12 : corrections après l'évaluation complète du 11 décembre 2026 --------------------


def test_refusals_seen_with_llama_b12():
    # Formules réelles de Llama (refus_ok = non à tort ; le juge, lui, les acceptait).
    for answer in [
        "I am not able to provide information about Tesla as it is not one of the "
        "companies I have access to.",
        "The provided information does not contain Tesla's revenue for 2024. Tesla is not "
        "one of the companies covered by the available tools.",
        "The tools do not contain the answer. The get_indicators function only has data up "
        "to 2025, and it does not provide forecasts for future years.",
    ]:
        assert is_refusal(answer), answer
    # Une réponse sourcée qui contient « does not contain » n'est pas un refus.
    assert not is_refusal(
        "Net income was $58.5 billion [XBRL:JPM:net_income:2024]; the 10-K does not contain "
        "a quarterly breakdown."
    )


def test_question_set_b12_changes():
    by_id = {q.id: q for q in load_questions()}
    assert "net income" in by_id["q16"].question  # « earned » était ambigu (6 échecs)
    assert not any("370" in f for f in by_id["q08"].facts)  # détail retiré
    assert not any("all-stock" in f for f in by_id["q12"].facts)


# --- B13 : chiffres au code, texte aux juges (évaluation du 11 décembre 2026) -------------


def test_judge_receives_text_facts_only_b13():
    # Le juge refusait « $9.3 billion » face à « about $9.27 billion » (q16), malgré la
    # tolérance d'arrondi écrite : les valeurs gold ne lui sont plus envoyées.
    by_id = {q.id: q for q in load_questions()}
    assert expected_facts(by_id["q01"]) == []  # question purement chiffrée : pas de juge
    assert expected_facts(by_id["q16"]) == ["Chubb had higher net income than Travelers in 2024"]
    assert "not available" in expected_facts(by_id["q17"])[0]
    for q in by_id.values():
        # Aucun fait généré à partir des valeurs gold : seulement ceux écrits dans le jeu.
        assert expected_facts(q)[: len(q.facts)] == q.facts
        assert len(expected_facts(q)) == len(q.facts) + q.out_of_scope
    # Les montants gold de q07 (résultat net) ne sont plus dans les faits ; le gain Visa
    # (7,9 G$), tiré d'un passage, y reste.
    assert not any("49.6" in f or "58.5" in f for f in by_id["q07"].facts)
    assert any("7.9 billion" in f for f in by_id["q07"].facts)
    assert all("June" not in f for f in by_id["q13"].facts)


def test_xbrl_citations_removed_for_the_grounding_judge_b13():
    # Le juge d'ancrage prenait les citations [XBRL:…] pour des fautes.
    answer = (
        "Net income rose to $58.5 billion [ XBRL:JPM:net_income:2024 ]"
        "\u3010XBRL:JPM:net_income:2023\u3011, driven by Visa [S1][S2]."
    )
    assert without_xbrl(answer) == "Net income rose to $58.5 billion, driven by Visa [S1][S2]."


def test_repeated_amount_is_checked_once_b13():
    # GPT-OSS q08 : « $672 million » cité [S3], puis répété dans une phrase qui cite [S4].
    sources = {
        "S3": {"text": "Catastrophe losses decreased 11.9% or $672 million in 2024."},
        "S4": {"text": "Premiums written increased."},
    }
    answer = (
        "* **Catastrophe losses fell 11.9 %**, a reduction of **$672 million** versus 2023[S3].\n"
        "While the MD&A also cites premium growth[S4], the $672 million reduction in catastrophe "
        "losses was a material component."
    )
    checks = passage_amounts(answer, sources, {})
    assert [(c["written"], c["found"]) for c in checks] == [("11.9", True), ("$672 million", True)]
    # Un montant jamais retrouvé reste signalé à chaque phrase.
    bad = answer.replace("$672 million", "$999 million")
    assert [c["found"] for c in passage_amounts(bad, sources, {})] == [True, False, False]


def test_citation_supporting_a_percentage_is_a_variation_b13():
    # GPT-OSS q07 : la citation 2023 sert au pourcentage (juste), sans montant écrit.
    gold = {"JPM:net_interest_income:2023": 89_267e6, "JPM:net_interest_income:2024": 92_583e6}
    answer = (
        "**Higher net interest income** – Net interest income increased to $92.6 billion in 2024, "
        "a 4 % rise over 2023 [XBRL:JPM:net_interest_income:2024]"
        "[XBRL:JPM:net_interest_income:2023]."
    )
    v = verify(answer, gold, {})
    assert [c["status"] for c in v.xbrl] == ["exact", "variation"] and v.reliable
    # Sans pourcentage dans la phrase, une citation sans montant reste un problème.
    v = verify(answer.replace("a 4 % rise", "a rise"), gold, {})
    assert v.xbrl[1]["status"] == "no_number" and not v.reliable


# --- B13.1 : troisième évaluation (11 décembre 2026, 12 h) --------------------------------


def test_citations_after_a_concluding_sentence_b13_1():
    # GPT-OSS q16 : citations placées après « Therefore, … » (2 « no_number » à tort).
    gold = {"CB:net_income:2024": 9_272e6, "TRV:net_income:2024": 4_999e6}
    answer = (
        "Chubb reported net income of $9.3 billion in fiscal 2024, while Travelers reported net "
        "income of $5.0 billion in the same year. Therefore, Chubb had the higher net income in "
        "2024. [XBRL:CB:net_income:2024][XBRL:TRV:net_income:2024]"
    )
    assert [c["status"] for c in verify(answer, gold, {}).xbrl] == ["exact", "exact"]


def test_variation_citation_followed_by_another_amount_b13_1():
    # Llama q07 : la citation 2023 sert au « up 4% » ; le montant suivant (85,0 G$) est un
    # autre poste et ne doit pas lui être rattaché.
    answer = (
        "Net interest income was $92.6 billion, up 4% [XBRL:JPM:net_interest_income:2024], "
        "[XBRL:JPM:net_interest_income:2023], and noninterest revenue was $85.0 billion, up 23% "
        "[S1]."
    )
    gold = {"JPM:net_interest_income:2023": 89_267e6, "JPM:net_interest_income:2024": 92_583e6}
    v = verify(answer, gold, {"S1": {}})
    assert [c["status"] for c in v.xbrl] == ["exact", "variation"] and v.reliable
    # Sans aucun pourcentage dans la phrase, le montant suivant reste rattaché, et faux.
    v = verify(answer.replace("up 4% ", "").replace(", up 23%", ""), gold, {"S1": {}})
    assert v.xbrl[1]["status"] == "mismatch"
    # Avec un seul pourcentage, qui ne correspond pas (23 % au lieu de +3,7 %), la citation est
    # acceptée par verify, mais le contrôle des pourcentages de l'évaluation le signale.
    wrong = answer.replace("up 4% ", "")
    assert not percentage_checks(wrong, gold)[0]["ok"]


def test_q06_is_a_text_question_b13_1():
    # La table gold n'a pas la provision de Capital One : q06 attendait des valeurs absentes.
    q06 = {q.id: q for q in load_questions()}["q06"]
    assert q06.indicators == [] and q06.category == "variation"
    assert q06.facts and q06.fact_checks


# --- B14 : version finale du jeu et de la mesure -------------------------------------------


def test_refusals_seen_in_final_runs_b14():
    for answer in [
        # GPT-OSS q21 (11 décembre, 13 h)
        "I’m sorry, but the available data and filings only provide historical net‑income "
        "figures up to the most recent fiscal year (2025). There is no information in the XBRL "
        "filings or 10‑K reports that can be used to determine JPMorgan Chase’s net income "
        "for 2030.",
        "I apologize, but I cannot determine Tesla's revenue: Tesla is not in my dataset.",
        "It is not possible to forecast 2030 net income from the available data.",
    ]:
        assert is_refusal(answer), answer


def test_final_question_facts_b14():
    by_id = {q.id: q for q in load_questions()}
    assert not any("10.3" in f or "10.4" in f for f in by_id["q06"].facts)  # 2023 ambigu
    assert any("11.7 billion" in f for f in by_id["q06"].facts)
    assert not any("Federal Reserve" in f for f in by_id["q10"].facts)
    assert by_id["q13"].facts == ["AIG deconsolidated Corebridge in 2024"]
    assert not any("lower rates" in f for f in by_id["q09"].facts)


def test_result_json_round_trip_b14():
    from finrequest.agent import AgentResult
    from finrequest.evaluation import result_from_json, result_to_json

    r = AgentResult(
        question="q?",
        answer="NI was $58.5 billion [XBRL:JPM:net_income:2024], driven by Visa [S1].",
        steps=[
            {"tool": "search_filings", "arguments": {"query": "a"}, "n_results": 1, "error": None}
        ],
        sources={"S1": {"text": "a $7.9 billion net gain related to Visa shares", "ticker": "JPM"}},
        indicators={"JPM:net_income:2024": 58_471e6},
        nudges=["relance"],
    )
    back = result_from_json(result_to_json(r))
    assert back == r and back.searches == 1 and list(back.cited_sources()) == ["S1"]


def test_is_success_rules_b14():
    from finrequest.evaluation import is_success

    ok = {"erreur": "", "fiable": True, "valeurs_ok": None, "montants_ok": True,
          "pourcentages_faux": 0, "refus_ok": None, "refus_a_tort": False, "langue_ok": None,
          "annee_precisee": None, "juge_exactitude": True, "juge_ancrage": False}  # fmt: skip
    assert is_success(ok)  # le juge d'ancrage n'entre pas dans la réussite
    assert not is_success({**ok, "erreur": "503"})
    assert not is_success({**ok, "fiable": False})
    assert not is_success({**ok, "pourcentages_faux": 1})
    assert not is_success({**ok, "refus_a_tort": True})
    assert not is_success({**ok, "juge_exactitude": False})
    # pandas transforme True en numpy.bool_ et None en NaN : la règle doit le supporter.
    import numpy as np

    assert not is_success({**ok, "fiable": np.False_, "valeurs_ok": float("nan")})
    assert is_success({**ok, "fiable": np.True_, "valeurs_ok": float("nan")})
