"""Tests de la lecture et de la vérification des citations (exemples tirés des essais)."""

from finrequest.citations import number_near, passage_labels, verify

GOLD = {
    "JPM:revenue:2024": 177_556e6,
    "JPM:net_interest_income:2024": 92_583e6,
    "JPM:net_income:2023": 49_552e6,
    "JPM:net_income:2024": 58_471e6,
    "WFC:total_assets:2024": 1_929_845e6,
    "JPM:deposits:2024": None,
}
SOURCES = {f"S{i}": {} for i in range(1, 7)}


def test_passage_labels_all_forms():
    answer = "Rates [S1]. Credit [S1, S4]. Market [S2][S5]. All [S1-S3]. Wide [S6–S6]."
    assert passage_labels(answer) == ["S1", "S4", "S2", "S5", "S3", "S6"]


def test_passage_labels_ignore_xbrl_and_years():
    assert passage_labels("NI $58.5 billion [XBRL:JPM:net_income:2024] in [2024].") == []


def test_exact_citation_before_and_after_the_number():
    answer = (
        "Net income was $58.5 billion [XBRL:JPM:net_income:2024], "
        "against [XBRL:JPM:net_income:2023] $49.6 billion."
    )
    v = verify(answer, GOLD, SOURCES)
    assert [c["status"] for c in v.xbrl] == ["exact", "exact"]
    assert v.reliable


def test_truncated_rounding_is_approx_but_tolerated():
    v = verify("It was $49.5 billion [XBRL:JPM:net_income:2023].", GOLD, SOURCES)
    assert v.xbrl[0]["status"] == "approx" and v.reliable


def test_wrong_figure_and_segment_figure_are_mismatch():
    # Le piège du segment Corporate : 10,6 G$ cité comme résultat de la banque.
    v = verify("Net income was $10.6 billion [XBRL:JPM:net_income:2024].", GOLD, SOURCES)
    assert v.xbrl[0]["status"] == "mismatch" and not v.reliable


def test_units_and_thousands_separators():
    for text in ["$1,929.8 billion", "$1.93 trillion", "1,929,845 million"]:
        v = verify(f"Assets were {text} [XBRL:WFC:total_assets:2024].", GOLD, SOURCES)
        assert v.xbrl[0]["status"] == "exact", text


def test_citation_never_received_is_flagged():
    # Le cas observé : un chiffre lu dans un passage, cité comme s'il venait de XBRL.
    answer = "Noninterest revenue was $85.0 billion [XBRL:JPM:noninterest_revenue:2024]."
    v = verify(answer, GOLD, SOURCES)
    assert v.xbrl[0]["status"] == "not_received" and not v.reliable


def test_plain_xbrl_citation_is_flagged():
    v = verify("Net income was $58.5 billion [XBRL].", GOLD, SOURCES)
    assert v.plain_xbrl == 1 and not v.reliable


def test_missing_value_and_missing_number():
    v = verify("Deposits [XBRL:JPM:deposits:2024] are not reported.", GOLD, SOURCES)
    assert v.xbrl[0]["status"] == "no_value"
    v = verify("Net income rose [XBRL:JPM:net_income:2024].", GOLD, SOURCES)
    assert v.xbrl[0]["status"] == "no_number"


def test_unknown_passage_label_is_flagged():
    v = verify("Risk [S9].", GOLD, SOURCES)
    assert v.unknown_labels == ["S9"] and not v.reliable


def test_summary_reports_no_source():
    v = verify("Catastrophe losses decreased in 2024.", {}, SOURCES)
    assert "aucune source citée" in v.summary()
    assert "Passages cités : 0 sur 6 reçus" in v.summary()


def test_number_near_stays_in_the_sentence():
    answer = "Revenue was $177.6 billion. Net income [XBRL:JPM:net_income:2024] rose."
    start = answer.index("[XBRL")
    assert number_near(answer, start, answer.index("]", start) + 1) is None


def test_plain_integers_are_not_amounts():
    answer = "In 2024, up 18% [XBRL:JPM:net_income:2024]."
    start = answer.index("[XBRL")
    assert number_near(answer, start, answer.index("]", start) + 1) is None


def test_two_citations_in_one_sentence_observed_on_databricks():
    # Réponse réelle de Llama 3.3 (B9) : la 1re citation était rattachée à tort au 49,6.
    answer = (
        "JPMorgan Chase's net income was $58.5 billion in 2024 [XBRL:JPM:net_income:2024] "
        "and $49.6 billion in 2023 [XBRL:JPM:net_income:2023]."
    )
    v = verify(answer, GOLD, SOURCES)
    assert [c["status"] for c in v.xbrl] == ["exact", "exact"] and v.reliable


# --- B10 : réponses réelles du 8 décembre 2026 ---------------------------------------


