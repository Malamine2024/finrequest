"""Téléchargement des derniers rapports 10-K (texte) depuis votre ordinateur.

Les fichiers arrivent dans data/bronze/filings/ ; envoyez-les ensuite dans le
volume Databricks avec la CLI :
    databricks fs cp -r data\\bronze\\filings
        dbfs:/Volumes/workspace/finrequest_bronze/raw/filings --overwrite

Usage :
    python scripts/ingest_filings_local.py --user-agent "Prénom Nom courriel@exemple.com"
    python scripts/ingest_filings_local.py --user-agent "..." --years 3 --limit 2
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from finrequest.config import companies
from finrequest.edgar import EdgarClient
from finrequest.filings import ingest_filings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user-agent", required=True, help="Nom et courriel, exigés par la SEC")
    parser.add_argument("--out", type=Path, default=Path("data/bronze"))
    parser.add_argument("--years", type=int, default=3, help="Nombre de 10-K par entreprise")
    parser.add_argument(
        "--limit", type=int, default=None, help="Seulement les N premières entreprises"
    )
    args = parser.parse_args()

    selected = companies()[: args.limit]
    log = ingest_filings(EdgarClient(args.user_agent), selected, args.out, limit=args.years)

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "filings_log.json").write_text(json.dumps(log, indent=2), encoding="utf-8")

    ok = sum(e["status"] in ("ok", "skipped") for e in log)
    total_mb = (
        sum(p.stat().st_size for p in (args.out / "filings").rglob("*") if p.is_file()) / 1e6
        if (args.out / "filings").exists()
        else 0
    )
    print(f"{ok}/{len(log)} rapports disponibles dans {args.out / 'filings'} ({total_mb:.0f} Mo)")
    for e in log:
        if e["status"] == "error":
            print(f"  ÉCHEC {e['ticker']} {e.get('accession', '')} : {e['error']}")


if __name__ == "__main__":
    main()
