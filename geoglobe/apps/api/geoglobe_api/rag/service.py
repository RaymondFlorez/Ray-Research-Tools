"""RAG service: chunk → embed → store on ingest; embed → retrieve on search.

Retrieved chunks carry coordinates so results can be pinned to the globe (§6.2).
"""

from __future__ import annotations

import json
from pathlib import Path

from typing import TYPE_CHECKING

from .embed import Embedder, HashingEmbedder, build_embedder
from .store import BBox, Chunk, InMemoryVectorStore, RagHit, VectorStore

if TYPE_CHECKING:
    from ..config import Settings


class RagUnavailable(RuntimeError):
    """RAG can't serve searches (e.g. the corpus was built by a different embedder)."""

DATA = Path(__file__).parent / "data" / "documents.json"

# Chunk size in characters. The seed docs are short, so one chunk each; the splitter
# still handles longer documents by paragraph then length.
_CHUNK_CHARS = 600


def chunk_text(text: str, size: int = _CHUNK_CHARS) -> list[str]:
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    for para in paras or [text]:
        if len(para) <= size:
            chunks.append(para)
            continue
        for i in range(0, len(para), size):
            chunks.append(para[i : i + size])
    return chunks


class RagService:
    def __init__(
        self,
        embedder: Embedder | None = None,
        store: VectorStore | None = None,
        unavailable_reason: str | None = None,
    ) -> None:
        self._embedder = embedder or HashingEmbedder()
        self._store = store or InMemoryVectorStore()
        self.unavailable_reason = unavailable_reason

    @property
    def embedder(self) -> Embedder:
        return self._embedder

    def ingest(self, documents: list[dict]) -> int:
        if self.unavailable_reason:
            raise RagUnavailable(self.unavailable_reason)
        parts = [
            (doc, i, part)
            for doc in documents
            for i, part in enumerate(chunk_text(doc["text"]))
        ]
        vectors = self._embedder.embed_documents([part for _, _, part in parts])
        chunks = [
            Chunk(
                id=f"{doc['id']}#{i}",
                doc_id=doc["id"],
                title=doc["title"],
                text=part,
                longitude=doc["longitude"],
                latitude=doc["latitude"],
                vector=vec,
            )
            for (doc, i, part), vec in zip(parts, vectors)
        ]
        self._store.add(chunks)
        return len(chunks)

    def ingest_seed(self) -> int:
        return self.ingest(json.loads(DATA.read_text()))

    def search(self, query: str, bbox: BBox | None = None, k: int = 4) -> list[RagHit]:
        if self.unavailable_reason:
            raise RagUnavailable(self.unavailable_reason)
        return self._store.search(self._embedder.embed_query(query), k, bbox)

    def count(self) -> int:
        return self._store.count()


def build_seeded_service(embedder: Embedder | None = None) -> RagService:
    """In-memory service preloaded with the bundled documents (dev, tests)."""
    svc = RagService(embedder=embedder)
    svc.ingest_seed()
    return svc


def build_rag_service(settings: "Settings", reindex: bool = False) -> RagService:
    """pgvector-backed when a database is configured (the corpus lives in `rag_chunks`,
    loaded by `python -m geoglobe_api.seed` or `python -m geoglobe_api.rag.ingest`);
    otherwise an in-memory service seeded with the bundled documents.

    With pgvector, the store is checked against the configured embedder. An empty corpus
    adapts automatically; a corpus built by another model makes the service report
    itself unavailable (with the fix in the message) unless `reindex` is set."""
    embedder = build_embedder(
        settings.rag_embedder, settings.rag_embedding_model, settings.rag_model_cache_dir
    )
    if not settings.database_url:
        return build_seeded_service(embedder)
    from sqlalchemy import create_engine  # lazy: the offline suite needs no DB driver

    from sqlalchemy.exc import DBAPIError

    from .postgis_rag import EmbedderMismatch, PgVectorStore

    store = PgVectorStore(create_engine(settings.database_url, pool_pre_ping=True))
    try:
        store.ensure_embedder(embedder, reindex=reindex)
    except EmbedderMismatch as exc:
        return RagService(embedder=embedder, store=store, unavailable_reason=str(exc))
    except DBAPIError as exc:
        # The API's read-only login can't adapt the store itself (an empty corpus set up
        # for another embedder): the owner-level ingest does that.
        return RagService(
            embedder=embedder,
            store=store,
            unavailable_reason=(
                "RAG store needs setting up for the configured embedder: run "
                f"`python -m geoglobe_api.rag.ingest` ({type(exc.orig).__name__})"
            ),
        )
    return RagService(embedder=embedder, store=store)
