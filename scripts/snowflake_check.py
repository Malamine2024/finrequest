"""Teste la connexion Snowflake de l'utilisateur technique (étape C2).

Usage :
    python scripts/snowflake_check.py

Lit ~/.snowflake/connections.toml (section [finrequest]) ; la phrase de passe de la clé
vient de la variable PRIVATE_KEY_PASSPHRASE, sinon elle est demandée au clavier.
"""

from __future__ import annotations

import sys

from finrequest.snowflake_io import ConfigError, connect

EXPECTED = {
    "CURRENT_USER()": "FINREQUEST_SVC",
    "CURRENT_ROLE()": "FINREQUEST_ROLE",
    "CURRENT_WAREHOUSE()": "FINREQUEST_WH",
    "CURRENT_DATABASE()": "FINREQUEST",
    "CURRENT_SCHEMA()": "RAW",
}


def main() -> int:
    try:
        conn = connect()
    except ConfigError as e:
        print(f"Configuration : {e}")
        return 1
    except Exception as e:  # erreur renvoyée par Snowflake (clé, compte, droits…)
        print(f"Connexion refusée : {type(e).__name__} : {e}")
        return 1
    try:
        cur = conn.cursor()
        cur.execute("SELECT CURRENT_ACCOUNT(), " + ", ".join(EXPECTED))
        row = cur.fetchone()
    finally:
        conn.close()

    print(f"Compte : {row[0]}")
    ok = True
    for (label, expected), value in zip(EXPECTED.items(), row[1:], strict=True):
        good = value == expected
        ok &= good
        print(f"{'OK    ' if good else 'ÉCART '} {label:22s} {value}  (attendu : {expected})")
    print(
        "\nConnexion conforme."
        if ok
        else "\nConnexion établie, mais avec des écarts (voir ci-dessus)."
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
