"""Loads the semantic layer (semantic/pagila.yaml) - business meaning on top of the schema."""

from functools import lru_cache
from pathlib import Path

import yaml

_PATH = Path(__file__).parent / "semantic" / "pagila.yaml"


@lru_cache
def load_semantic_layer() -> dict:
    with _PATH.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def table_info(table: str) -> dict:
    return load_semantic_layer()["tables"].get(table, {})


def joins_for(tables: set[str]) -> list[str]:
    """Join conditions that touch any of the given tables."""
    out = []
    for j in load_semantic_layer()["joins"]:
        left, right = (side.strip().split(".")[0] for side in j.split("="))
        if left in tables or right in tables:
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
