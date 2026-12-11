"""Lecture et vérification des citations d'une réponse de l'agent.

Deux sortes de citations :

- ``[S3]`` : un passage de 10-K reçu de ``search_filings``. Le LLM écrit aussi
  ``[S1, S4]``, ``[S1-S6]`` ou ``[S1][S4]`` : toutes ces formes sont lues ;
- ``[XBRL:JPM:net_income:2024]`` : une valeur reçue de ``get_indicators``. Le chiffre
  écrit à côté de la citation est comparé à la valeur reçue.

Le LLM ne vérifie pas ses citations (Llama 3.3 a écrit « [XBRL] » sur des chiffres
lus dans un passage) : c'est donc le code qui le fait, après coup.

GPT-OSS écrit parfois ses citations entre crochets asiatiques (« 【S1】 ») : ils sont
ramenés à des crochets ordinaires avant la lecture (``normalize_brackets``).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

# Crochets « pleine largeur » de GPT-OSS → crochets ordinaires (même nombre de
# caractères : les positions dans le texte ne changent pas).
BRACKETS = str.maketrans({"【": "[", "】": "]", "［": "[", "］": "]"})
# Deux citations séparées seulement par un signe d'opération : « [XBRL:…] - [XBRL:…] ».
# Ce qui peut précéder une citation en début de ligne sans être du texte : espaces,
# puces, gras, ponctuation.
LEFTOVER_RE = re.compile(r"[\s*\-•.,;:]+")
# Un montant négatif écrit en valeur absolue : « a loss of $0.19 billion », « -$188 million ».
LOSS_WORDS_RE = re.compile(r"\b(loss|losses|deficit|negative)\b", re.IGNORECASE)
# Montants à la française (B11.1) : « 6,3 milliards », « 6,3 G$ » → « 6.3 billion ».
# Une ou deux décimales seulement : « 1,234 million » reste un séparateur de milliers anglais.
FRENCH_AMOUNT_RE = re.compile(
    r"(\d+),(\d{1,2})\s*(milliards?|millions?|G\$|Md\s?\$|M\$)(?![\w$])", re.IGNORECASE
)
FRENCH_UNITS = {"milliard": "billion", "g$": "billion", "md$": "billion",
                "million": "million", "m$": "million"}  # fmt: skip
# Un pourcentage dans la phrase d'une citation sans montant (B13 : citation de variation).
PERCENT_IN_SENTENCE_RE = re.compile(r"\d+(?:\.\d+)?\s?(?:%|percent\b)", re.IGNORECASE)
OPERATOR_RE = re.compile(r"^\s*[-+−–*/×]\s*$")
BRACKET_RE = re.compile(r"\[([^\[\]]{1,200})\]")
LABEL_RANGE_RE = re.compile(r"S(\d+)\s*[-–]\s*S?(\d+)")
LABEL_RE = re.compile(r"S(\d+)")
XBRL_RE = re.compile(r"XBRL\s*:\s*([A-Z.]{1,6})\s*:\s*([a-z_]+)\s*:\s*(\d{4})")
XBRL_PLAIN_RE = re.compile(r"^\s*XBRL\s*$")
# Un montant : « $58.5 billion », « 4,964 million », « $3.45 », « 1,929.8 bn ».
NUMBER_RE = re.compile(
    r"(?<![\w.])\$?\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*"
    r"(trillion|billion|million|thousand|tn|bn|mn|[TBMK](?![a-zA-Z]))?",
    re.IGNORECASE,
)
SCALES = {
    "trillion": 1e12, "tn": 1e12, "t": 1e12,
    "billion": 1e9, "bn": 1e9, "b": 1e9,
    "million": 1e6, "mn": 1e6, "m": 1e6,
    "thousand": 1e3, "k": 1e3,
}  # fmt: skip
WINDOW = 80  # caractères examinés autour d'une citation XBRL pour y trouver le chiffre
APPROX = 0.01  # écart relatif toléré pour un chiffre « approché » (arrondi maladroit)


def french_to_english_amounts(text: str) -> str:
    """« 6,3 milliards de dollars » → « 6.3 billion de dollars » (le milliard français est le
    billion anglais). Sans cela, « 6,3 » était lu comme deux nombres (B11.1, question q05)."""

    def repl(m: re.Match) -> str:
        unit = re.sub(r"\s", "", m.group(3).lower())
        unit = unit if unit.endswith("$") else unit.rstrip("s")
        return f"{m.group(1)}.{m.group(2)} {FRENCH_UNITS[unit]}"

    return FRENCH_AMOUNT_RE.sub(repl, text)


def normalize_brackets(text: str) -> str:
    """« 【S1】 » → « [S1] » : la forme demandée au LLM, la seule que lit la vérification."""
    return text.translate(BRACKETS)


def indicator_key(ticker: str, indicator: str, year: int) -> str:
    """Clé d'une valeur reçue de get_indicators : « JPM:net_income:2024 »."""
    return f"{ticker}:{indicator}:{int(year)}"


