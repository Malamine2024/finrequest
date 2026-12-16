"""Charge la sauvegarde Databricks (Parquet) dans Snowflake, schéma FINREQUEST.RAW (étape C3).

Chaque dossier de la sauvegarde devient une table (même nom, en majuscules), remplacée à
chaque lancement. Les nombres de lignes sont ensuite relus dans Snowflake et comparés
à comptes.csv.

Usage :
    python scripts/load_snowflake.py
    python scripts/load_snowflake.py --toutes        # toutes les tables sauf filing_chunks
    python scripts/load_snowflake.py --sauvegarde CHEMIN
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from finrequest.snowflake_io import ConfigError, connect, load_table, read_counts, tables_to_load

DEFAULT_BACKUP = Path("data") / "sauvegarde_databricks"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sauvegarde", type=Path, default=DEFAULT_BACKUP)
    parser.add_argument(
        "--toutes", action="store_true", help="toutes les tables sauf filing_chunks"
    )
    args = parser.parse_args()

    counts = read_counts(args.sauvegarde)
    tables = tables_to_load(counts, all_tables=args.toutes)
    expected = dict(zip(counts["dossier"], counts["lignes"], strict=True))

    try:
        conn = connect()
    except ConfigError as e:
        print(f"Configuration : {e}")
        return 1

    results = []
    try:
        cur = conn.cursor()
        for table in tables:
            df = pd.read_parquet(args.sauvegarde / table)
            written = load_table(conn, df, table)
            cur.execute(f"SELECT COUNT(*) FROM {table.upper()}")
            in_snowflake = cur.fetchone()[0]
            results.append((table, expected[table], written, in_snowflake))
            print(
                f"{table:25s} sauvegarde {expected[table]:>7}  écrites {written:>7}  "
                f"Snowflake {in_snowflake:>7}"
            )
    finally:
        conn.close()

    ok = all(exp == wr == sf for _, exp, wr, sf in results)
    print("\nIDENTIQUE" if ok else "\nDIFFERENCE : voir les lignes ci-dessus")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
