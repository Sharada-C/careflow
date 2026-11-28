"""Text -> vector. Two implementations behind one function.

1. Ollama embeddings (semantic) when the server and the embedding model are available.
2. A deterministic hashing embedder (lexical: shared words and word pairs) used when Ollama is not
   there, so ingestion, search and the tests work offline. It matches wording, not meaning, and the
   README says so.

Each chunk stores the name of the model that embedded it; a query is always embedded with the same
model as the chunk it is compared to.
"""

from __future__ import annotations

import hashlib
import math
import re

import numpy as np

from app.core.config import settings
from app.services import llm

HASH_MODEL = "hashing-v1"
DIM = 512
STOPWORDS = frozenset(
    "a an the and or of to in on at for by with is are was were be been it its this that these those "
    "what which who whom how when where why do does did can could should would will shall may might "
    "i we you they he she them our your their from as if then than so not no any all about into over "
    "there here has have had also more most such per".split()
)


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [_stem(w) for w in words if w not in STOPWORDS and len(w) > 1]


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _bucket(feature: str) -> tuple[int, float]:
    digest = hashlib.md5(feature.encode(), usedforsecurity=False).digest()
    return int.from_bytes(digest[:4], "big") % DIM, 1.0 if digest[4] & 1 else -1.0


def hash_embed(text: str) -> list[float]:
    toks = tokens(text)
    vec = np.zeros(DIM)
    counts: dict[str, int] = {}
    for t in toks:
        counts[t] = counts.get(t, 0) + 1
    for a, b in zip(toks, toks[1:], strict=False):
        counts[f"{a}_{b}"] = counts.get(f"{a}_{b}", 0) + 1
    for feature, n in counts.items():
        idx, sign = _bucket(feature)
        weight = 1.0 + math.log(n)
        vec[idx] += sign * weight * (0.7 if "_" in feature else 1.0)
    norm = float(np.linalg.norm(vec))
    return (vec / norm).tolist() if norm else vec.tolist()


def embed_texts(texts: list[str]) -> tuple[list[list[float]], str]:
    """Embed with Ollama if possible, else hashing. Returns (vectors, model_name)."""
    try:
        return llm.embed(texts), settings.embedding_model
    except llm.LlmUnavailable:
        return [hash_embed(t) for t in texts], HASH_MODEL


def embed_query(text: str, model_name: str) -> list[float] | None:
    """Embed a query with a *specific* model. None if that model cannot be reached."""
    if model_name == HASH_MODEL:
        return hash_embed(text)
    try:
        return llm.embed([text])[0]
    except llm.LlmUnavailable:
        return None


def cosine(a: list[float], b: list[float]) -> float:
    va, vb = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    return float(va @ vb / denom) if denom else 0.0


def lexical_score(query: str, text: str) -> float:
    """Fraction of the query's content words found in the text (fallback when a query cannot be
    embedded with the chunks' model)."""
    q = set(tokens(query))
    return len(q & set(tokens(text))) / len(q) if q else 0.0


def idf_weights(vectors: list[list[float]]) -> np.ndarray:
    """Inverse document frequency per hash bucket, from the stored chunk vectors. Words that appear
    in every chunk (patient, hospital...) get low weight, distinctive ones high weight."""
    if not vectors:
        return np.ones(DIM)
    df = (np.abs(np.asarray(vectors)) > 0).sum(axis=0)
    return np.log((len(vectors) + 1) / (df + 1)) + 1.0


def weighted_cosine(a: list[float], b: list[float], idf: np.ndarray) -> float:
    va, vb = np.asarray(a) * idf, np.asarray(b) * idf
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    return float(va @ vb / denom) if denom else 0.0
