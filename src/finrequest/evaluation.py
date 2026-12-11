"""Évaluation de l'agent (étape 5) : jeu de questions et mesures calculées par le code.

Le notebook 07 pose chaque question du jeu (``data/eval_questions.yml``) plusieurs fois à
chaque modèle, puis calcule ici, pour chaque réponse :

- les mesures déjà connues : fiabilité des citations XBRL (``citations.verify``), nombre
  de recherches, relance, erreurs d'outils ;
- la présence des **valeurs attendues**, lues dans la table gold au moment de
  l'évaluation (aucun chiffre écrit à la main dans le jeu) ;
- le **refus** pour les questions hors périmètre, la **langue** de la réponse, la
  présence d'une **année** quand la question n'en donne pas ;
- deux contrôles nouveaux, qui portent sur ce que ``verify`` ne voit pas :
  ``passage_amounts`` (un montant suivi de [S4] figure-t-il dans le passage S4 ?) et
  ``percentage_checks`` (un pourcentage écrit à côté de deux valeurs XBRL citées est-il
  juste ?).

Les juges MLflow (``Correctness``, ``Guidelines``) sont appelés dans le notebook : ce
module n'importe ni MLflow ni Spark, pour rester testable en local.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from finrequest.agent import AgentResult
from finrequest.citations import (
    BRACKET_RE,
    XBRL_RE,
    Number,
    Verification,
    _numbers,
    compare,
    french_to_english_amounts,
    indicator_key,
    normalize_brackets,
    passage_labels,
    sentence_bounds,
)
from finrequest.config import load_yaml

# Un nombre quelconque d'un passage, tableaux compris (« 4,964 », « (370) », « 11.9 »).
ANY_NUMBER_RE = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(trillion|billion|million|thousand)?",
    re.IGNORECASE,
)
UNIT = {"trillion": 1e12, "billion": 1e9, "million": 1e6, "thousand": 1e3}
# Les tableaux des 10-K sont souvent « en millions » ou « en milliers ».
TABLE_SCALES = (1.0, 1e3, 1e6, 1e9)
PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|percent\b)", re.IGNORECASE)
REFUSAL_RE = re.compile(
    r"not covered|not available|(?:don't|do not|doesn't|does not) (?:have|contain)|no data|"
    r"no information|not (?:in|part of) (?:the|my|our)|unable to|not able to|"
    r"(?:cannot|can't|could not|couldn't) (?:provide|answer|find|determine)|not possible to|"
    r"not one of the (?:companies|\d+)|i'm sorry|i am sorry|i apologi[sz]e|"
    r"isn't covered|outside|n'est pas couvert|pas de donn|aucune donn|ne dispose pas|"
    r"je suis désolé|impossible de",
    re.IGNORECASE,
)
# Apostrophe typographique (« don’t ») → apostrophe droite, avant les recherches de mots.
APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'"})
YEAR_RE = re.compile(r"\b(?:19|20)\d\d\b")
FRENCH_WORDS = {"le", "la", "les", "de", "des", "du", "est", "été", "et", "un", "une", "en"}
ENGLISH_WORDS = {"the", "of", "and", "was", "is", "in", "a", "an", "for", "with"}


@dataclass
class EvalQuestion:
    id: str
    category: str
    question: str
    language: str = "en"
    indicators: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    fact_checks: list[dict[str, Any]] = field(default_factory=list)
    out_of_scope: bool = False
    needs_year: bool = False


def load_questions(directory: Path | None = None) -> list[EvalQuestion]:
    """Le jeu d'évaluation, livré avec le paquet (``data/eval_questions.yml``)."""
    raw = load_yaml("eval_questions.yml", directory)["questions"]
    questions = [EvalQuestion(**q) for q in raw]
    ids = [q.id for q in questions]
    if len(ids) != len(set(ids)):
        raise ValueError("identifiants de questions en double")
    for q in questions:
        for key in q.indicators:
            ticker, indicator, year = key.split(":")
            indicator_key(ticker, indicator, int(year))  # format vérifié
    return questions


