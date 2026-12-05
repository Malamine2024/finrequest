"""Téléchargement des rapports annuels 10-K (texte) depuis EDGAR, pour le RAG.

Pour chaque entreprise :
1. l'historique des dépôts (API « submissions ») donne les derniers 10-K ;
2. la page d'index de chaque dépôt liste ses documents et leur type ;
3. on télécharge le document principal (type 10-K) et, s'il existe, le rapport
   annuel aux actionnaires joint en annexe (type EX-13) : plusieurs banques
   (BNY, par exemple) y placent leur rapport de gestion (MD&A) et leurs états
   financiers au lieu de les mettre dans le 10-K lui-même.

Rangement (bronze, sans transformation) :
    <racine>/filings/cik=0000019617/accession=0000019617-24-000225/
        manifest.json            métadonnées du dépôt et liste des documents
        jpm-20231231.htm         documents tels que reçus
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from finrequest.edgar import ARCHIVES_URL, EdgarClient, EdgarError

ANNUAL_FORMS = ("10-K",)
KEEP_DOCUMENT_TYPES = ("10-K", "EX-13")  # EX-13, EX-13.1… : rapport annuel aux actionnaires


def fiscal_year_of(report_date: str) -> int:
    """Même règle que la couche gold : un exercice clos en janvier ou février
    appartient surtout à l'année précédente."""
    year, month = int(report_date[:4]), int(report_date[5:7])
    return year - 1 if month <= 2 else year


def _rows(block: dict[str, list[Any]]) -> Iterator[dict[str, Any]]:
    """Les dépôts sont donnés en colonnes (une liste par champ) : on les remet en lignes."""
    keys = list(block)
    for values in zip(*(block[k] for k in keys), strict=True):
        yield dict(zip(keys, values, strict=True))


def annual_reports(client: EdgarClient, cik: int, limit: int = 3) -> list[dict[str, Any]]:
    """Les `limit` derniers 10-K d'une entreprise, du plus récent au plus ancien.

    Les grandes banques déposent des milliers de documents (prospectus 424B2…) :
    la partie « recent » de l'historique ne couvre parfois que quelques mois.
    On parcourt alors les pages plus anciennes jusqu'à trouver assez de 10-K.
    """
    data = client.submissions(cik)
    blocks = [data["filings"]["recent"]]
    pages = [f["name"] for f in data["filings"].get("files", [])]

    found: list[dict[str, Any]] = []
    while True:
        for row in _rows(blocks.pop(0)):
            if row.get("form") in ANNUAL_FORMS and row.get("primaryDocument"):
                found.append(
                    {
                        "accession": row["accessionNumber"],
                        "form": row["form"],
                        "filing_date": row["filingDate"],
                        "report_date": row.get("reportDate") or None,
                        "primary_document": row["primaryDocument"],
                    }
                )
        if len(found) >= limit or not pages:
            break
        blocks.append(client.submissions_page(pages.pop(0)))

    found.sort(key=lambda f: f["filing_date"], reverse=True)
    return found[:limit]


