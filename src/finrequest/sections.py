"""Du HTML des 10-K au texte découpé en passages, pour le RAG (couche silver).

1. html_to_text : texte lisible, sans les données XBRL cachées, tableaux aplatis.
2. split_sections : repère les parties du 10-K (Item 1, 1A, 7…), en ignorant la
   table des matières ; à défaut (rapport annuel EX-13, banques qui suivent leur
   propre plan), cherche le rapport de gestion par son titre.
3. chunk_text : passages d'environ 4 000 caractères, coupés entre les
   paragraphes, avec un léger chevauchement pour ne pas couper une idée en deux.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from bs4 import BeautifulSoup

# Parties d'un 10-K utiles pour répondre à des questions qualitatives.
ITEM_SECTIONS = {
    "1": "business",
    "1A": "risk_factors",
    "7": "mdna",
    "7A": "market_risk",
    "8": "financial_statements",
}
BLOCK_TAGS = ["p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table"]

ITEM_RE = re.compile(
    r"^[ \t]*item[ \t ]*(\d{1,2}[a-c]?)[ \t ]*[.:\-–—]?[ \t ]*(.{0,120})$",
    re.IGNORECASE | re.MULTILINE,
)
# Repli par titre, quand le plan « Item X » n'est pas suivi (annexe EX-13, Citigroup,
# Morgan Stanley…). Une ligne doit correspondre entièrement à l'un de ces titres ;
# « Risk Factors (continued) » (en-tête de page) ne correspond donc pas.
_ITEM_PREFIX = r"(?:item\s*\d{1,2}[a-c]?\s*[.:\-–—]?\s*\|?\s*)?"
SECTION_TITLES = {
    "mdna": _ITEM_PREFIX
    + r"(?:management['’]s discussion (?:and|&) analysis"
    + r"(?: of financial condition(?: and results of operations)?)?|financial review)",
    "risk_factors": _ITEM_PREFIX + r"risk factors",
    "business": _ITEM_PREFIX + r"(?:business|description of business)",
}
# Titres qui ferment une section : ce qui suit n'en fait plus partie.
BOUNDARY_TITLES = _ITEM_PREFIX + (
    r"(?:properties|legal proceedings|unresolved staff comments|cybersecurity"
    r"|mine safety disclosures"
    r"|quantitative and qualitative disclosures? about (?:market )?risk"
    r"|financial statements and supplementary data|controls and procedures"
    r"|market for (?:the )?registrant['’]s common equity.*"
    r"|report of independent registered public accounting firm"
    r"|report of management on internal control over financial reporting"
    r"|consolidated (?:balance sheets?|statements? of (?:income|operations|financial condition)))"
)
_TITLE_RES = {
    name: re.compile(rf"^\s*{pattern}\s*$", re.IGNORECASE)
    for name, pattern in SECTION_TITLES.items()
} | {"boundary": re.compile(rf"^\s*{BOUNDARY_TITLES}\s*$", re.IGNORECASE)}
MAX_TITLE_CHARS = 120
MIN_SECTION_CHARS = 1_500  # en dessous : une entrée de table des matières, pas une section


def html_to_text(html: bytes | str) -> str:
    """Texte lisible d'un document HTML/iXBRL, un paragraphe par ligne."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "head", "title"]):
        tag.decompose()
    # Inline XBRL : l'en-tête ix:header (faits cachés) est dans un bloc display:none.
    for tag in soup.find_all(style=re.compile(r"display\s*:\s*none", re.IGNORECASE)):
        tag.decompose()
    for tag in soup.find_all(re.compile(r"^ix:header$", re.IGNORECASE)):
        tag.decompose()
    # Tableaux : une ligne par rangée, cellules séparées par « | ».
    for cell in soup.find_all(["td", "th"]):
        cell.insert_after(" | ")
    for tag in soup.find_all(BLOCK_TAGS):
        tag.insert_before("\n")
        tag.insert_after("\n")

    text = soup.get_text()
    text = text.replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\| *(\| *)+", " | ", text)  # cellules vides en série
    lines = [line.strip(" |") for line in text.splitlines()]
    text = "\n".join(line for line in lines if line)
    return text


def _item_headings(text: str) -> list[tuple[str, int, int]]:
    """Titres « Item X » plausibles : (numéro, position, longueur du bloc qui suit).

    Les en-têtes de page répétés sont regroupés avec le titre qu'ils répètent. Un titre
    suivi de moins de MIN_SECTION_CHARS avant l'Item suivant est une ligne de table des
    matières ou un renvoi : il est écarté.
    """
    found = [(m.group(1).upper(), m.start()) for m in ITEM_RE.finditer(text)]
    # Un même Item répété à la suite est un en-tête de page (Aflac : « Item 7. Management's
    # Discussion… » en haut de chaque page de la MD&A) : on ne garde que le premier, et le
    # bloc court jusqu'au prochain Item différent.
    runs = [
        (item, start) for i, (item, start) in enumerate(found) if i == 0 or found[i - 1][0] != item
    ]
    kept = []
    for i, (item, start) in enumerate(runs):
        end = runs[i + 1][1] if i + 1 < len(runs) else len(text)
        if end - start >= MIN_SECTION_CHARS:
            kept.append((item, start, end - start))
    return kept


