"""Text embedding.

`Embedder` is the boundary. Two implementations:

- `HashingEmbedder`: deterministic, dependency-free bag-of-words hashing. It's the
  default for dev and tests (no model, no network), but it only matches shared words,
  not meaning.
- `FastEmbedEmbedder`: a real semantic model (default BAAI/bge-small-en-v1.5, 384-d)
  run locally on ONNX via `fastembed`. No API key, no per-query cost. The production
  image bakes the model in at build time, so nothing is downloaded at runtime.

Every embedder has a stable `name`. The pgvector store records which embedder built
the corpus and refuses to mix them (see PgVectorStore.ensure_embedder).
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any, Protocol

_TOKEN = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    name: str
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    return vec if norm == 0 else [v / norm for v in vec]


class HashingEmbedder:
    """Hashes tokens into a fixed-dimension L2-normalized vector. Deterministic, so
    cosine similarity is stable across runs and machines."""

    def __init__(self, dim: int = 256) -> None:
        self.dim = dim
        self.name = f"hashing-{dim}"

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for token in _TOKEN.findall(text.lower()):
            h = int(hashlib.md5(token.encode()).hexdigest(), 16)
            vec[h % self.dim] += 1.0 if (h >> 8) & 1 else -1.0
        return _normalize(vec)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self.embed(text)


class FastEmbedEmbedder:
    """Local semantic embeddings via fastembed (ONNX). Documents and queries use the
    model's own passage/query encodings, which matters for bge-style models."""

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5", cache_dir: str | None = None) -> None:
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:  # pragma: no cover - depends on the optional extra
            raise RuntimeError(
                "GEOGLOBE_RAG_EMBEDDER=fastembed needs the 'semantic' extra: "
                "pip install 'geoglobe-api[semantic]'"
            ) from exc
        try:
            self._model: Any = TextEmbedding(model_name=model, cache_dir=cache_dir)
        except Exception as exc:  # offline with no cached copy, unknown model name, ...
            raise RuntimeError(
                f"Could not load embedding model {model!r} (cache: {cache_dir or 'default'}). "
                "The production image bakes it in at build time; if it was built with "
                "BAKE_EMBEDDING_MODEL=false, set GEOGLOBE_RAG_EMBEDDER=hashing instead."
            ) from exc
        self.name = f"fastembed:{model}"
        self.dim = len(self.embed_query("dimension probe"))

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [_normalize([float(x) for x in v]) for v in self._model.passage_embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        vec = next(iter(self._model.query_embed(text)))
        return _normalize([float(x) for x in vec])


def build_embedder(kind: str, model: str, cache_dir: str | None) -> Embedder:
    if kind == "fastembed":
        return FastEmbedEmbedder(model, cache_dir)
    return HashingEmbedder()


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))  # inputs are L2-normalized