def test_grouped_citations_at_end_of_sentence_gpt_oss():
    # GPT-OSS : deux citations regroupées après les deux montants (« NON » à tort en B9.2).
    answer = (
        "JPMorgan Chase's net income rose from **$49.6 billion in 2023** to "
        "**$58.5 billion in 2024**, an increase of about 18% "
        "[ XBRL:JPM:net_income:2023 ] [ XBRL:JPM:net_income:2024 ]."
    )
    v = verify(answer, GOLD, SOURCES)
    assert [c["status"] for c in v.xbrl] == ["exact", "exact"] and v.reliable


def test_grouped_citations_with_comma_llama():
    answer = (
        "Net income was $58.5 billion in 2024, up 18% from $49.6 billion in 2023 "
        "[XBRL:JPM:net_income:2024], [XBRL:JPM:net_income:2023]."
    )
    v = verify(answer, GOLD, SOURCES)
    assert [c["status"] for c in v.xbrl] == ["exact", "exact"]


def test_wrong_amount_in_sentence_is_still_a_mismatch():
    # La recherche dans la phrase n'accepte qu'un montant exact : 10,6 reste faux.
    answer = "Corporate earned $10.6 billion, versus $2.8 billion [XBRL:JPM:net_income:2024]."
    assert verify(answer, GOLD, SOURCES).xbrl[0]["status"] == "mismatch"


def test_calculated_citations_llama():
    # Llama 3.3 : revenus hors intérêts « calculés » à partir de deux citations.
    answer = (
        "Revenue was $177.6 billion [XBRL:JPM:revenue:2024]. Noninterest revenue was "
        "$85.0 billion [XBRL:JPM:revenue:2024] - [XBRL:JPM:net_interest_income:2024], "
        "up 23%."
    )
    v = verify(answer, GOLD, SOURCES)
    assert [c["status"] for c in v.xbrl] == ["exact", "calcul", "calcul"]
    assert v.calculations == 2 and not v.reliable
    assert "dans un calcul" in v.summary()


def test_fullwidth_brackets_gpt_oss():
    # GPT-OSS : « 【S1】【S4】 » n'était pas lu (0 passage cité en B9.2).
    answer = (
        "Funding costs rise\u3010S4\u3011\u3010S3\u3011. "
        "NI was $58.5 billion\u3010XBRL:JPM:net_income:2024\u3011."
    )
    assert passage_labels(answer) == ["S4", "S3"]
    v = verify(answer, GOLD, SOURCES)
    assert v.cited == ["S4", "S3"] and v.xbrl[0]["status"] == "exact"


# --- B10.1 : réponses réelles du 8 décembre 2026 (comparaison de 7 h 40) ---------------

WFC_C = {
    "WFC:net_income:2024": 19_722e6,
    "WFC:total_assets:2024": 1_929_845e6,
    "C:net_income:2024": 12_682e6,
    "C:total_assets:2024": 2_352_945e6,
}


def test_citations_on_the_next_line_gpt_oss():
    # GPT-OSS : les citations ouvrent la ligne suivante (4 « no_number » à tort en B10).
    answer = (
        "In fiscal 2024:\n\n"
        "- **Wells Fargo** reported net income of **$19.7 billion** and total assets of "
        "**$1.93 trillion**. \n [XBRL:WFC:net_income:2024] [XBRL:WFC:total_assets:2024]\n\n"
        "- **Citigroup** reported net income of **$12.7 billion** and total assets of "
        "**$2.35 trillion**. \n [XBRL:C:net_income:2024] [XBRL:C:total_assets:2024]\n\n"
        "Thus, Wells Fargo's 2024 net income was about $7 billion higher."
    )
    v = verify(answer, WFC_C, {})
    assert [c["status"] for c in v.xbrl] == ["exact"] * 4 and v.reliable


def test_citation_after_text_does_not_reach_previous_sentence():
    # Une citation précédée de texte reste dans sa phrase : pas de montant → no_number.
    answer = "Net income was $19.7 billion. It grew strongly [XBRL:WFC:net_income:2024]."
    assert verify(answer, WFC_C, {}).xbrl[0]["status"] == "no_number"


ALL = {"ALL:net_income:2024": 4_666e6, "ALL:net_income:2023": -188e6}  # valeurs d'exemple


def test_loss_written_as_positive_amount_gpt_oss():
    # GPT-OSS : « up from a loss of $0.19 billion » pour une valeur gold de -188 M$.
    answer = (
        "* **Net income rose to $4.67 billion in 2024**, up from a loss of $0.19 billion "
        "in 2023[XBRL:ALL:net_income:2024][XBRL:ALL:net_income:2023]."
    )
    v = verify(answer, ALL, {})
    assert [c["status"] for c in v.xbrl] == ["exact", "exact"] and v.reliable


def test_negative_value_needs_a_sign_or_the_word_loss():
    assert verify("Net income was -$188 million [XBRL:ALL:net_income:2023].", ALL, {}).reliable
    assert verify("Net loss of ($188 million) [XBRL:ALL:net_income:2023].", ALL, {}).reliable
    # Une perte présentée comme un bénéfice reste une erreur.
    v = verify("Net income was $188 million [XBRL:ALL:net_income:2023].", ALL, {})
    assert v.xbrl[0]["status"] == "mismatch" and not v.reliable
