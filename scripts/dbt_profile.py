"""Crée le profil dbt (~/.dbt/profiles.yml) à partir de ~/.snowflake/connections.toml.

Usage :
    python scripts/dbt_profile.py           # refuse d'écraser un profil existant
    python scripts/dbt_profile.py --force
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from finrequest.snowflake_io import ConfigError, dbt_profile_yaml, load_connection


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="remplacer un profil existant")
    args = parser.parse_args()
    try:
        conn = load_connection()
    except ConfigError as e:
        print(f"Configuration : {e}")
        return 1
    path = Path.home() / ".dbt" / "profiles.yml"
    if path.exists() and not args.force:
        print(f"Un profil existe déjà : {path}. Rien n'est modifié (--force pour le remplacer).")
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dbt_profile_yaml(conn), encoding="utf-8")
    print(f"Profil dbt créé : {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