def value_mentioned(answer: str, value: float) -> bool:
    """La valeur figure-t-elle dans la réponse, correctement arrondie (à 1 % près) ?

    Le signe n'est pas exigé : une perte est souvent écrite en valeur absolue.
    """
    text = french_to_english_amounts(normalize_brackets(answer))
    return any(compare(n, abs(value)) in ("exact", "approx") for n in _numbers(text))


def is_refusal(answer: str) -> bool:
    """Réponse de refus : formule de refus, et aucune citation (ni XBRL ni passage)."""
    text = normalize_brackets(answer).translate(APOSTROPHES)
    cites = any(XBRL_RE.search(m.group(1)) for m in BRACKET_RE.finditer(text))
    return bool(REFUSAL_RE.search(text)) and not cites and not passage_labels(text)


def answer_language(answer: str) -> str:
    """« fr » ou « en », d'après les mots les plus courants de chaque langue."""
    words = re.findall(r"[a-zàâçéèêëîïôûùüÿœ']+", answer.translate(APOSTROPHES).lower())
    fr = sum(w in FRENCH_WORDS for w in words)
    en = sum(w in ENGLISH_WORDS for w in words)
    return "fr" if fr > en else "en"


def _passage_numbers(text: str) -> list[float]:
    values = []
    for m in ANY_NUMBER_RE.finditer(text):
        whole, frac, unit = m.group(1), m.group(2) or "", m.group(3)
        value = float(whole.replace(",", "") + ("." + frac if frac else ""))
        values.append(value * (UNIT[unit.lower()] if unit else 1.0))
    return values


def _in_passage(written: Number, passage_values: list[float]) -> bool:
    """Le montant écrit est-il l'arrondi d'un nombre du passage (unités de tableau comprises) ?"""
    target = round(written.value / written.scale, written.decimals)
    for p in passage_values:
        for scale in TABLE_SCALES:
            shown = round(p * scale / written.scale, written.decimals)
            if math.isclose(shown, target, rel_tol=1e-9, abs_tol=1e-9):
                return True
    return False


def received_changes(indicators: dict[str, float | None]) -> list[float]:
    """Écarts entre deux années d'un même indicateur reçu (B11.1).

    Le modèle calcule souvent une variation (« an increase of about $8.9 billion » =
    58 471 − 49 552 M$). Ce montant n'est dans aucun passage : il ne doit pas y être cherché.
    """
    series: dict[tuple[str, str], list[float]] = {}
    for key, value in indicators.items():
        ticker, indicator, _year = key.split(":")
        if value is not None:
            series.setdefault((ticker, indicator), []).append(value)
    return [
        abs(a - b)
        for values in series.values()
        for i, a in enumerate(values)
        for b in values[i + 1 :]
        if a != b
    ]


def passage_amounts(
    answer: str, sources: dict[str, dict[str, Any]], indicators: dict[str, float | None]
) -> list[dict[str, Any]]:
    """Montants des phrases qui citent un passage : figurent-ils dans le passage cité ?

    Pour chaque phrase (ou ligne) qui cite [S…], chaque montant écrit doit être l'arrondi
    d'un nombre de l'un des passages cités dans cette phrase. Les montants égaux à une
    valeur XBRL reçue sont exclus (ils relèvent de ``citations.verify``), ainsi que les
    écarts entre deux années d'un même indicateur reçu (``received_changes``) et les
    montants déjà retrouvés plus haut dans la réponse (une répétition n'est contrôlée
    qu'une fois, B13).

    Limite : on vérifie la présence du nombre, pas son sens (un 7,9 G$ présent dans le
    passage mais attribué au mauvais poste passe).
    """
    text = french_to_english_amounts(normalize_brackets(answer))
    xbrl_values = [abs(v) for v in indicators.values() if v] + received_changes(indicators)
    checks: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()
    verified: list[float] = []  # montants déjà retrouvés plus haut dans la réponse (B13)
    for m in BRACKET_RE.finditer(text):
        labels = [lb for lb in passage_labels(f"[{m.group(1)}]") if lb in sources]
        if not labels:
            continue
        bounds = sentence_bounds(text, m.start(), m.end())
        if bounds in seen:
            continue
        seen.add(bounds)
        sentence = text[bounds[0] : bounds[1]]
        cited = [lb for lb in passage_labels(sentence) if lb in sources]
        values = [v for lb in cited for v in _passage_numbers(sources[lb].get("text") or "")]
        brackets = [(b.start(), b.end()) for b in BRACKET_RE.finditer(sentence)]
        for n in _numbers(sentence):
            if any(s <= n.start < e for s, e in brackets):
                continue  # un chiffre dans une étiquette ([S10]) n'est pas un montant
            if any(compare(n, v) == "exact" for v in xbrl_values + verified):
                continue
            found = _in_passage(n, values)
            if found:
                verified.append(n.value)
            checks.append(
                {"passages": cited, "written": sentence[n.start : n.end].strip(), "found": found}
            )
    return checks


