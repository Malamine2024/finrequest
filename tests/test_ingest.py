import json
from datetime import date

from finrequest.edgar import EdgarError
from finrequest.ingest import bronze_path, ingest_companies


class FakeClient:
    def ticker_to_cik(self):
        return {"JPM": 19617, "BAD": 999}

    def company_facts(self, cik):
        if cik == 999:
            raise EdgarError("HTTP 500")
        return {"cik": cik, "entityName": "JPMORGAN CHASE & CO", "facts": {}}


def test_ingest_writes_files_and_logs_errors(tmp_path):
    companies = [
        {"ticker": "jpm", "sector": "bank"},
        {"ticker": "BAD", "sector": "bank"},
        {"ticker": "ZZZZ", "sector": "insurance"},
    ]
    log = ingest_companies(FakeClient(), companies, tmp_path, date(2026, 12, 1))

    status = {r["ticker"]: r["status"] for r in log}
    assert status == {"JPM": "ok", "BAD": "error", "ZZZZ": "error"}

    path = bronze_path(tmp_path, 19617, date(2026, 12, 1))
    assert path.as_posix().endswith("xbrl/cik=0000019617/ingest_date=2026-12-01/companyfacts.json")
    assert json.loads(path.read_text())["cik"] == 19617
    assert log[0]["bytes"] == len(path.read_text())


def test_cik_from_config_overrides_lookup(tmp_path):
    companies = [{"ticker": "BNY", "sector": "bank", "cik": 19617}]
    log = ingest_companies(FakeClient(), companies, tmp_path, date(2026, 12, 1))
    assert log[0]["status"] == "ok"
    assert log[0]["cik"] == 19617
