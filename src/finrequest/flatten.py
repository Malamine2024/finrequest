"""Aplatissement du JSON « companyfacts » de la SEC en lignes tabulaires.

Structure du JSON source :
    {"cik": 19617, "entityName": "...",
     "facts": {"us-gaap": {"Assets": {"label": ..., "units": {"USD": [
         {"end": "2023-12-31", "val": 3875393000000, "accn": "...", "fy": 2023,
          "fp": "FY", "form": "10-K", "filed": "2024-02-16", "frame": "CY2023Q4I"},
         ...]}}}}}

Les noms de concepts sont des clés dynamiques : on aplatit en Python plutôt
que de laisser Spark inférer un schéma de plusieurs milliers de colonnes.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

FACT_COLUMNS = [
    "cik",
    "entity_name",
    "taxonomy",
    "concept",
    "label",
    "unit",
    "period_start",
    "period_end",
    "value",
    "fiscal_year",
    "fiscal_period",
    "form",
    "filed",
    "accession",
    "frame",
]

# Schéma Spark explicite (DDL) : évite l'inférence, qui échoue sur les colonnes vides.
FACT_SCHEMA_DDL = (
    "cik BIGINT, entity_name STRING, taxonomy STRING, concept STRING, label STRING, "
    "unit STRING, period_start STRING, period_end STRING, value DOUBLE, fiscal_year INT, "
    "fiscal_period STRING, form STRING, filed STRING, accession STRING, frame STRING"
)

DEFAULT_TAXONOMIES = ("us-gaap", "dei")


def iter_facts(
    doc: dict[str, Any],
    taxonomies: Iterable[str] = DEFAULT_TAXONOMIES,
    concepts: set[str] | None = None,
) -> Iterator[dict[str, Any]]:
    """Produit une ligne par fait déclaré.

    concepts : si fourni, ne garde que ces concepts (par ex. ceux de config/indicators.yml).
    """
    cik = int(doc["cik"])
    entity_name = doc.get("entityName")
    facts = doc.get("facts", {})
    for taxonomy in taxonomies:
        for concept, body in facts.get(taxonomy, {}).items():
            if concepts is not None and concept not in concepts:
                continue
            label = body.get("label")
            for unit, observations in body.get("units", {}).items():
                for obs in observations:
                    value = obs.get("val")
                    yield {
                        "cik": cik,
                        "entity_name": entity_name,
                        "taxonomy": taxonomy,
                        "concept": concept,
                        "label": label,
                        "unit": unit,
                        # Les faits « instantanés » (bilan) n'ont pas de date de début.
                        "period_start": obs.get("start"),
                        "period_end": obs.get("end"),
                        "value": float(value) if value is not None else None,
                        "fiscal_year": obs.get("fy"),
                        "fiscal_period": obs.get("fp"),
                        "form": obs.get("form"),
                        "filed": obs.get("filed"),
                        "accession": obs.get("accn"),
                        "frame": obs.get("frame"),
                    }


def flatten_company_facts(
    doc: dict[str, Any],
    taxonomies: Iterable[str] = DEFAULT_TAXONOMIES,
    concepts: set[str] | None = None,
) -> list[dict[str, Any]]:
    return list(iter_facts(doc, taxonomies, concepts))
