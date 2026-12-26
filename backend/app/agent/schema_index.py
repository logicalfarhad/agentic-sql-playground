"""Phase 7: schema retrieval - find the few relevant tables in a large database.

Pagila has 15 tables: the agent can read the whole list. BIRD's warehouse has 75 from 11
domains, and real warehouses have thousands. Listing everything wastes context and invites
the model to pick a look-alike table from the wrong domain. So we index one short document
per table (name, description, columns and their comments) and search it per question:

  * lexical  BM25 over the words of the document. Exact names and terms ("lap", "driverid")
             match well; synonyms ("racer" for driver) don't.
  * semantic cosine similarity of embeddings (the memory's embedding model). Catches
             synonyms and paraphrases; can miss rare exact identifiers.
  * hybrid   both rankings merged with Reciprocal Rank Fusion (RRF): score = sum 1/(60 + rank).
             No score calibration needed, which is why RRF is the usual default.

If the embedding model is unreachable, hybrid quietly degrades to lexical.
"""

import logging
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

from app.config import get_settings

log = logging.getLogger(__name__)

RRF_K = 60
_WORD = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    # driver_standings -> driver, standings; "driverId" is already lower case in the catalogue.
    return _WORD.findall(text.lower().replace("_", " "))


@dataclass(frozen=True)
class TableDoc:
    table: str
    description: str
    text: str  # what gets indexed


def table_docs(schema: list[dict], descriptions: dict[str, str] | None = None) -> list[TableDoc]:
    """One document per table from `list_schema()` output (+ curated descriptions)."""
    docs = []
    for t in schema:
        desc = (descriptions or {}).get(t["table"]) or t.get("description") or ""
        cols = "; ".join(
            c["name"] + (f" ({c['description']})" if c.get("description") else "")
            for c in t["columns"]
        )
        docs.append(TableDoc(t["table"], desc, f"{t['table']}: {desc}\nColumns: {cols}"))
    return docs


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.docs = [Counter(d) for d in docs]
        self.lengths = [len(d) for d in docs]
        self.avg = sum(self.lengths) / max(len(docs), 1)
        df = Counter(w for d in self.docs for w in d)
        n = len(docs)
        self.idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}
        self.k1, self.b = k1, b

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for doc, length in zip(self.docs, self.lengths, strict=True):
            s = 0.0
            for w in set(query):
                f = doc.get(w, 0)
                if f:
                    norm = f + self.k1 * (1 - self.b + self.b * length / self.avg)
                    s += self.idf[w] * f * (self.k1 + 1) / norm
            out.append(s)
        return out


def _ranks(scores: list[float]) -> list[int]:
    """Indices sorted best first, dropping zero scores."""
    return [i for i in sorted(range(len(scores)), key=lambda i: -scores[i]) if scores[i] > 0]


def rrf(*rankings: list[int]) -> list[int]:
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking):
            fused[i] = fused.get(i, 0.0) + 1 / (RRF_K + rank + 1)
    return sorted(fused, key=lambda i: -fused[i])


class SchemaIndex:
    def __init__(self, docs: list[TableDoc], embeddings=None):
        self.docs = docs
        self.bm25 = BM25([tokenize(d.text) for d in docs])
        self.embeddings = embeddings
        self._vectors: list[list[float]] | None = None

    def _semantic(self, query: str) -> list[int]:
        if self._vectors is None:
            self._vectors = self.embeddings.embed_documents([d.text[:2000] for d in self.docs])
        q = self.embeddings.embed_query(query)
        sims = [_cosine(q, v) for v in self._vectors]
        return sorted(range(len(sims)), key=lambda i: -sims[i])

    def search(self, query: str, k: int, mode: str = "hybrid") -> list[TableDoc]:
        lexical = _ranks(self.bm25.scores(tokenize(query)))
        ranking = lexical
        if mode in ("hybrid", "semantic") and self.embeddings is not None:
            try:
                semantic = self._semantic(query)
                ranking = semantic if mode == "semantic" else rrf(lexical, semantic)
            except Exception as e:  # noqa: BLE001 - embedding server down: lexical still works
                log.warning("Semantic schema search unavailable (%s); using BM25 only", e)
                self.embeddings = None
        return [self.docs[i] for i in ranking[:k]]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


@lru_cache
def default_embeddings():
    """The memory's embedding model, or None if it can't be created."""
    s = get_settings()
    if s.schema_retrieval == "lexical":
        return None
    try:
        from langchain.embeddings import init_embeddings

        kwargs = {"base_url": s.ollama_base_url} if s.embedding_model.startswith("ollama:") else {}
        return init_embeddings(s.embedding_model, **kwargs)
    except Exception as e:  # noqa: BLE001
        log.warning("No embeddings for schema retrieval (%s); using BM25 only", e)
        return None
