from finrequest.sections import chunk_text, document_chunks, html_to_text, split_sections

FILLER = "The company discussed its performance in detail. " * 60  # ~3 000 caractères


def tenk_html() -> str:
    toc = "".join(
        f"<tr><td>Item {i}.</td><td>{t}</td><td>{p}</td></tr>"
        for i, t, p in [("1", "Business", 3), ("1A", "Risk Factors", 10), ("7", "MD&amp;A", 40)]
    )
    return f"""<html><head><title>10-K</title><style>.x{{}}</style></head><body>
    <div style="display:none"><ix:header>
    <ix:hidden>dei:EntityRegistrantName</ix:hidden></ix:header></div>
    <p>ANNUAL REPORT PURSUANT TO SECTION 13</p>
    <table>{toc}</table>
    <p>PART I</p>
    <p><b>Item 1. Business</b></p><p>We are a bank. {FILLER}</p>
    <p>Item&nbsp;1A. Risk Factors</p><p>Credit risk could hurt us. {FILLER}</p>
    <p>Item 2. Properties</p><p>Our headquarters are in New York. {FILLER}</p>
    <p>Item 7. Management's Discussion and Analysis</p>
    <p>Net income decreased 22%, driven by higher provision for credit losses. {FILLER}</p>
    <table><tr><td>Net income</td><td></td><td>$</td><td>37,676</td></tr></table>
    <p>As discussed in Item 7, rates rose.</p>
    <p>Item 8. Financial Statements</p><p>Consolidated balance sheets. {FILLER}</p>
    </body></html>"""


def test_html_to_text_removes_hidden_xbrl_and_flattens_tables():
    text = html_to_text(tenk_html())
    assert "EntityRegistrantName" not in text
    assert ".x{" not in text
    assert "Net income | $ | 37,676" in text
    assert "Item 1A. Risk Factors" in text  # espace insécable normalisé


def test_split_sections_skips_table_of_contents():
    found = split_sections(html_to_text(tenk_html()))
    sections = {s["section"]: s for s in found if s["section"] != "other"}
    assert set(sections) == {"business", "risk_factors", "mdna", "financial_statements"}
    assert sections["business"]["text"].startswith("Item 1. Business")
    assert "higher provision for credit losses" in sections["mdna"]["text"]
    assert "Credit risk" not in sections["mdna"]["text"]
    # l'en-tête et la table des matières restent dans la première section « other »
    assert found[0]["section"] == "other"
    assert "ANNUAL REPORT" in found[0]["text"]
    assert "Item 7. | MD&A" in found[0]["text"]
    # Item 2 (Properties) n'est pas une section retenue : il est gardé sous « other »
    assert any(s["item"] == "2" and s["section"] == "other" for s in found)


def test_mdna_found_by_title_when_no_items():
    html = f"""<html><body><p>Letter to shareholders. {FILLER}</p>
    <p>Management's Discussion and Analysis of Financial Condition and Results of Operations</p>
    <p>Revenue grew on higher fees. {FILLER}</p>
    <p>Report of Independent Registered Public Accounting Firm</p><p>{FILLER}</p></body></html>"""
    sections = split_sections(html_to_text(html))
    mdna = [s for s in sections if s["section"] == "mdna"]
    assert len(mdna) == 1
    assert "higher fees" in mdna[0]["text"]
    assert "Independent Registered" not in mdna[0]["text"]


def test_chunk_text_sizes_overlap_and_coverage():
    paragraphs = [f"Paragraph {i}. " + "word " * 150 for i in range(30)]  # ~770 car. chacun
    text = "\n".join(paragraphs)
    chunks = list(chunk_text(text, size=4_000, overlap=800))
    assert all(len(c) <= 4_000 for _, c in chunks)
    assert len(chunks) > 1
    # chevauchement : le dernier paragraphe d'un passage ouvre le suivant
    assert chunks[0][1].split("\n")[-1] == chunks[1][1].split("\n")[0]
    # rien n'est perdu
    joined = "\n".join(c for _, c in chunks)
    assert all(p in joined for p in paragraphs)
    # la position de début pointe bien vers le texte
    start, chunk = chunks[1]
    assert text[start : start + 50] == chunk[:50]