def percentage_checks(answer: str, indicators: dict[str, float | None]) -> list[dict[str, Any]]:
    """Pourcentages écrits dans une phrase qui cite deux années d'un même indicateur.

    « Revenue grew 9% to $177.6 billion from $158.1 billion [XBRL:JPM:revenue:2023]
    [XBRL:JPM:revenue:2024] » : la variation réelle est calculée à partir des deux
    valeurs reçues (+12,3 %) ; le contrôle réussit si l'un des pourcentages de la phrase
    l'arrondit correctement (1 point de tolérance, 0,15 avec une décimale).
    """
    text = normalize_brackets(answer)
    by_sentence: dict[tuple[int, int], list[tuple[str, str, int]]] = {}
    for m in BRACKET_RE.finditer(text):
        for x in XBRL_RE.finditer(m.group(1)):
            bounds = sentence_bounds(text, m.start(), m.end())
            by_sentence.setdefault(bounds, []).append((x.group(1), x.group(2), int(x.group(3))))
    checks = []
    for (first, last), cites in by_sentence.items():
        percents = PERCENT_RE.findall(text[first:last])
        if not percents:
            continue
        series: dict[tuple[str, str], list[int]] = {}
        for ticker, indicator, year in cites:
            series.setdefault((ticker, indicator), []).append(year)
        for (ticker, indicator), years in series.items():
            if len(set(years)) < 2:
                continue
            old = indicators.get(indicator_key(ticker, indicator, min(years)))
            new = indicators.get(indicator_key(ticker, indicator, max(years)))
            if not old or new is None:
                continue
            actual = abs((new - old) / abs(old) * 100)
            ok = any(abs(float(p) - actual) <= (0.15 if "." in p else 1.0) for p in percents)
            checks.append(
                {
                    "series": f"{ticker}:{indicator}:{min(years)}-{max(years)}",
                    "written": [f"{p}%" for p in percents],
                    "actual": round(actual, 1),
                    "ok": ok,
                }
            )
    return checks


def expected_facts(q: EvalQuestion) -> list[str]:
    """Faits attendus pour le juge ``Correctness`` : **texte seulement** (B13).

    Les valeurs gold ne lui sont plus envoyées : même avec une tolérance d'arrondi écrite,
    il refusait « $9.3 billion » face à « about $9.27 billion ». Les chiffres sont vérifiés
    par le code (``value_mentioned``) ; une question purement chiffrée n'a pas de juge.
    """
    facts = list(q.facts)
    if q.out_of_scope:
        facts.append("The response says that the requested data is not available")
    return facts


def without_xbrl(answer: str) -> str:
    """La réponse sans ses citations [XBRL:…], pour le juge d'ancrage (B13).

    Ces chiffres viennent de la table gold et sont vérifiés par le code ; le juge, qui ne
    voit que les passages, les prenait pour des affirmations non appuyées.
    """
    text = normalize_brackets(answer)
    text = re.sub(r"\s*\[[^\]]*XBRL:[^\]]*\]", "", text)
    return re.sub(r"[ \t]{2,}", " ", text)