class _IndexTableParser(HTMLParser):
    """Lit le tableau des documents de la page d'index d'un dépôt EDGAR."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[dict[str, str | None]]] = []
        self._row: list[dict[str, str | None]] | None = None
        self._cell: dict[str, str | None] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = {"text": "", "href": None}
        elif tag == "a" and self._cell is not None:
            self._cell["href"] = dict(attrs).get("href")

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell["text"] = (self._cell["text"] or "") + data

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._row is not None and self._cell is not None:
            self._cell["text"] = (self._cell["text"] or "").strip()
            self._row.append(self._cell)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None


def parse_filing_index(html: str) -> list[dict[str, str]]:
    """Documents d'un dépôt : [{"seq", "description", "document", "type", "size"}].

    Colonnes de la page d'index : Seq | Description | Document | Type | Size.
    Le lien d'un document Inline XBRL passe par la visionneuse (/ix?doc=…) :
    on n'en garde que le nom de fichier.
    """
    parser = _IndexTableParser()
    parser.feed(html)
    documents = []
    for row in parser.rows:
        if len(row) != 5 or not row[2]["href"]:
            continue
        name = (row[2]["href"] or "").split("/")[-1]
        documents.append(
            {
                "seq": row[0]["text"] or "",
                "description": row[1]["text"] or "",
                "document": name,
                "type": (row[3]["text"] or "").upper(),
                "size": row[4]["text"] or "",
            }
        )
    return documents


def documents_to_keep(documents: list[dict[str, str]]) -> list[dict[str, str]]:
    """Le document principal 10-K et les annexes EX-13 (rapport annuel), en HTML."""
    return [
        d
        for d in documents
        if d["type"].startswith(KEEP_DOCUMENT_TYPES) and d["document"].lower().endswith(".htm")
    ]


def filing_dir(root: Path, cik: int, accession: str) -> Path:
    return root / "filings" / f"cik={cik:010d}" / f"accession={accession}"


def download_filing(
    client: EdgarClient, cik: int, ticker: str, filing: dict[str, Any], root: Path
) -> dict[str, Any]:
    """Télécharge les documents utiles d'un dépôt ; ne refait rien s'il est déjà là."""
    target = filing_dir(root, cik, filing["accession"])
    manifest_path = target / "manifest.json"
    if manifest_path.exists():
        return json.loads(manifest_path.read_text(encoding="utf-8")) | {"skipped": True}

    base = ARCHIVES_URL.format(cik=cik, accession_nodash=filing["accession"].replace("-", ""))
    index = parse_filing_index(client.get_text(f"{base}{filing['accession']}-index.htm"))
    keep = documents_to_keep(index)
    if not any(d["document"] == filing["primary_document"] for d in keep):
        # Index illisible : on garde au moins le document principal annoncé.
        keep.insert(
            0,
            {
                "document": filing["primary_document"],
                "type": filing["form"],
                "description": "",
                "seq": "1",
                "size": "",
            },
        )

    target.mkdir(parents=True, exist_ok=True)
    saved = []
    for doc in keep:
        content = client.get_bytes(base + doc["document"])
        (target / doc["document"]).write_bytes(content)
        saved.append(
            {
                "document": doc["document"],
                "type": doc["type"],
                "description": doc["description"],
                "bytes": len(content),
            }
        )

    report_date = filing.get("report_date")
    manifest = {
        "cik": cik,
        "ticker": ticker,
        "accession": filing["accession"],
        "form": filing["form"],
        "filing_date": filing["filing_date"],
        "report_date": report_date,
        "fiscal_year": fiscal_year_of(report_date) if report_date else None,
        "source_url": base,
        "documents": saved,
        "downloaded_at": datetime.now(UTC).isoformat(),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def ingest_filings(
    client: EdgarClient,
    companies: list[dict[str, Any]],
    root: Path,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Les `limit` derniers 10-K de chaque entreprise ; journal d'une ligne par dépôt."""
    ciks = client.ticker_to_cik()
    log: list[dict[str, Any]] = []
    for company in companies:
        ticker = company["ticker"].upper()
        cik = int(company["cik"]) if company.get("cik") else ciks.get(ticker)
        if cik is None:
            log.append({"ticker": ticker, "status": "error", "error": "CIK introuvable"})
            continue
        try:
            filings = annual_reports(client, cik, limit)
        except EdgarError as exc:
            log.append({"ticker": ticker, "cik": cik, "status": "error", "error": str(exc)})
            continue
        for filing in filings:
            entry = {"ticker": ticker, "cik": cik, "accession": filing["accession"]}
            try:
                manifest = download_filing(client, cik, ticker, filing, root)
                entry |= {
                    "fiscal_year": manifest["fiscal_year"],
                    "documents": len(manifest["documents"]),
                    "status": "skipped" if manifest.get("skipped") else "ok",
                }
            except EdgarError as exc:
                entry |= {"status": "error", "error": str(exc)}
            log.append(entry)
    return log
