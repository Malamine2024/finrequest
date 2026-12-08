"""Agent FinRequest : répond aux questions en combinant chiffres XBRL et texte des 10-K.

Le LLM dispose de deux outils :

- ``get_indicators`` : les indicateurs annuels de la couche gold (chiffres fiables) ;
- ``search_filings`` : la recherche dans l'index vectoriel des passages des 10-K
  (explications et citations).

La boucle (``Agent.ask``) est la boucle classique d'appel d'outils : on envoie la
question et la description des outils au LLM ; s'il demande un outil, on l'exécute
et on lui renvoie le résultat ; on recommence jusqu'à ce qu'il réponde en texte.

Les consignes ne suffisent pas à imposer deux recherches (Llama 3.3 et GPT-OSS n'en
faisaient qu'une, B10) : si le LLM veut répondre après une seule recherche, le code
lui demande une deuxième recherche sous un autre angle (une seule relance).

Ce module ne dépend pas de Databricks : le client LLM et les deux fonctions
d'accès aux données sont fournis par l'appelant (le notebook 06 sur Databricks,
de faux objets dans les tests).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from finrequest.citations import (
    Verification,
    indicator_key,
    normalize_brackets,
    passage_labels,
    verify,
)

SECTIONS = ["mdna", "risk_factors", "business", "market_risk", "financial_statements", "other"]
SEARCH_COLUMNS = [
    "chunk_id",
    "ticker",
    "entity_name",
    "fiscal_year",
    "section",
    "source_url",
    "text",
]
# Modèle par défaut (B10) : GPT-OSS suit mieux les consignes de citation que Llama 3.3,
# qui « calculait » des montants absents de get_indicators en enchaînant des citations.
DEFAULT_MODEL = "databricks-gpt-oss-120b"
# Message envoyé au LLM qui veut répondre après une seule recherche.
SECOND_SEARCH = (
    "You have searched the 10-K text only once. Before answering, call search_filings "
    "again from a different angle: other 10-K wording (for a change in profit, expenses "
    "and provisions if you searched revenue), or another section (for interest rate risk, "
    "mdna if you searched risk_factors). Then write your final answer, following "
    "all the citation rules."
)
# Réponse à une recherche sans résultat (B10.1 : la section market_risk n'a de texte que
# pour 8 entreprises sur 30 ; la plupart des banques la renvoient au MD&A).
NO_RESULTS = (
    "No passage found with these filters. Retry with other words, another section or no "
    "section. The market_risk section has text for only a few companies: for interest "
    'rate risk, use section "mdna".'
)
# Nombre de passages par recherche, fixé par le code : laissé au choix du LLM,
# Llama 3.3 en demandait systématiquement un seul.
NUM_RESULTS = 6

SYSTEM_PROMPT = """You are FinRequest, an analyst assistant for US banks and insurers.
You answer from two sources only, through your tools:
1. get_indicators: annual figures from the companies' XBRL filings (reliable numbers).
2. search_filings: passages of the companies' 10-K annual reports (explanations).

Follow these steps:
1. Figures first. If the question involves a financial figure or its change (net income,
   revenue, assets, deposits, provisions, premiums...), call get_indicators FIRST for
   the companies concerned, for both the year asked and the prior year. It returns every
   available indicator for those companies and years.
2. Then explanations, when the question asks why or how, or about risks, the business
   or context (skip this step for a question that only asks for figures). Call
   search_filings at least twice, with different angles (for a change in profit: one
   search on revenue, one on expenses and provisions). Write each query in the
   vocabulary of a 10-K, not as a question. Example: for "why did profit rise?", search
   "net income increased compared with prior year, driven by higher revenue" and
   "noninterest expense and provision for credit losses increased decreased".
   Always set fiscal_year. Sections: "mdna" for results and their causes; for interest
   rate or market risk, search both "risk_factors" and "mdna" (banks describe their
   interest rate risk management and net interest income sensitivity in the MD&A; the
   "market_risk" section has text for only a few companies); "risk_factors" for other
   risks; "business" for what the company does.
