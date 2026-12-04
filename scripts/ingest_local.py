"""Ingestion bronze depuis votre ordinateur.

À utiliser si le calcul Databricks n'a pas accès à data.sec.gov : on télécharge
ici, puis on téléverse le dossier « data/bronze » dans le volume Unity Catalog
(Catalog Explorer → volume → Upload, ou `databricks fs cp -r`).
Plus tard, Azure Data Factory remplacera ce script.

Usage :
    python scripts/ingest_local.py --user-agent "Prénom Nom courriel@exemple.com"
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from finrequest.config import companies
from finrequest.edgar import EdgarClient
from finrequest.ingest import ingest_companies


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user-agent", required=True, help="Nom et courriel, exigés par la SEC")
    parser.add_argument("--out", type=Path, default=Path("data/bronze"))
    parser.add_argument(
        "--limit", type=int, default=None, help="Seulement les N premières entreprises"
    )
    args = parser.parse_args()

    selected = companies()[: args.limit]
    log = ingest_companies(EdgarClient(args.user_agent), selected, args.out)

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "ingestion_log.json").write_text(json.dumps(log, indent=2), encoding="utf-8")

    ok = sum(r["status"] == "ok" for r in log)
    print(f"{ok}/{len(log)} entreprises téléchargées dans {args.out}")
    for r in log:
        if r["status"] != "ok":
            print(f"  ÉCHEC {r['ticker']} : {r['error']}")


if __name__ == "__main__":
    main()
