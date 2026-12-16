"""Crée la paire de clés de l'utilisateur technique Snowflake FINREQUEST_SVC.

Écrit dans ~/.snowflake/ (hors du dépôt) :
  - finrequest_svc_key.p8   clé privée, chiffrée par votre phrase de passe (ne la partagez jamais)
  - finrequest_svc_key.pub  clé publique
  - connections.toml        modèle de connexion, s'il n'existe pas encore

Affiche ensuite la clé publique sur une ligne, à coller dans snowflake/service_user.sql
(dans Snowsight), et son empreinte, à comparer avec celle que Snowflake affichera.

Usage :
    python scripts/snowflake_keypair.py            # refuse d'écraser une clé existante
    python scripts/snowflake_keypair.py --force    # remplace la clé (l'ancienne ne marchera plus)
    python scripts/snowflake_keypair.py --afficher # réaffiche la clé publique existante
"""

from __future__ import annotations

import argparse
import getpass
import sys

from finrequest.snowflake_io import (
    KEY_FILENAME,
    PUBLIC_KEY_FILENAME,
    connections_template,
    generate_keypair,
    public_key_body,
    public_key_fingerprint,
    snowflake_home,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="remplacer une clé existante")
    parser.add_argument(
        "--afficher", action="store_true", help="réafficher la clé publique existante"
    )
    args = parser.parse_args()

    home = snowflake_home()
    home.mkdir(parents=True, exist_ok=True)
    private_path = home / KEY_FILENAME
    public_path = home / PUBLIC_KEY_FILENAME

    if args.afficher:
        if not public_path.exists():
            print(f"Aucune clé publique : {public_path}. Lancez le script sans --afficher.")
            return 1
        public_pem = public_path.read_bytes()
        print("=== Clé publique (une ligne, à coller entre les apostrophes) ===")
        print(public_key_body(public_pem))
        print("\n=== Empreinte (doit égaler RSA_PUBLIC_KEY_FP dans DESC USER) ===")
        print(public_key_fingerprint(public_pem))
        return 0

    if private_path.exists() and not args.force:
        print(f"Une clé existe déjà : {private_path}")
        print("Rien n'est modifié. Pour la remplacer : ajoutez --force.")
        return 1

    print("Choisissez une phrase de passe (12 caractères au moins). Rien ne s'affiche en tapant.")
    passphrase = getpass.getpass("Phrase de passe : ")
    if passphrase != getpass.getpass("Confirmez     : "):
        print("Les deux saisies diffèrent. Rien n'est écrit.")
        return 1
    try:
        private_pem, public_pem = generate_keypair(passphrase)
    except ValueError as e:
        print(e)
        return 1

    private_path.write_bytes(private_pem)
    public_path.write_bytes(public_pem)
    print(f"\nClé privée  : {private_path}")
    print(f"Clé publique: {public_path}")

    toml_path = home / "connections.toml"
    if toml_path.exists():
        print(f"connections.toml existe déjà, il n'est pas modifié : {toml_path}")
    else:
        toml_path.write_text(connections_template(private_path), encoding="utf-8")
        print(f"Modèle créé : {toml_path}  (remplissez la ligne account)")

    print("\n=== Clé publique, à coller entre les apostrophes dans snowflake/service_user.sql ===")
    print(public_key_body(public_pem))
    print("\n=== Empreinte (doit égaler RSA_PUBLIC_KEY_FP dans DESC USER FINREQUEST_SVC) ===")
    print(public_key_fingerprint(public_pem))
    return 0


if __name__ == "__main__":
    sys.exit(main())