def test_chunk_text_splits_very_long_paragraph():
    chunks = list(chunk_text("x" * 9_000, size=4_000, overlap=0))
    assert all(len(c) <= 4_000 for _, c in chunks)
    assert sum(len(c.replace("\n", "")) for _, c in chunks) == 9_000


def test_short_heading_stays_with_following_long_paragraph():
    text = "Management's Discussion and Analysis\n" + "Fee revenue grew. " * 400
    first = next(chunk_text(text, size=4_000, overlap=400))[1]
    assert first.startswith("Management's Discussion and Analysis\nFee revenue grew.")
    assert len(first) > 2_000


def test_document_chunks_carry_metadata():
    meta = {"ticker": "JPM", "fiscal_year": 2022, "accession": "A", "document": "jpm.htm"}
    rows = document_chunks(tenk_html(), meta)
    mdna = [r for r in rows if r["section"] == "mdna"]
    assert mdna and all(r["ticker"] == "JPM" and r["fiscal_year"] == 2022 for r in mdna)
    assert {"chunk_index", "char_start", "text", "n_chars", "item"} <= set(rows[0])


def test_chunk_index_is_unique_within_document():
    rows = document_chunks(tenk_html(), {"document": "d.htm"})
    assert [r["chunk_index"] for r in rows] == list(range(len(rows)))
    assert [r["char_start"] for r in rows] == sorted(r["char_start"] for r in rows)


def _sections(html: str) -> dict[str, str]:
    found = split_sections(html_to_text(html))
    return {s["section"]: s["text"] for s in found if s["section"] != "other"}


def test_citigroup_layout_longest_block_wins_over_table_of_contents():
    # Sommaire : « MANAGEMENT'S DISCUSSION AND ANALYSIS » puis « RISK FACTORS » ;
    # vraie MD&A ensuite, puis la vraie section des risques, bien plus loin.
    html = f"""<html><body>
    <p>MANAGEMENT’S DISCUSSION AND ANALYSIS</p><p>RISK FACTORS</p><p>Overview {FILLER}</p>
    <p>MANAGEMENT’S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF OPERATIONS</p>
    <p>Citi revenues rose on Services. {FILLER} {FILLER}</p>
    <p>RISK FACTORS</p><p>Macroeconomic risks could hurt Citi. {FILLER} {FILLER} {FILLER}</p>
    <p>Report of Independent Registered Public Accounting Firm</p><p>{FILLER}</p>
    </body></html>"""
    s = _sections(html)
    assert "Citi revenues rose" in s["mdna"]
    assert s["risk_factors"].startswith("RISK FACTORS\nMacroeconomic risks")
    assert "Independent Registered" not in s["risk_factors"]


def test_morgan_stanley_layout_repeated_page_headers():
    html = f"""<html><body>
    <p>Business</p><p>Risk Factors</p>
    <p>Business</p><p>Morgan Stanley is a global financial services firm. {FILLER}</p>
    <p>Risk Factors</p><p>Market risk could reduce our revenues. {FILLER}</p>
    <p>Management’s Discussion and Analysis</p><p>Net revenues increased. {FILLER}</p>
    <p>Management’s Discussion and Analysis</p><p>Wealth Management results improved. {FILLER}</p>
    <p>Report of Independent Registered Public Accounting Firm</p><p>{FILLER}</p>
    </body></html>"""
    s = _sections(html)
    assert set(s) == {"business", "risk_factors", "mdna"}
    assert "global financial services firm" in s["business"]
    assert "Market risk" in s["risk_factors"] and "Net revenues" not in s["risk_factors"]
    # en-têtes de page répétés : la MD&A garde ses deux pages
    assert "Net revenues increased" in s["mdna"] and "Wealth Management results" in s["mdna"]


def test_wells_fargo_annual_report_financial_review_and_continued_headers():
    html = f"""<html><body>
    <p>Financial Review</p><p>Risk Factors</p>
    <p>Financial Review</p><p>Wells Fargo net income increased. {FILLER} {FILLER}</p>
    <p>Risk Factors</p><p>Operational risks. {FILLER}</p>
    <p>Risk Factors (continued)</p><p>Credit risks. {FILLER}</p>
    <p>Controls and Procedures</p><p>{FILLER}</p>
    </body></html>"""
    s = _sections(html)
    assert "net income increased" in s["mdna"] and "Operational risks" not in s["mdna"]
    assert "Operational risks" in s["risk_factors"] and "Credit risks" in s["risk_factors"]
    assert "Controls and Procedures" not in s["risk_factors"]


