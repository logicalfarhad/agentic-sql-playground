"""Loads the semantic layer (semantic/<dataset>.yaml) - business meaning on top of the schema.

The dataset is chosen by the DATASET setting: "pagila" (the app) or "bird" (the evals). Every
section is optional; a dataset without business definitions just has an empty glossary.
"""

import re
from functools import lru_cache
from pathlib import Path

import yaml

from app.config import get_settings

SEMANTIC_DIR = Path(__file__).parent / "semantic"


def semantic_layer_path() -> Path:
    return SEMANTIC_DIR / f"{get_settings().dataset}.yaml"


@lru_cache
def load_semantic_layer() -> dict:
    with semantic_layer_path().open(encoding="utf-8") as f:
        layer = yaml.safe_load(f) or {}
    layer.setdefault("dataset", {})
    layer["dataset"].setdefault("name", get_settings().dataset)
    layer["dataset"].setdefault("description", "")
    layer["dataset"].setdefault("conventions", [])
    for section in ("tables", "metrics", "synonyms", "linkable_columns"):
        layer[section] = layer.get(section) or {}
    layer["joins"] = layer.get("joins") or []
    return layer


def table_info(table: str) -> dict:
    return load_semantic_layer()["tables"].get(table, {})


def joins_for(tables: set[str], extra: list[str] = ()) -> list[str]:
    """Join conditions that touch any of the given tables (curated ones, then `extra`)."""
    out = []
    for j in [*load_semantic_layer()["joins"], *extra]:
        left, right = (side.strip().split(".")[0] for side in j.split("="))
        if (left in tables or right in tables) and j not in out:
            out.append(j)
    return out


def search_glossary(term: str) -> dict:
    """Metrics and synonyms whose name, synonyms or definition mention `term`."""
    layer = load_semantic_layer()
    t = term.lower().strip()
    metrics = {
        name: m
        for name, m in layer["metrics"].items()
        if t in name.replace("_", " ")
        or name.replace("_", " ") in t
        or any(t in s or s in t for s in m.get("synonyms", []))
    }
    synonyms = {
        word: target for word, target in layer["synonyms"].items() if t == word or word in t.split()
    }
    return {"metrics": metrics, "synonyms": synonyms}


def metrics_in(question: str) -> list[str]:
    """Metrics the question names, by name or synonym, as whole words ("revenue", "sales")."""
    found = []
    for name, metric in load_semantic_layer()["metrics"].items():
        words = [name.replace("_", " "), *metric.get("synonyms", [])]
        pattern = "|".join(re.escape(w) for w in words)
        if re.search(rf"\b(?:{pattern})\b", question, re.IGNORECASE):
            found.append(name.replace("_", " "))
    return found