def passage_labels(answer: str) -> list[str]:
    """Étiquettes de passages citées, dans l'ordre, sans doublon."""
    labels: list[str] = []
    for inside in BRACKET_RE.findall(normalize_brackets(answer)):
        if "XBRL" in inside:
            continue
        found: list[int] = []
        for start, end in LABEL_RANGE_RE.findall(inside):
            found.extend(range(int(start), int(end) + 1))
        found.extend(int(n) for n in LABEL_RE.findall(LABEL_RANGE_RE.sub("", inside)))
        for n in found:
            if f"S{n}" not in labels:
                labels.append(f"S{n}")
    return labels


@dataclass
class Number:
    value: float  # en unités (dollars, actions…)
    decimals: int
    scale: float
    start: int
    end: int


def _numbers(text: str, offset: int = 0) -> list[Number]:
    out = []
    for m in NUMBER_RE.finditer(text):
        whole, frac, unit = m.group(1), m.group(2) or "", m.group(3)
        if not unit and not m.group(0).lstrip().startswith("$") and not frac:
            continue  # un entier nu (« 2024 », « 3 points ») n'est pas un montant
        scale = SCALES[unit.lower()] if unit else 1.0
        value = float(whole.replace(",", "") + ("." + frac if frac else "")) * scale
        out.append(Number(value, len(frac), scale, offset + m.start(), offset + m.end()))
    return out


def sentence_start(answer: str, start: int) -> int:
    """Début de la phrase (ou de la ligne) d'une citation.

    Si la citation ouvre sa phrase ou sa ligne, sans montant devant, elle se rapporte à
    **toute la ligne** qui précède :
    - B10.1 : « …total assets of $1.93 trillion. ⏎ [XBRL:…] [XBRL:…] » ;
    - B13.1 : « …$9.3 billion…$5.0 billion… Therefore, Chubb had the higher net income in
      2024. [XBRL:…][XBRL:…] » (les montants sont deux phrases plus haut).
    """
    first = max(answer.rfind(". ", 0, start), answer.rfind("\n", 0, start)) + 1
    if first > 0 and not LEFTOVER_RE.sub("", BRACKET_RE.sub("", answer[first:start])):
        k = first - 1
        while k > 0 and answer[k] in " \n.*":
            k -= 1
        first = answer.rfind("\n", 0, k) + 1  # début de la ligne précédente
    return first


def number_near(answer: str, start: int, end: int, used: set[int] | None = None) -> Number | None:
    """Le montant le plus proche d'une citation, dans la même phrase.

    On prend le dernier montant avant la citation (« $58.5 billion [XBRL:…] ») ; à
    défaut, le premier après (« net income [XBRL:…] was $58.5 billion »). Un montant
    déjà rattaché à une citation précédente (positions dans ``used``) n'est pas réutilisé.
    """
    used = used or set()
    before_from = max(sentence_start(answer, start), start - WINDOW)
    stop = len(answer)
    for sep in (". ", "\n", "["):
        pos = answer.find(sep, end)
        if pos != -1:
            stop = min(stop, pos)
    # Le montant qui précède la citation a la priorité (c'est la forme demandée au LLM) :
    # dans « $58.5 billion in 2024 [XBRL:…2024] and $49.6 billion in 2023 [XBRL:…2023] »,
    # le montant le plus proche de la 1re citation est 49,6, qui appartient à la 2e.
    before = [n for n in _numbers(answer[before_from:start], before_from) if n.start not in used]
    if before:
        return before[-1]
    after = [n for n in _numbers(answer[end : min(stop, end + WINDOW)], end) if n.start not in used]
    return after[0] if after else None


def sentence_bounds(answer: str, start: int, end: int) -> tuple[int, int]:
    """Début et fin de la phrase (ou de la ligne) qui contient la citation."""
    first = sentence_start(answer, start)
    last = len(answer)
    for sep in (". ", "\n"):
        pos = answer.find(sep, end)
        if pos != -1:
            last = min(last, pos)
    return first, last