3. Answer, citing every fact.
   - A figure received from get_indicators is followed by its citation in this exact
     form: [XBRL:TICKER:indicator:YEAR], e.g. "net income of $58.5 billion
     [XBRL:JPM:net_income:2024]". Round correctly (49,552 million is $49.6 billion).
   - Headline figures (net income, revenue, total assets, net interest income,
     provision for credit losses, premiums earned...) come ONLY from get_indicators.
     Never take them from a passage: passages often report a business segment, not the
     whole company.
   - Every sentence that uses a passage ends with the passage label(s), e.g. [S3] or
     [S1][S4]: causes, context, and figures that get_indicators does not have. Never put
     an XBRL citation on a figure read in a passage.
   - Never combine citations with + or - and never compute a figure from XBRL
     citations. A figure that get_indicators does not have (noninterest revenue,
     noninterest expense...) is taken from a passage and cited with its label [S2].
   - Write citations with ordinary square brackets: [S1], [XBRL:JPM:net_income:2024].
   - If the tools do not contain the answer, say so plainly. Do not use outside
     knowledge for facts about the companies.
   - Answer in the language of the question. Report amounts in readable units
     (e.g. $58.5 billion), with the fiscal year.

Companies covered (ticker: name):
{companies}
Indicators available in get_indicators: {indicators}.
Fiscal years with 10-K text in search_filings: {text_years}."""


def tool_specs(tickers: list[str], indicator_ids: list[str]) -> list[dict[str, Any]]:
    """Description des deux outils, au format attendu par l'API « chat completions »."""
    return [
        {
            "type": "function",
            "function": {
                "name": "get_indicators",
                "description": (
                    "Annual financial indicators from the companies' XBRL filings. "
                    "Returns every available indicator for the companies and fiscal years asked, "
                    "one row per company, fiscal year and indicator."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "tickers": {
                            "type": "array",
                            "items": {"type": "string", "enum": tickers},
                        },
                        "fiscal_years": {"type": "array", "items": {"type": "integer"}},
                    },
                    "required": ["tickers"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_filings",
                "description": (
                    "Semantic and keyword search in the text of 10-K annual reports. "
                    "Returns the most relevant passages, each with a label to cite."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search text in 10-K vocabulary, not a question.",
                        },
                        "ticker": {"type": "string", "enum": tickers},
                        "fiscal_year": {"type": "integer"},
                        "section": {"type": "string", "enum": SECTIONS},
                    },
                    "required": ["query", "fiscal_year"],
                },
            },
        },
    ]


def system_prompt(
    companies: list[dict[str, Any]], indicator_ids: list[str], text_years: list[int]
) -> str:
    return SYSTEM_PROMPT.format(
        companies="\n".join(f"- {c['ticker']}: {c['name']}" for c in companies),
        indicators=", ".join(indicator_ids),
        text_years=", ".join(str(y) for y in sorted(text_years)),
    )


# --- Outil 1 : indicateurs -------------------------------------------------------


def select_indicators(
    gold: pd.DataFrame,
    tickers: list[str],
    indicators: list[str],
    fiscal_years: list[int] | None = None,
) -> list[dict[str, Any]]:
    """Lignes de la table gold demandées par le LLM, sous une forme compacte."""
    rows = gold[gold["ticker"].isin(tickers) & gold["indicator_id"].isin(indicators)]
    if fiscal_years:
        rows = rows[rows["fiscal_year"].isin([int(y) for y in fiscal_years])]
    rows = rows.sort_values(["ticker", "indicator_id", "fiscal_year"])
    return [
        {
            "ticker": r.ticker,
            "fiscal_year": int(r.fiscal_year),
            "indicator": r.indicator_id,
            "value": None if pd.isna(r.value) else float(r.value),
            "unit": r.unit,
        }
        for r in rows.itertuples()
    ]


# --- Outil 2 : recherche dans les 10-K ---------------------------------------------


def build_filters(
    ticker: str | None = None, fiscal_year: int | None = None, section: str | None = None
) -> dict[str, Any]:
    """Filtres Vector Search : seuls les critères fournis sont appliqués."""
    filters: dict[str, Any] = {}
    if ticker:
        filters["ticker"] = ticker
    if fiscal_year is not None:
        filters["fiscal_year"] = int(fiscal_year)
    if section:
        filters["section"] = section
    return filters


