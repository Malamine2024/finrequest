import pytest

from finrequest import edgar
from finrequest.edgar import EdgarClient, EdgarError


class FakeResponse:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.headers = {}
        self.urls = []

    def get(self, url, timeout):
        self.urls.append(url)
        return self.responses.pop(0)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(edgar.time, "sleep", lambda s: None)


def client(responses):
    return EdgarClient("Test Test test@example.com", session=FakeSession(responses))


def test_user_agent_requires_email():
    with pytest.raises(ValueError):
        EdgarClient("sans courriel")


def test_user_agent_header_set():
    c = client([])
    assert c.session.headers["User-Agent"] == "Test Test test@example.com"


def test_company_facts_url_pads_cik():
    c = client([FakeResponse(200, {"cik": 19617})])
    c.company_facts(19617)
    assert c.session.urls == ["https://data.sec.gov/api/xbrl/companyfacts/CIK0000019617.json"]


def test_retries_on_429_then_succeeds():
    c = client([FakeResponse(429), FakeResponse(503), FakeResponse(200, {"ok": True})])
    assert c.get_json("https://example.com") == {"ok": True}
    assert len(c.session.urls) == 3


def test_404_raises_without_retry():
    c = client([FakeResponse(404)])
    with pytest.raises(EdgarError):
        c.get_json("https://example.com")
    assert len(c.session.urls) == 1


def test_ticker_to_cik():
    payload = {"0": {"cik_str": 19617, "ticker": "jpm", "title": "JPMORGAN CHASE & CO"}}
    c = client([FakeResponse(200, payload)])
    assert c.ticker_to_cik() == {"JPM": 19617}


def test_ticker_to_cik_keeps_first_occurrence():
    # La table de la SEC peut lister un même symbole pour une filiale, après la société mère.
    payload = {
        "0": {"cik_str": 70858, "ticker": "BAC", "title": "BANK OF AMERICA CORP /DE/"},
        "1": {"cik_str": 1682472, "ticker": "BAC", "title": "BofA Finance LLC"},
    }
    c = client([FakeResponse(200, payload)])
    assert c.ticker_to_cik() == {"BAC": 70858}
