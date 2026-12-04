"""Lecture des fichiers de configuration (entreprises, indicateurs).

Les fichiers YAML sont livrés avec le paquet, dans src/finrequest/data/ :
installé sur Databricks avec pip, le paquet emporte sa configuration et ne
dépend d'aucun fichier du Git folder. Pour essayer une autre configuration,
réglez la variable d'environnement FINREQUEST_CONFIG_DIR sur un autre dossier.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

PACKAGE_CONFIG_DIR = Path(__file__).resolve().parent / "data"


def config_dir() -> Path:
    env = os.environ.get("FINREQUEST_CONFIG_DIR")
    return Path(env) if env else PACKAGE_CONFIG_DIR


def load_yaml(name: str, directory: Path | None = None) -> Any:
    with open((directory or config_dir()) / name, encoding="utf-8") as f:
        return yaml.safe_load(f)


def companies(directory: Path | None = None) -> list[dict[str, str]]:
    return load_yaml("companies.yml", directory)["companies"]


def indicator_concepts(directory: Path | None = None) -> set[str]:
    """Tous les concepts XBRL utiles aux indicateurs, alternatives comprises."""
    indicators = load_yaml("indicators.yml", directory)["indicators"]
    return {concept for ind in indicators for concept in ind["concepts"]}
