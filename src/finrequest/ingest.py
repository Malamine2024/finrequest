"""Ingestion bronze : téléchargement brut des faits XBRL, sans transformation.

Les fichiers sont rangés par entreprise et par date d'ingestion, ce qui garde
l'historique et permet de rejouer la couche silver sans rappeler la SEC :
    <racine>/xbrl/cik=0000019617/ingest_date=2026-12-01/companyfacts.json
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from finrequest.edgar import EdgarClient, EdgarError


def bronze_path(root: Path, cik: int, ingest_date: date) -> Path:
    return (
        root
        / "xbrl"
        / f"cik={cik:010d}"
        / f"ingest_date={ingest_date.isoformat()}"
        / "companyfacts.json"
    )


def ingest_companies(
    client: EdgarClient,
    companies: list[dict[str, str]],
    root: Path,
    ingest_date: date | None = None,
) -> list[dict[str, Any]]:
    """Télécharge chaque entreprise et renvoie le journal d'ingestion (une ligne par entreprise).

    Une entreprise en échec n'arrête pas les autres : l'erreur est consignée dans le journal.
    """
    ingest_date = ingest_date or date.today()
    ciks = client.ticker_to_cik()
    log: list[dict[str, Any]] = []

    for company in companies:
        ticker = company["ticker"].upper()
        record: dict[str, Any] = {
            "ticker": ticker,
            "sector": company.get("sector"),
            # Un CIK écrit dans companies.yml prime sur la table de la SEC
            # (utile quand une entreprise change de symbole boursier).
            "cik": int(company["cik"]) if company.get("cik") else ciks.get(ticker),
            "ingest_date": ingest_date.isoformat(),
            "ingested_at": datetime.now(UTC).isoformat(),
            "path": None,
            "bytes": None,
            "status": "ok",
            "error": None,
        }
        if record["cik"] is None:
            record.update(
                status="error",
                error="symbole introuvable dans company_tickers.json : "
                "ajoutez son cik dans companies.yml",
            )
            log.append(record)
            continue
        try:
            facts = client.company_facts(record["cik"])
            path = bronze_path(root, record["cik"], ingest_date)
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(facts)
            path.write_text(payload, encoding="utf-8")
            record.update(path=str(path), bytes=len(payload))
        except EdgarError as exc:
            record.update(status="error", error=str(exc))
        log.append(record)

    return log
