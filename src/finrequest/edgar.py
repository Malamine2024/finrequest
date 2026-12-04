"""Client minimal pour l'API XBRL de la SEC (EDGAR).

La SEC exige un en-tête User-Agent qui identifie l'auteur des requêtes
(nom et courriel) et limite le débit à 10 requêtes par seconde.
Voir https://www.sec.gov/os/accessing-edgar-data
"""

from __future__ import annotations

import time
from typing import Any

import requests

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

RETRY_STATUSES = {429, 500, 502, 503, 504}


class EdgarError(RuntimeError):
    """Erreur renvoyée par l'API EDGAR."""


class EdgarClient:
    """Télécharge les données XBRL en respectant les règles d'accès de la SEC."""

    def __init__(
        self,
        user_agent: str,
        min_interval: float = 0.15,
        max_retries: int = 4,
        timeout: float = 30.0,
        session: requests.Session | None = None,
    ) -> None:
        if "@" not in user_agent:
            raise ValueError(
                "La SEC exige un User-Agent avec un courriel, "
                "par exemple « Prénom Nom prenom.nom@exemple.com »."
            )
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"})
        self._last_request = 0.0

    def _throttle(self) -> None:
        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def get_json(self, url: str) -> Any:
        """GET avec limitation de débit et nouvelles tentatives (backoff exponentiel)."""
        for attempt in range(self.max_retries + 1):
            self._throttle()
            response = self.session.get(url, timeout=self.timeout)
            if response.status_code == 200:
                return response.json()
            if response.status_code == 404:
                raise EdgarError(f"Introuvable : {url}")
            if response.status_code in RETRY_STATUSES and attempt < self.max_retries:
                time.sleep(2**attempt)
                continue
            raise EdgarError(f"HTTP {response.status_code} pour {url}")
        raise EdgarError(f"Échec après {self.max_retries} tentatives : {url}")

    def ticker_to_cik(self) -> dict[str, int]:
        """Correspondance symbole boursier → CIK (identifiant SEC de l'entreprise)."""
        data = self.get_json(TICKERS_URL)
        return {row["ticker"].upper(): int(row["cik_str"]) for row in data.values()}

    def company_facts(self, cik: int) -> dict[str, Any]:
        """Tous les faits XBRL déclarés par une entreprise, toutes années confondues."""
        return self.get_json(COMPANY_FACTS_URL.format(cik=cik))
