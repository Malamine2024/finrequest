"""Lecture des fichiers de configuration (entreprises, indicateurs)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def load_yaml(name: str, config_dir: Path = CONFIG_DIR) -> Any:
    with open(config_dir / name, encoding="utf-8") as f:
        return yaml.safe_load(f)


def companies(config_dir: Path = CONFIG_DIR) -> list[dict[str, str]]:
    return load_yaml("companies.yml", config_dir)["companies"]


def indicator_concepts(config_dir: Path = CONFIG_DIR) -> set[str]:
    """Tous les concepts XBRL utiles aux indicateurs, alternatives comprises."""
    indicators = load_yaml("indicators.yml", config_dir)["indicators"]
    return {concept for ind in indicators for concept in ind["concepts"]}
