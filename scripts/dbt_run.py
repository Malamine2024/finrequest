"""Lance une commande dbt sur Snowflake, en demandant la phrase de passe de la clé.

La phrase de passe est passée à dbt par la variable PRIVATE_KEY_PASSPHRASE, pour cette
seule commande : elle n'est écrite nulle part et ne reste pas dans la session PowerShell.

Usage (depuis la racine du projet) :
    python scripts/dbt_run.py debug       # teste la connexion
    python scripts/dbt_run.py build       # crée les modèles et lance les tests
    python scripts/dbt_run.py docs generate
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from finrequest.snowflake_io import PASSPHRASE_ENV, ConfigError, get_passphrase

PROJECT_DIR = Path(__file__).resolve().parent.parent / "dbt"


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    dbt = shutil.which("dbt")
    if dbt is None:
        print('dbt introuvable : pip install -e ".[dbt]" dans le .venv activé.')
        return 1
    try:
        env = {**os.environ, PASSPHRASE_ENV: get_passphrase()}
    except ConfigError as e:
        print(e)
        return 1
    return subprocess.call([dbt, *sys.argv[1:]], cwd=PROJECT_DIR, env=env)


if __name__ == "__main__":
    sys.exit(main())
