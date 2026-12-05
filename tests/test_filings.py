from pathlib import Path

from finrequest.edgar import EdgarError
from finrequest.filings import (
    annual_reports,
    documents_to_keep,
    filing_dir,
    fiscal_year_of,
    ingest_filings,
    parse_filing_index,
)

INDEX = (Path(__file__).parent / "fixtures" / "filing_index_sample.htm").read_text()


def columns(rows):
    """Les dépôts EDGAR sont donnés en colonnes."""
    keys = ["accessionNumber", "filingDate", "reportDate", "form", "primaryDocument"]
    return {k: [r[i] for r in rows] for i, k in enumerate(keys)}


class FakeClient:
    """Une grande banque : les 10-K anciens ne sont que dans les pages d'historique."""

    def __init__(self):
        self.calls = []

    def ticker_to_cik(self):
        return {"BK": 1390777}

    def submissions(self, cik):
        recent = columns(
            [
                ("0001390777-26-000010", "2026-02-25", "2025-12-31", "10-K", "bk-20251231.htm"),
                ("0001390777-26-000099", "2026-03-01", "", "424B2", "p.htm"),
                ("0001390777-26-000011", "2026-03-02", "2025-12-31", "10-K/A", "a.htm"),
            ]
        )
        return {
            "filings": {"recent": recent, "files": [{"name": "CIK0001390777-submissions-001.json"}]}
        }

    def submissions_page(self, name):
        self.calls.append(name)
        return columns(
            [
                ("0001390777-25-000046", "2025-02-26", "2024-12-31", "10-K", "bk-20241231.htm"),
                ("0001390777-24-000051", "2024-02-27", "2023-12-31", "10-K", "bk-20231231.htm"),
                ("0001390777-23-000033", "2023-02-28", "2022-12-31", "10-K", "bk-20221231.htm"),
            ]
        )

    def get_text(self, url):
        if "24-000051" not in url:
            raise EdgarError("HTTP 500")
        return INDEX

    def get_bytes(self, url):
        self.calls.append(url)
        return b"<html>" + url.encode() + b"</html>"


def test_fiscal_year_rule():
    assert fiscal_year_of("2023-12-31") == 2023
    assert fiscal_year_of("2024-01-31") == 2023


def test_annual_reports_reads_older_pages_and_skips_amendments():
    client = FakeClient()
    reports = annual_reports(client, 1390777, limit=3)
    assert [r["accession"] for r in reports] == [
        "0001390777-26-000010",
        "0001390777-25-000046",
        "0001390777-24-000051",
    ]
    assert client.calls == ["CIK0001390777-submissions-001.json"]


def test_annual_reports_does_not_page_when_enough():
    client = FakeClient()
    assert len(annual_reports(client, 1390777, limit=1)) == 1
    assert client.calls == []


def test_parse_filing_index_and_selection():
    docs = parse_filing_index(INDEX)
    assert [d["type"] for d in docs] == ["10-K", "EX-13.1", "EX-31.1", "GRAPHIC", ""]
    assert docs[0]["document"] == "bk-20231231.htm"  # lien /ix?doc=… ramené au nom de fichier
    kept = documents_to_keep(docs)
    assert [d["document"] for d in kept] == ["bk-20231231.htm", "bk-20231231_d2.htm"]


def test_ingest_filings_writes_manifests_and_is_idempotent(tmp_path):
    client = FakeClient()
    companies = [{"ticker": "BK", "sector": "bank", "cik": 1390777}]

    log = ingest_filings(client, companies, tmp_path, limit=3)
    by_acc = {e["accession"]: e for e in log}
    assert by_acc["0001390777-24-000051"]["status"] == "ok"
    assert by_acc["0001390777-24-000051"]["documents"] == 2
    assert by_acc["0001390777-24-000051"]["fiscal_year"] == 2023
    assert by_acc["0001390777-26-000010"]["status"] == "error"  # index en erreur : consigné

    folder = filing_dir(tmp_path, 1390777, "0001390777-24-000051")
    assert sorted(p.name for p in folder.iterdir()) == [
        "bk-20231231.htm",
        "bk-20231231_d2.htm",
        "manifest.json",
    ]

    downloads = len([c for c in client.calls if c.startswith("http")])
    log2 = ingest_filings(client, companies, tmp_path, limit=3)
    assert {e["accession"]: e["status"] for e in log2}["0001390777-24-000051"] == "skipped"
    assert len([c for c in client.calls if c.startswith("http")]) == downloads  # rien retéléchargé