def test_short_cross_reference_item_is_not_a_section():
    # U.S. Bancorp : le 10-K renvoie au rapport annuel pour les risques
    html = f"""<html><body>
    <p>Item 1. Business</p><p>We are a bank. {FILLER}</p>
    <p>Item 1A. Risk Factors</p><p>See Risk Factors in the Annual Report.</p>
    <p>Item 2. Properties</p><p>{FILLER}</p>
    </body></html>"""
    s = _sections(html)
    assert "business" in s and "risk_factors" not in s


def test_goldman_layout_real_item_8_ends_mdna():
    # « Item 8 » du sommaire est suivi d'assez de texte pour passer le seuil :
    # c'est pourtant la seconde occurrence, plus longue, qui est la vraie section.
    html = f"""<html><body>
    <p>Item 7. Management's Discussion and Analysis</p><p>Item 8. Financial Statements</p>
    <p>Forward-looking statements. {FILLER}</p>
    <p>Item 1A. Risk Factors</p><p>Risks. {FILLER}</p>
    <p>Item 7. Management's Discussion and Analysis</p><p>Net revenues rose. {FILLER} {FILLER}</p>
    <p>Item 8. Financial Statements and Supplementary Data</p>
    <p>Consolidated statements. {FILLER} {FILLER} {FILLER}</p>
    </body></html>"""
    s = _sections(html)
    assert "Net revenues rose" in s["mdna"] and "Consolidated statements" not in s["mdna"]
    assert "Consolidated statements" in s["financial_statements"]


def test_truist_layout_title_overrides_short_item_cross_reference():
    html = f"""<html><body>
    <p>Item 1A. Risk Factors</p><p>Risks. {FILLER}</p>
    <p>Item 7. Management's Discussion and Analysis</p><p>See the MD&amp;A below. {FILLER}</p>
    <p>Item 7A. Quantitative and Qualitative Disclosures About Market Risk</p><p>{FILLER}</p>
    <p>Management's Discussion and Analysis of Financial Condition and Results of Operations</p>
    <p>Net interest income declined. {FILLER * 6}</p>
    <p>Report of Independent Registered Public Accounting Firm</p><p>{FILLER}</p>
    </body></html>"""
    s = _sections(html)
    assert "Net interest income declined" in s["mdna"]
    assert "See the MD&A below" not in s["mdna"]
    assert "Independent Registered" not in s["mdna"]


def test_selected_financial_data_does_not_cut_mdna():
    html = f"""<html><body>
    <p>Management’s Discussion and Analysis</p><p>Overview. {FILLER}</p>
    <p>Selected Financial Data</p><p>Net income | 6,300</p><p>Results improved. {FILLER}</p>
    <p>Report of Independent Registered Public Accounting Firm</p><p>{FILLER}</p>
    </body></html>"""
    s = _sections(html)
    assert "Results improved" in s["mdna"]


def test_aflac_layout_repeated_item_page_headers():
    # Chaque page de la MD&A commence par « 33 » puis « Item 7. Management's… » :
    # la section doit commencer au vrai titre et garder toutes ses pages.
    pages = "".join(
        f"<p>{n}</p><p>Item 7. Management's Discussion and Analysis</p><p>Page {n}. {FILLER}</p>"
        for n in range(31, 36)
    )
    html = f"""<html><body>
    <p>Item 1A. Risk Factors</p><p>Risks. {FILLER}</p>
    <p>Item 7. Management's Discussion and Analysis</p><p>Overview of results. {FILLER}</p>
    {pages}
    <p>Item 8. Financial Statements and Supplementary Data</p><p>Statements. {FILLER}</p>
    </body></html>"""
    s = _sections(html)
    assert s["mdna"].startswith("Item 7. Management's Discussion and Analysis\nOverview")
    assert all(f"Page {n}." in s["mdna"] for n in range(31, 36))
    assert "Statements." not in s["mdna"]