def matching_number(
    answer: str, start: int, end: int, actual: float, used: set[int]
) -> Number | None:
    """Un montant de la phrase dont la valeur citée est l'arrondi exact.

    Sert quand le montant le plus proche ne correspond pas, en particulier pour les
    citations regroupées en fin de phrase (GPT-OSS, B10) : « from $49.6 billion in 2023
    to $58.5 billion in 2024 [XBRL:…:2023] [XBRL:…:2024] ».
    """
    first, last = sentence_bounds(answer, start, end)
    for n in _numbers(answer[first:last], first):
        if n.start not in used and status_of(answer, n, actual) == "exact":
            return n
    return None


def in_calculation(answer: str, spans: list[tuple[int, int]], i: int) -> bool:
    """La citation n° i est-elle reliée à sa voisine par un signe + ou - ?

    Llama 3.3 (B10) a « calculé » des montants absents de get_indicators en enchaînant
    des citations : « $91.8 billion [XBRL:…total_liabilities…] - [XBRL:…total_equity…] ».
    Une citation XBRL désigne une valeur reçue, pas un terme de calcul.
    """
    start, end = spans[i]
    if i > 0 and OPERATOR_RE.match(answer[spans[i - 1][1] : start]):
        return True
    return i + 1 < len(spans) and bool(OPERATOR_RE.match(answer[end : spans[i + 1][0]]))


def negative_marked(answer: str, n: Number) -> bool:
    """Le montant est-il présenté comme négatif (signe, parenthèse ou mot « loss ») ?"""
    before = answer[max(0, n.start - 40) : n.start]
    if LOSS_WORDS_RE.search(before):
        return True
    return before.rstrip(" *").endswith(("-", "−", "("))


def status_of(answer: str, n: Number, actual: float) -> str:
    """``compare`` en tenant compte du signe : une valeur négative (une perte) est
    souvent écrite en valeur absolue, précédée de « loss » ou d'un signe moins."""
    if actual < 0:
        if not negative_marked(answer, n):
            return "mismatch"
        return compare(n, abs(actual))
    return compare(n, actual)


def compare(written: Number, actual: float) -> str:
    """« exact » si le chiffre écrit est l'arrondi correct de la valeur, « approx » s'il
    s'en écarte de moins de 1 %, « mismatch » sinon."""
    if actual == 0:
        return "exact" if written.value == 0 else "mismatch"
    shown = round(actual / written.scale, written.decimals) * written.scale
    if math.isclose(shown, written.value, rel_tol=1e-9, abs_tol=1e-9):
        return "exact"
    if abs(written.value - actual) / abs(actual) <= APPROX:
        return "approx"
    return "mismatch"


@dataclass
class Verification:
    xbrl: list[dict[str, Any]] = field(default_factory=list)
    cited: list[str] = field(default_factory=list)
    unknown_labels: list[str] = field(default_factory=list)
    plain_xbrl: int = 0
    passages_received: int = 0

    @property
    def xbrl_ok(self) -> int:
        return sum(c["status"] == "exact" for c in self.xbrl)

    @property
    def xbrl_problems(self) -> list[dict[str, Any]]:
        return [c for c in self.xbrl if c["status"] not in ("exact", "variation")]

    @property
    def calculations(self) -> int:
        return sum(c["status"] == "calcul" for c in self.xbrl)

    @property
    def reliable(self) -> bool:
        """Aucune citation inventée ni chiffre faux (un arrondi maladroit est toléré)."""
        return (
            not self.unknown_labels
            and self.plain_xbrl == 0
            and all(c["status"] in ("exact", "approx", "variation") for c in self.xbrl)
        )

    def summary(self) -> str:
        lines = [
            f"Citations XBRL : {self.xbrl_ok} exactes sur {len(self.xbrl)}",
            f"Passages cités : {len(self.cited)} sur {self.passages_received} reçus",
        ]
        for c in self.xbrl_problems:
            lines.append(f"  ⚠ {c['citation']} : {c['status']} ({c['detail']})")
        if self.calculations:
            lines.append(
                f"  ⚠ {self.calculations} citation(s) XBRL dans un calcul : un chiffre absent "
                "de get_indicators doit venir d'un passage, cité [S…]"
            )
        if self.plain_xbrl:
            lines.append(f"  ⚠ {self.plain_xbrl} citation(s) « [XBRL] » sans indicateur ni année")
        if self.unknown_labels:
            lines.append(f"  ⚠ passages cités mais jamais reçus : {', '.join(self.unknown_labels)}")
        if self.passages_received and not self.cited and not self.xbrl:
            lines.append("  ⚠ aucune source citée")
        lines.append("Réponse fiable : " + ("oui" if self.reliable else "NON"))
        return "\n".join(lines)