def _title_blocks(text: str) -> list[tuple[str, int, int]]:
    """Titres reconnus (section ou limite), avec la longueur du bloc qui suit chacun.

    Les titres répétés à la suite (en-têtes de page « Management's Discussion and
    Analysis » de Morgan Stanley) ne comptent qu'une fois. Renvoie (label, début, fin).
    """
    hits: list[tuple[str, int]] = []
    pos = 0
    for line in text.split("\n"):
        if len(line) <= MAX_TITLE_CHARS:
            label = next((n for n, r in _TITLE_RES.items() if r.match(line)), None)
            if label and (not hits or hits[-1][0] != label):
                hits.append((label, pos))
        pos += len(line) + 1
    return [
        (label, start, hits[i + 1][1] if i + 1 < len(hits) else len(text))
        for i, (label, start) in enumerate(hits)
    ]


def split_sections(text: str) -> list[dict[str, Any]]:
    """Découpe un document en sections : [{"section", "item", "start", "text"}].

    1. Plan « Item X » du 10-K (table des matières et renvois courts écartés).
    2. Pour une section recherchée qui n'y est pas : repli par titre. Parmi les
       occurrences du titre, on retient celle qui ouvre le plus long bloc avant
       le titre suivant : une table des matières n'ouvre que des blocs courts
       (Citigroup : « RISK FACTORS » au sommaire, puis la vraie section bien plus loin).
    Les parties non reconnues sont gardées sous « other », pour ne rien perdre.
    """
    # 1. Plan « Item X » : pour chaque numéro, l'occurrence qui ouvre le plus long bloc
    #    (Goldman Sachs : « Item 8 » apparaît au sommaire avec assez de texte pour passer
    #    le seuil, puis comme vraie section bien plus loin).
    best: dict[str, tuple[int, int]] = {}
    for item, start, length in _item_headings(text):
        if item not in best or length > best[item][1]:
            best[item] = (start, length)
    item_at = {start: item for item, (start, _) in best.items()}
    starts: list[tuple[str, int]] = []  # (section, début)
    item_length: dict[str, int] = {}  # longueur d'une section trouvée par son Item
    for item, (start, length) in best.items():
        section = ITEM_SECTIONS.get(item, "other")
        starts.append((section, start))
        if section != "other":
            item_length[section] = length

    # 2. Repli par titre : section absente du plan, ou trouvée seulement sous forme
    #    d'un court renvoi (Truist : « Item 7 » de 13 000 caractères, vraie MD&A
    #    titrée ailleurs). Le titre l'emporte s'il ouvre un bloc au moins 4 fois plus long.
    blocks = _title_blocks(text)
    for section in SECTION_TITLES:
        candidates = [b for b in blocks if b[0] == section and b[2] - b[1] >= MIN_SECTION_CHARS]
        if not candidates:
            continue
        _, start, end = max(candidates, key=lambda b: b[2] - b[1])
        if section in item_length and end - start < 4 * item_length[section]:
            continue
        starts = [("other", s) if sec == section else (sec, s) for sec, s in starts]
        starts.append((section, start))
        starts.append(("other", end))  # la section s'arrête au titre suivant

    # Une seule section par position ; une section reconnue l'emporte sur « other ».
    by_pos: dict[int, str] = {}
    for section, start in starts:
        if by_pos.get(start) in (None, "other"):
            by_pos[start] = section
    by_pos.setdefault(0, "other")
    starts = sorted(((s, p) for p, s in by_pos.items()), key=lambda s: s[1])

    sections = []
    for i, (section, start) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(text)
        body = text[start:end].strip()
        if not body:
            continue
        sections.append(
            {"section": section, "item": item_at.get(start), "start": start, "text": body}
        )
    return sections


def chunk_text(text: str, size: int = 4_000, overlap: int = 400) -> Iterator[tuple[int, str]]:
    """Passages d'environ `size` caractères, coupés entre deux paragraphes.

    Renvoie (position de début, texte). Un paragraphe trop long est coupé en
    morceaux d'une demi-taille. Le passage suivant reprend les derniers paragraphes du
    précédent sur environ `overlap` caractères.
    """
    # Un paragraphe trop long est coupé en morceaux d'une demi-taille : un titre court
    # et un morceau tiennent alors ensemble, au lieu de laisser le titre seul.
    piece = max(1, (size - 1) // 2)
    paragraphs: list[tuple[int, str]] = []
    pos = 0
    for para in text.split("\n"):
        while len(para) > piece:
            paragraphs.append((pos, para[:piece]))
            pos, para = pos + piece, para[piece:]
        paragraphs.append((pos, para))
        pos += len(para) + 1

    current: list[tuple[int, str]] = []
    length = 0
    for start, para in paragraphs:
        if current and length + len(para) > size:
            yield current[0][0], "\n".join(p for _, p in current)
            keep: list[tuple[int, str]] = []
            kept = 0
            for item in reversed(current):
                if kept + len(item[1]) > overlap:
                    break
                keep.insert(0, item)
                kept += len(item[1]) + 1
            current, length = keep, kept
        current.append((start, para))
        length += len(para) + 1
    if current and any(p.strip() for _, p in current):
        yield current[0][0], "\n".join(p for _, p in current)


def document_chunks(
    html: bytes | str, metadata: dict[str, Any], size: int = 4_000, overlap: int = 400
) -> list[dict[str, Any]]:
    """Tous les passages d'un document, chacun avec ses métadonnées et sa section."""
    text = html_to_text(html)
    rows = []
    for sec in split_sections(text):
        for offset, chunk in chunk_text(sec["text"], size, overlap):
            rows.append(
                metadata
                | {
                    "section": sec["section"],
                    "item": sec["item"],
                    "chunk_index": len(rows),  # numéro dans le document : unique, dans l'ordre
                    "char_start": sec["start"] + offset,
                    "text": chunk,
                    "n_chars": len(chunk),
                }
            )
    return rows