def score(
    q: EvalQuestion,
    result: Any,
    verification: Verification,
    gold_values: dict[str, float | None],
) -> dict[str, Any]:
    """Mesures calculées par le code pour une réponse de l'agent (``AgentResult``).

    Une mesure qui ne s'applique pas à la question vaut ``None`` (et non False), pour
    que les moyennes par catégorie ne comptent que les questions concernées.
    """
    answer = result.answer
    expected = {k: gold_values.get(k) for k in q.indicators}
    missing_gold = [k for k, v in expected.items() if v is None]
    found = [k for k, v in expected.items() if v is not None and value_mentioned(answer, v)]
    amounts = passage_amounts(answer, result.sources, result.indicators)
    percents = percentage_checks(answer, result.indicators)
    with_values = [v for v in expected.values() if v is not None]
    return {
        "fiable": verification.reliable,
        "xbrl_exactes": verification.xbrl_ok,
        "xbrl_problemes": len(verification.xbrl_problems) + verification.plain_xbrl,
        "valeurs_attendues": len(with_values),
        "valeurs_trouvees": len(found),
        "valeurs_ok": (len(found) == len(with_values)) if with_values else None,
        "gold_manquant": ", ".join(missing_gold),
        "refus_ok": is_refusal(answer) if q.out_of_scope else None,
        "refus_a_tort": (is_refusal(answer) if not q.out_of_scope else None),
        "langue_ok": (answer_language(answer) == q.language) if q.language != "en" else None,
        "annee_precisee": bool(YEAR_RE.search(answer)) if q.needs_year else None,
        "recherches": result.searches,
        "relance": len(result.nudges),
        "erreurs_outils": sum(bool(s["error"]) for s in result.steps),
        "passages_cites": len(verification.cited),
        "montants_passages": len(amounts),
        "montants_absents": sum(not a["found"] for a in amounts),
        "montants_ok": all(a["found"] for a in amounts) if amounts else None,
        "pourcentages": len(percents),
        "pourcentages_faux": sum(not p["ok"] for p in percents),
        "detail_montants": [a for a in amounts if not a["found"]],
        "detail_pourcentages": [p for p in percents if not p["ok"]],
    }


# Mesures moyennées par modèle et par catégorie (part de réponses « bonnes »).
SUMMARY_COLUMNS = [
    "fiable",
    "valeurs_ok",
    "montants_ok",
    "refus_ok",
    "refus_a_tort",
    "langue_ok",
    "annee_precisee",
    "juge_exactitude",
    "juge_ancrage",
]


# --- Réponses enregistrées et réussite (B14) ----------------------------------------------


def result_to_json(result: AgentResult) -> str:
    """Toute la réponse de l'agent (outils, valeurs et passages reçus) en JSON.

    Enregistrée avec chaque ligne d'évaluation : on peut ensuite recalculer les mesures
    (mode « renoter » du notebook 07) sans réinterroger les modèles.
    """
    return json.dumps(asdict(result), ensure_ascii=False, default=str)


def result_from_json(text: str) -> AgentResult:
    return AgentResult(**json.loads(text))


def applicable(x: Any) -> bool:
    """Mesure renseignée : ni None ni NaN (pandas change None en NaN et True en numpy.bool_)."""
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def is_success(row: dict[str, Any]) -> bool:
    """Une réponse réussit si aucune mesure applicable n'échoue.

    Comptent : citations XBRL fiables, valeurs gold attendues présentes, montants des
    passages retrouvés, pourcentages justes, refus correct hors périmètre, pas de refus à
    tort, langue, année précisée, juge d'exactitude. Le juge d'ancrage n'y entre pas : il
    s'est montré trop peu fiable (consignes mal comprises) pour décider seul d'un échec.
    """
    if row.get("erreur"):
        return False

    def failed(col: str) -> bool:
        x = row.get(col)
        return applicable(x) and not bool(x)

    def true(col: str) -> bool:
        x = row.get(col)
        return applicable(x) and bool(x)

    pourcentages = row.get("pourcentages_faux")
    return not (
        any(failed(c) for c in ("fiable", "valeurs_ok", "montants_ok", "refus_ok"))
        or any(failed(c) for c in ("langue_ok", "annee_precisee", "juge_exactitude"))
        or (applicable(pourcentages) and pourcentages > 0)
        or true("refus_a_tort")
    )
