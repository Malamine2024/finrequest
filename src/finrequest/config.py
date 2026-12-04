"""Lecture des fichiers de configuration (entreprises, indicateurs).

Le dossier de configuration est cherché, dans l'ordre :
1. dans la variable d'environnement FINREQUEST_CONFIG_DIR (les notebooks
   Databricks la règlent sur le dossier config/ du Git folder) ;
2. sinon dans le dossier config/ du dépôt (développement local, tests).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

REPO_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def config_dir() -> Path:
    env = os.environ.get("FINREQUEST_CONFIG_DIR")
    return Path(env) if env else REPO_CONFIG_DIR


def load_yaml(name: str, directory: Path | None = None) -> Any:
    with open((directory or config_dir()) / name, encoding="utf-8") as f:
        return yaml.safe_load(f)


def companies(directory: Path | None = None) -> list[dict[str, str]]:
    return load_yaml("companies.yml", directory)["companies"]


def indicator_concepts(directory: Path | None = None) -> set[str]:
    """Tous les concepts XBRL utiles aux indicateurs, alternatives comprises."""
    indicators = load_yaml("indicators.yml", directory)["indicators"]
    return {concept for ind in indicators for concept in ind["concepts"]}
