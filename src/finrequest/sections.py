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
MDNA_RE = re.compile(
    r"^[ \t]*management['’]s discussion and analysis(?: of financial condition)?[^\n]{0,80}$",
    re.IGNORECASE | re.MULTILINE,
)
MDNA_END_RE = re.compile(
    r"^[ \t]*(report of independent registered public accounting firm"
    r"|consolidated (?:balance sheets?|statements? of (?:income|financial condition)))",
    re.IGNORECASE | re.MULTILINE,
)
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


def _item_headings(text: str) -> list[tuple[str, int]]:
    """Titres « Item X » plausibles : (numéro, position), table des matières exclue."""
    found = [(m.group(1).upper(), m.start()) for m in ITEM_RE.finditer(text)]
    kept = []
    for i, (item, start) in enumerate(found):
        end = found[i + 1][1] if i + 1 < len(found) else len(text)
        if end - start >= MIN_SECTION_CHARS:  # une vraie section, pas une ligne de sommaire
            kept.append((item, start))
    return kept


def split_sections(text: str) -> list[dict[str, Any]]:
    """Découpe un document en sections : [{"section", "item", "start", "text"}].

    Les parties non reconnues sont gardées sous la section « other », pour ne
    rien perdre ; seules les sections reconnues serviront aux filtres de recherche.
    """
    headings = _item_headings(text)
    seen: set[str] = set()
    starts: list[tuple[str | None, int]] = []
    for item, start in headings:
        if item in seen:  # renvois internes (« voir Item 7 ») : on garde la première vraie section
            continue
        seen.add(item)
        starts.append((item, start))

    if "7" not in seen:
        # Pas d'« Item 7 » : on cherche le rapport de gestion par son titre (EX-13, banques).
        mdna = next(
            (m for m in MDNA_RE.finditer(text) if len(text) - m.start() >= MIN_SECTION_CHARS),
            None,
        )
        if mdna:
            starts.append(("MDNA", mdna.start()))
            end = MDNA_END_RE.search(text, mdna.end())
            if end:
                starts.append((None, end.start()))

    starts.sort(key=lambda s: s[1])
    if not starts or starts[0][1] > 0:
        starts.insert(0, (None, 0))

    sections = []
    for i, (item, start) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(text)
        body = text[start:end].strip()
        if not body:
            continue
        if item == "MDNA":
            section = "mdna"
        else:
            section = ITEM_SECTIONS.get(item, "other") if item else "other"
        sections.append({"section": section, "item": item, "start": start, "text": body})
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
