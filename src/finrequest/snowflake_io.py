"""Connexion à Snowflake et chargement des tables sauvegardées (phase C).

- Paire de clés : l'utilisateur technique FINREQUEST_SVC se connecte avec une clé
  privée chiffrée (PKCS#8), jamais avec un mot de passe.
- Connexion : paramètres lus dans ~/.snowflake/connections.toml (hors du dépôt),
  phrase de passe dans la variable d'environnement PRIVATE_KEY_PASSPHRASE.
- Chargement : les fichiers Parquet de la sauvegarde Databricks vont dans
  FINREQUEST.RAW, une table par dossier.

Les bibliothèques `cryptography` et `snowflake-connector-python` ne sont importées
qu'au moment où l'on s'en sert : le reste du paquet n'en dépend pas.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tomllib
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

CONNECTION_NAME = "finrequest"
PASSPHRASE_ENV = "PRIVATE_KEY_PASSPHRASE"
KEY_FILENAME = "finrequest_svc_key.p8"
PUBLIC_KEY_FILENAME = "finrequest_svc_key.pub"
REQUIRED_KEYS = ("account", "user", "role", "warehouse", "database", "schema", "private_key_file")
ACCOUNT_PLACEHOLDER = "A_REMPLIR"

# Tables chargées par défaut (les autres sont disponibles avec --toutes).
DEFAULT_TABLES = (
    "annual_indicators",
    "indicator_coverage",
    "balance_sheet_check",
    "plausibility_flags",
    "agent_evaluation",
)
# Trop volumineuse et inutile pour l'analyse : jamais chargée.
EXCLUDED_TABLES = ("filing_chunks",)


class ConfigError(ValueError):
    """Configuration de connexion absente ou incorrecte (message destiné à l'utilisateur)."""


# --------------------------------------------------------------------------- dossiers


def snowflake_home() -> Path:
    """Dossier des fichiers Snowflake de l'utilisateur (SNOWFLAKE_HOME ou ~/.snowflake)."""
    return Path(os.environ.get("SNOWFLAKE_HOME") or Path.home() / ".snowflake")


# --------------------------------------------------------------------------- clés


def generate_keypair(passphrase: str, key_size: int = 2048) -> tuple[bytes, bytes]:
    """Crée une paire RSA : clé privée PKCS#8 chiffrée par la phrase de passe, clé publique."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    if len(passphrase) < 12:
        raise ValueError("La phrase de passe doit compter au moins 12 caractères.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=key_size)
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.BestAvailableEncryption(passphrase.encode()),
    )
    public_pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem


def public_key_body(public_pem: bytes) -> str:
    """Clé publique sur une seule ligne, sans les lignes -----BEGIN/END----- (pour Snowflake)."""
    lines = public_pem.decode().strip().splitlines()
    return "".join(line.strip() for line in lines if not line.startswith("-----"))


def public_key_fingerprint(public_pem: bytes) -> str:
    """Empreinte au format affiché par Snowflake (RSA_PUBLIC_KEY_FP) : SHA256:<base64>."""
    der = base64.b64decode(public_key_body(public_pem))
    return "SHA256:" + base64.b64encode(hashlib.sha256(der).digest()).decode()


def connections_template(private_key_file: Path) -> str:
    """Contenu initial de connections.toml ; seule la ligne account reste à remplir."""
    key_path = private_key_file.as_posix()
    return (
        "# Connexion FinRequest (hors du dépôt). Seule la ligne account est à remplir.\n"
        "# La phrase de passe de la clé n'est jamais écrite ici :\n"
        "# variable d'environnement PRIVATE_KEY_PASSPHRASE.\n"
        f"[{CONNECTION_NAME}]\n"
        f'account = "{ACCOUNT_PLACEHOLDER}"   # forme ORGNAME-ACCOUNTNAME (Snowsight : Account)\n'
        'user = "FINREQUEST_SVC"\n'
        'role = "FINREQUEST_ROLE"\n'
        'warehouse = "FINREQUEST_WH"\n'
        'database = "FINREQUEST"\n'
        'schema = "RAW"\n'
        f'private_key_file = "{key_path}"\n'
    )


# --------------------------------------------------------------------------- configuration


def validate_account(account: str) -> str:
    """Vérifie l'identifiant du compte et renvoie sa forme acceptée par le connecteur."""
    value = account.strip()
    if not value or value == ACCOUNT_PLACEHOLDER:
        raise ConfigError(
            "La ligne account de connections.toml n'est pas remplie. Dans Snowsight : votre nom "
            "en bas à gauche → Account → copiez l'identifiant (forme ORGNAME-ACCOUNTNAME)."
        )
    value = re.sub(r"^https?://", "", value)
    value = re.sub(r"\.snowflakecomputing\.com/?$", "", value, flags=re.IGNORECASE)
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", value):
        raise ConfigError(
            f"Identifiant de compte inattendu : {account!r}. Attendu : ORGNAME-ACCOUNTNAME "
            "(lettres, chiffres, tirets), sans espace."
        )
    if "-" not in value and "." not in value:
        raise ConfigError(
            f"Identifiant de compte incomplet : {account!r}. Il faut le nom de l'organisation et "
            "celui du compte, séparés par un tiret (ORGNAME-ACCOUNTNAME)."
        )
    return value


def load_connection(name: str = CONNECTION_NAME, path: Path | None = None) -> dict[str, str]:
    """Lit et vérifie la section `name` de connections.toml."""
    path = path or snowflake_home() / "connections.toml"
    if not path.exists():
        raise ConfigError(
            f"Fichier absent : {path}. Lancez d'abord scripts/snowflake_keypair.py, qui le crée."
        )
    with path.open("rb") as f:
        data = tomllib.load(f)
    if name not in data:
        raise ConfigError(f"Section [{name}] absente de {path}.")
    conn = {k: str(v) for k, v in data[name].items()}
    missing = [k for k in REQUIRED_KEYS if not conn.get(k, "").strip()]
    if missing:
        raise ConfigError(f"Dans [{name}] de {path}, il manque : {', '.join(missing)}.")
    conn["account"] = validate_account(conn["account"])
    if not Path(conn["private_key_file"]).exists():
        raise ConfigError(f"Clé privée introuvable : {conn['private_key_file']}.")
    return conn


def get_passphrase(interactive: bool = True) -> str:
    """Phrase de passe de la clé : variable d'environnement, sinon demandée au clavier."""
    value = os.environ.get(PASSPHRASE_ENV, "")
    if value:
        return value
    if interactive:
        import getpass

        value = getpass.getpass("Phrase de passe de la clé Snowflake : ")
    if not value:
        raise ConfigError(
            f"Phrase de passe absente : définissez la variable {PASSPHRASE_ENV} "
            "ou lancez le script dans un terminal pour la saisir."
        )
    return value


def connect(name: str = CONNECTION_NAME, path: Path | None = None):
    """Ouvre une connexion Snowflake avec la clé de l'utilisateur technique."""
    import warnings

    import snowflake.connector

    conn = load_connection(name, path)
    passphrase = get_passphrase()
    with warnings.catch_warnings():
        # Avertissement du connecteur 5.x sur un réglage futur, sans effet ici.
        warnings.simplefilter("ignore", FutureWarning)
        return snowflake.connector.connect(
            account=conn["account"],
            user=conn["user"],
            role=conn["role"],
            warehouse=conn["warehouse"],
            database=conn["database"],
            schema=conn["schema"],
            authenticator="SNOWFLAKE_JWT",
            private_key_file=conn["private_key_file"],
            private_key_file_pwd=passphrase,
            application="finrequest",
        )


def dbt_profile_yaml(conn: dict[str, str], threads: int = 4) -> str:
    """profiles.yml de dbt pour Snowflake, à partir de la connexion de connections.toml.

    La phrase de passe n'y est pas écrite : dbt la lit dans PRIVATE_KEY_PASSPHRASE.
    """
    key_path = Path(conn["private_key_file"]).as_posix()
    return (
        "# Profil dbt de FinRequest (hors du dépôt), créé par scripts/dbt_profile.py.\n"
        "finrequest:\n"
        "  target: snowflake\n"
        "  outputs:\n"
        "    snowflake:\n"
        "      type: snowflake\n"
        f'      account: "{conn["account"]}"\n'
        f'      user: "{conn["user"]}"\n'
        f'      role: "{conn["role"]}"\n'
        f'      warehouse: "{conn["warehouse"]}"\n'
        f'      database: "{conn["database"]}"\n'
        "      schema: STAGING\n"
        f'      private_key_path: "{key_path}"\n'
        f"      private_key_passphrase: \"{{{{ env_var('{PASSPHRASE_ENV}') }}}}\"\n"
        f"      threads: {threads}\n"
        "      client_session_keep_alive: false\n"
    )


# --------------------------------------------------------------------------- chargement


def read_counts(backup_dir: Path) -> pd.DataFrame:
    """Lit comptes.csv (écrit par la cellule d'export Databricks), lignes exportées seulement."""
    path = backup_dir / "comptes.csv"
    if not path.exists():
        raise FileNotFoundError(f"{path} introuvable : est-ce bien le dossier de la sauvegarde ?")
    counts = pd.read_csv(path)
    return counts[counts["statut"] == "ok"].reset_index(drop=True)


def tables_to_load(counts: pd.DataFrame, all_tables: bool = False) -> list[str]:
    """Dossiers à charger : la sélection par défaut, ou toutes les tables sauf les exclues."""
    available = list(counts["dossier"])
    if all_tables:
        return [t for t in available if t not in EXCLUDED_TABLES]
    missing = [t for t in DEFAULT_TABLES if t not in available]
    if missing:
        raise ValueError(f"Absentes de la sauvegarde : {', '.join(missing)}.")
    return list(DEFAULT_TABLES)


def _to_json(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, list | dict):
        return json.dumps(value, ensure_ascii=False, default=str)
    return value


def prepare_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Prépare une table pour Snowflake.

    - Noms de colonnes en majuscules : identifiants Snowflake simples, sans guillemets.
    - Listes, tableaux et dictionnaires (types imbriqués de Spark) convertis en texte JSON.
    """
    out = df.copy()
    out.columns = [str(c).upper() for c in out.columns]
    for col in out.columns:
        if out[col].dtype == object:
            sample = out[col].dropna().head(50)
            if any(isinstance(v, list | dict | np.ndarray) for v in sample):
                out[col] = out[col].map(_to_json)
    return out


def load_table(conn, df: pd.DataFrame, table: str) -> int:
    """Remplace FINREQUEST.RAW.<TABLE> par df ; renvoie le nombre de lignes écrites."""
    from snowflake.connector.pandas_tools import write_pandas

    ok, _, nrows, _ = write_pandas(
        conn,
        prepare_frame(df),
        table_name=table.upper(),
        auto_create_table=True,
        overwrite=True,
        quote_identifiers=False,
        use_logical_type=True,
    )
    if not ok:
        raise RuntimeError(f"Échec du chargement de {table}.")
    return int(nrows)