def verify(
    answer: str,
    indicators: dict[str, float | None],
    sources: dict[str, Any],
) -> Verification:
    """Vérifie les citations d'une réponse.

    ``indicators`` : valeurs reçues de get_indicators, clé « JPM:net_income:2024 » ;
    ``sources`` : passages reçus de search_filings, clé = étiquette (« S1 »…).
    """
    answer = french_to_english_amounts(normalize_brackets(answer))
    v = Verification(passages_received=len(sources))
    v.cited = passage_labels(answer)
    v.unknown_labels = [lb for lb in v.cited if lb not in sources]
    used: set[int] = set()  # montants déjà rattachés à une citation
    places: list[tuple[int, str, str, int, int, int, bool]] = []  # citations de variation
    brackets = [m for m in BRACKET_RE.finditer(answer) if XBRL_RE.search(m.group(1))]
    spans = [(m.start(), m.end()) for m in brackets]
    for m in BRACKET_RE.finditer(answer):
        if XBRL_PLAIN_RE.match(m.group(1)):
            v.plain_xbrl += 1
    for i, m in enumerate(brackets):
        calcul = in_calculation(answer, spans, i)
        for x in XBRL_RE.finditer(m.group(1)):
            ticker, indicator, year = x.group(1), x.group(2), int(x.group(3))
            citation = f"XBRL:{ticker}:{indicator}:{year}"
            key = indicator_key(ticker, indicator, year)
            if key not in indicators:
                v.xbrl.append({"citation": citation, "status": "not_received",
                               "detail": "valeur jamais reçue de get_indicators"})  # fmt: skip
                continue
            if calcul:
                # Pas de montant rattaché : il appartient au calcul, pas à cette valeur.
                detail = "citation utilisée dans un calcul (+ ou -) : interdit"
                v.xbrl.append({"citation": citation, "status": "calcul", "detail": detail})
                continue
            actual = indicators[key]
            if actual is None:
                v.xbrl.append({"citation": citation, "status": "no_value",
                               "detail": "valeur absente de la couche gold"})  # fmt: skip
                continue
            written = number_near(answer, m.start(), m.end(), used)
            if written is None or status_of(answer, written, actual) != "exact":
                # Le montant le plus proche ne correspond pas : la valeur citée figure-t-elle
                # ailleurs dans la phrase (citations regroupées) ?
                written = matching_number(answer, m.start(), m.end(), actual, used) or written
            if written is None:
                status, detail = "no_number", "aucun montant à côté de la citation"
            else:
                used.add(written.start)
                status = status_of(answer, written, actual)
                detail = (
                    f"écrit {answer[written.start : written.end].strip()}, valeur {actual:,.0f}"
                )
            v.xbrl.append({"citation": citation, "status": status, "detail": detail})
            after = written is not None and written.start >= m.end()  # montant après la citation
            places.append((len(v.xbrl) - 1, ticker, indicator, year, m.start(), m.end(), after))
    _accept_variation_citations(answer, v, places)
    return v


def _accept_variation_citations(
    answer: str, v: Verification, places: list[tuple[int, str, str, int, int, int, bool]]
) -> None:
    """Citation d'une année sans montant écrit, qui sert à un pourcentage (B13).

    « …increased to $92.6 billion in 2024, a 4 % rise over 2023 [XBRL:…:2024]
    [XBRL:…:2023] » : la citation 2023 appuie le pourcentage, pas un montant. Elle est
    acceptée (statut « variation ») si la même phrase cite une autre année du même
    indicateur avec un montant exact, et contient un pourcentage. La justesse du
    pourcentage est contrôlée à part (``evaluation.percentage_checks``).

    B13.1 : même chose quand le seul montant trouvé est **après** la citation (« up 4%
    [XBRL:…:2024], [XBRL:…:2023], and noninterest revenue was $85.0 billion ») : ce montant
    appartient à un autre poste.
    """
    for i, ticker, indicator, year, start, end, after in places:
        status = v.xbrl[i]["status"]
        if not (status == "no_number" or (after and status not in ("exact", "approx"))):
            continue
        bounds = sentence_bounds(answer, start, end)
        if not PERCENT_IN_SENTENCE_RE.search(answer[bounds[0] : bounds[1]]):
            continue
        if any(
            v.xbrl[j]["status"] == "exact" and (t, ind) == (ticker, indicator) and y != year
            and sentence_bounds(answer, s, e) == bounds
            for j, t, ind, y, s, e, _after in places
        ):  # fmt: skip
            v.xbrl[i]["status"] = "variation"
            v.xbrl[i]["detail"] = "citation d'une variation (pourcentage vérifié à part)"