def parse_search_result(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Transforme la réponse de similarity_search en une liste de dictionnaires.

    Vector Search renvoie les colonnes demandées puis le score en dernière colonne.
    """
    names = [c["name"] for c in result["manifest"]["columns"]]
    return [dict(zip(names, row, strict=False)) for row in result["result"].get("data_array", [])]


# --- La boucle de l'agent ---------------------------------------------------------


def message_text(content: Any) -> str:
    """Texte d'un message du LLM.

    Le plus souvent une chaîne ; certains modèles (GPT-OSS sur Databricks, par exemple)
    renvoient une liste de blocs, dont des blocs de raisonnement à ne pas afficher.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for block in content:
        kind = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
        text = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
        if kind in (None, "text", "output_text") and isinstance(text, str):
            parts.append(text)
    return "\n".join(parts)


@dataclass
class AgentResult:
    question: str
    answer: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Valeurs reçues de get_indicators, clé « JPM:net_income:2024 » (une chaîne, pour
    # que le résultat reste convertible en JSON : MLflow l'enregistre dans la trace).
    indicators: dict[str, float | None] = field(default_factory=dict)
    # Relances envoyées par le code (deuxième recherche imposée).
    nudges: list[str] = field(default_factory=list)

    @property
    def searches(self) -> int:
        """Nombre de recherches réussies dans les 10-K (sans erreur et avec au moins un
        passage : une recherche vide n'apporte rien)."""
        return sum(
            s["tool"] == "search_filings" and not s["error"] and s["n_results"] > 0
            for s in self.steps
        )

    def cited_sources(self) -> dict[str, dict[str, Any]]:
        """Les passages cités dans la réponse, sous toutes leurs formes :
        [S2], [S1, S4], [S1-S6], [S1][S4]."""
        return {lb: self.sources[lb] for lb in passage_labels(self.answer) if lb in self.sources}

    def verification(self) -> Verification:
        """Contrôle des citations : XBRL réellement reçues et chiffres conformes,
        passages réellement reçus."""
        return verify(self.answer, self.indicators, self.sources)


def coerce_arguments(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Accepte une valeur seule là où une liste est attendue.

    GPT-OSS envoie parfois ``"tickers": "JPM"`` au lieu de ``["JPM"]`` (B10) : pandas
    échouait, et le LLM devait recommencer l'appel.
    """
    if name != "get_indicators":
        return args
    args = dict(args)
    tickers = args.get("tickers")
    if isinstance(tickers, str):
        args["tickers"] = [t.strip() for t in tickers.split(",") if t.strip()]
    years = args.get("fiscal_years")
    if isinstance(years, int | str):
        args["fiscal_years"] = [int(years)]
    return args


def search_key(args: dict[str, Any]) -> tuple[Any, ...]:
    """Une recherche, réduite à ce qui change son résultat (mots et filtres)."""
    query = " ".join(str(args.get("query", "")).lower().split())
    year = args.get("fiscal_year")
    return (query, args.get("ticker"), None if year is None else int(year), args.get("section"))


class Agent:
    """Boucle d'appel d'outils autour d'un client « chat completions » (format OpenAI).

    - ``client`` : objet avec ``client.chat.completions.create(...)`` ;
    - ``get_indicators(tickers, indicators, fiscal_years)`` -> liste de lignes ;
    - ``search_filings(query, filters, num_results)`` -> liste de passages
      (dictionnaires avec au moins les colonnes de SEARCH_COLUMNS).
    """

    def __init__(
        self,
        client: Any,
        model: str,
        get_indicators: Callable[..., list[dict[str, Any]]],
        search_filings: Callable[..., list[dict[str, Any]]],
        companies: list[dict[str, Any]],
        indicator_ids: list[str],
        text_years: list[int],
        max_steps: int = 6,
        temperature: float = 0.0,
    ) -> None:
        self.client = client
        self.model = model
        self._get_indicators = get_indicators
        self._search_filings = search_filings
        self.tickers = [c["ticker"] for c in companies]
        self.indicator_ids = list(indicator_ids)
        self.tools = tool_specs(self.tickers, self.indicator_ids)
        self.system = system_prompt(companies, indicator_ids, text_years)
        self.max_steps = max_steps
        self.temperature = temperature

    def _complete(self, messages: list[dict[str, Any]], use_tools: bool) -> Any:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": 1500,
        }
        if use_tools:
            kwargs["tools"] = self.tools
        return self.client.chat.completions.create(**kwargs).choices[0].message

    def _check(self, name: str, args: dict[str, Any]) -> None:
        """Refuse les valeurs hors liste.

        La liste « enum » de la description des outils n'est pas imposée au LLM :
        Llama a inventé le ticker « RFB ». L'erreur, renvoyée au LLM, lui donne les
        valeurs permises pour qu'il corrige ou conclue que l'entreprise n'est pas couverte.
        """
        allowed = {
            "tickers": self.tickers,
            "ticker": self.tickers,
            "indicators": self.indicator_ids,
            "section": SECTIONS,
        }
        for key, values in allowed.items():
            given = args.get(key)
            if given is None:
                continue
            unknown = [
                v for v in (given if isinstance(given, list) else [given]) if v not in values
            ]
            if unknown:
                raise ValueError(
                    f"{key} not covered: {', '.join(map(str, unknown))}. "
                    f"Allowed values: {', '.join(values)}. If the company is not in this "
                    "list, tell the user it is not covered."
                )
        if name == "get_indicators" and not args.get("tickers"):
            raise ValueError("tickers is required")
        if name == "search_filings" and not args.get("query"):
            raise ValueError("query is required")

    def _run_tool(self, name: str, args: dict[str, Any], result: AgentResult) -> Any:
        if name not in ("get_indicators", "search_filings"):
            raise ValueError(f"unknown tool: {name}")
        args = coerce_arguments(name, args)
        self._check(name, args)
        if name == "search_filings":
            done = [
                search_key(s["arguments"])
                for s in result.steps
                if s["tool"] == "search_filings" and not s["error"]
            ]
            if search_key(args) in done:
                raise ValueError(
                    "this exact search was already done: change the wording or the section"
                )
        if name == "get_indicators":
            # Tous les indicateurs des entreprises et années demandées : quelques dizaines
            # de lignes, et le LLM ne cite plus en [XBRL] un chiffre qu'il n'a pas reçu.
            rows = self._get_indicators(
                tickers=args["tickers"],
                indicators=self.indicator_ids,
                fiscal_years=args.get("fiscal_years"),
            )
            for r in rows:
                result.indicators[indicator_key(r["ticker"], r["indicator"], r["fiscal_year"])] = r[
                    "value"
                ]
            return rows
        if name == "search_filings":
            filters = build_filters(
                args.get("ticker"), args.get("fiscal_year"), args.get("section")
            )
            passages = self._search_filings(
                query=args["query"], filters=filters, num_results=NUM_RESULTS
            )
            if not passages:
                # Un message plutôt qu'une liste vide : le LLM sait quoi essayer ensuite.
                return {"no_results": NO_RESULTS}
            labelled = []
            for p in passages:
                # Un même passage trouvé deux fois garde son étiquette.
                label = (
                    next(
                        (lb for lb, s in result.sources.items() if s["chunk_id"] == p["chunk_id"]),
                        None,
                    )
                    or f"S{len(result.sources) + 1}"
                )
                result.sources[label] = {k: p.get(k) for k in SEARCH_COLUMNS}
                labelled.append(
                    {
                        "label": label,
                        "ticker": p.get("ticker"),
                        "fiscal_year": p.get("fiscal_year"),
                        "section": p.get("section"),
                        "text": p.get("text"),
                    }
                )
            return labelled
        return []  # inaccessible : le nom est vérifié plus haut

    def ask(self, question: str) -> AgentResult:
        result = AgentResult(question=question, answer="")
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system},
            {"role": "user", "content": question},
        ]
        for _ in range(self.max_steps):
            msg = self._complete(messages, use_tools=True)
            calls = msg.tool_calls or []
            if not calls:
                text = message_text(msg.content)
                if result.searches == 1 and not result.nudges:
                    # Une seule recherche : on demande la deuxième avant d'accepter la réponse.
                    messages.append({"role": "assistant", "content": text})
                    messages.append({"role": "user", "content": SECOND_SEARCH})
                    result.nudges.append(SECOND_SEARCH)
                    continue
                result.answer = normalize_brackets(text)
                return result
            messages.append(
                {
                    "role": "assistant",
                    "content": message_text(msg.content),
                    "tool_calls": [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {
                                "name": c.function.name,
                                "arguments": c.function.arguments,
                            },
                        }
                        for c in calls
                    ],
                }
            )
            for call in calls:
                args: dict[str, Any] = {"raw_arguments": call.function.arguments}
                try:
                    args = json.loads(call.function.arguments or "{}")
                    output = self._run_tool(call.function.name, args, result)
                except Exception as exc:  # l'erreur est renvoyée au LLM, qui peut corriger
                    output = {"error": f"{type(exc).__name__}: {exc}"}
                result.steps.append(
                    {
                        "tool": call.function.name,
                        "arguments": args,
                        "n_results": len(output) if isinstance(output, list) else 0,
                        "error": output.get("error") if isinstance(output, dict) else None,
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(output, ensure_ascii=False, default=str),
                    }
                )
        # Nombre maximal d'étapes atteint : on demande une réponse sans nouvel outil.
        messages.append(
            {
                "role": "user",
                "content": "Answer now with the information gathered so far.",
            }
        )
        result.answer = normalize_brackets(
            message_text(self._complete(messages, use_tools=False).content)
        )
        return result
