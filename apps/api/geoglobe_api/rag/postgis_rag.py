"""pgvector-backed VectorStore (production path for RAG).

Used whenever GEOGLOBE_DATABASE_URL is set. The offline suite covers the shared
contract through InMemoryVectorStore; tests/test_pg_integration.py exercises this class
against a real pgvector database when GEOGLOBE_TEST_DATABASE_URL is set, and the
deploy smoke test hits it end to end. Embeddings are
L2-normalized, so cosine distance ranks the same as inner product.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from sqlalchemy import Engine, text

from .store import BBox, Chunk, RagHit

if TYPE_CHECKING:
    from .embed import Embedder

_LOCK_KEY = 0x6E06_10BF  # advisory lock serializing embedder changes across replicas


class EmbedderMismatch(RuntimeError):
    """The stored corpus was embedded by a different model than the configured one."""


def _vec_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


class PgVectorStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # ---- embedder bookkeeping ------------------------------------------------------

    def embedder_state(self) -> tuple[str | None, int | None, int]:
        """(embedder that built the corpus, embedding column dimension, chunk count)."""
        with self._engine.connect() as conn:
            return self._state(conn)

    @staticmethod
    def _state(conn) -> tuple[str | None, int | None, int]:
        name = conn.execute(text("SELECT value FROM rag_meta WHERE key = 'embedder'")).scalar()
        col = conn.execute(
            text(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = 'rag_chunks'::regclass AND attname = 'embedding'"
            )
        ).scalar()
        m = re.fullmatch(r"vector\((\d+)\)", col or "")
        rows = int(conn.execute(text("SELECT count(*) FROM rag_chunks")).scalar() or 0)
        return name, int(m.group(1)) if m else None, rows

    def ensure_embedder(self, embedder: "Embedder", reindex: bool = False) -> str:
        """Make the store match `embedder`. Returns what happened:

        - "ok": it already matches.
        - "adapted": the corpus was empty, so the column was resized for the new model.
        - "reindexed": `reindex=True` re-embedded every stored chunk with the new model.

        Raises EmbedderMismatch when the corpus is non-empty, built by another model,
        and `reindex` is False, rather than letting searches compare vectors from two
        different models (or fail on a dimension mismatch).
        """
        name, dim, rows = self.embedder_state()
        if name == embedder.name and dim == embedder.dim:
            return "ok"
        if rows and not reindex:
            raise EmbedderMismatch(
                f"RAG corpus was embedded with {name} ({dim}-d) but the configured embedder "
                f"is {embedder.name} ({embedder.dim}-d). Run "
                "`python -m geoglobe_api.rag.ingest --reindex` to re-embed it."
            )

        saved: list[dict] = []
        vectors: list[list[float]] = []
        if rows:
            with self._engine.connect() as conn:
                saved = [
                    dict(r._mapping)
                    for r in conn.execute(
                        text(
                            "SELECT id, doc_id, title, content, ST_X(geom) AS lng, "
                            "ST_Y(geom) AS lat FROM rag_chunks ORDER BY id"
                        )
                    )
                ]
            vectors = embedder.embed_documents([r["content"] for r in saved])

        with self._engine.begin() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
            # Another replica may have switched it while we waited.
            name_now, dim_now, rows_now = self._state(conn)
            if name_now == embedder.name and dim_now == embedder.dim:
                return "ok"
            if rows_now != len(saved):
                raise EmbedderMismatch("RAG corpus changed during the switch; run it again")
            conn.execute(text("TRUNCATE rag_chunks"))
            conn.execute(text("DROP INDEX IF EXISTS rag_chunks_embedding_hnsw"))
            conn.execute(
                text(f"ALTER TABLE rag_chunks ALTER COLUMN embedding TYPE vector({int(embedder.dim)})")
            )
            for r, vec in zip(saved, vectors):
                conn.execute(
                    text(
                        "INSERT INTO rag_chunks (id, doc_id, title, content, geom, embedding) "
                        "VALUES (:id, :doc_id, :title, :content, "
                        "ST_SetSRID(ST_MakePoint(:lng, :lat), 4326), CAST(:emb AS vector))"
                    ),
                    {**r, "emb": _vec_literal(vec)},
                )
            conn.execute(
                text(
                    "CREATE INDEX rag_chunks_embedding_hnsw "
                    "ON rag_chunks USING hnsw (embedding vector_cosine_ops)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO rag_meta (key, value) VALUES ('embedder', :n) "
                    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
                ),
                {"n": embedder.name},
            )
        return "reindexed" if saved else "adapted"

    # ---- chunks --------------------------------------------------------------------

    def count(self) -> int:
        with self._engine.connect() as conn:
            return int(conn.execute(text("SELECT count(*) FROM rag_chunks")).scalar() or 0)

    def add(self, chunks: list[Chunk]) -> None:
        # Document-level replace in one transaction: readers never see a half-updated doc.
        doc_ids = sorted({c.doc_id for c in chunks})
        with self._engine.begin() as conn:
            if doc_ids:
                conn.execute(
                    text("DELETE FROM rag_chunks WHERE doc_id = ANY(:ids)"), {"ids": doc_ids}
                )
            for c in chunks:
                conn.execute(
                    text(
                        "INSERT INTO rag_chunks (id, doc_id, title, content, geom, embedding) "
                        "VALUES (:id, :doc, :title, :content, "
                        "ST_SetSRID(ST_MakePoint(:lng, :lat), 4326), CAST(:emb AS vector))"
                    ),
                    {
                        "id": c.id,
                        "doc": c.doc_id,
                        "title": c.title,
                        "content": c.text,
                        "lng": c.longitude,
                        "lat": c.latitude,
                        "emb": _vec_literal(c.vector),
                    },
                )

    def search(self, query_vec: list[float], k: int, bbox: BBox | None) -> list[RagHit]:
        params: dict[str, object] = {"q": _vec_literal(query_vec), "k": k}
        where = ""
        if bbox:
            params.update(w=bbox[0], s=bbox[1], e=bbox[2], n=bbox[3])
            where = "WHERE ST_Intersects(geom, ST_MakeEnvelope(:w, :s, :e, :n, 4326))"
        sql = f"""
        SELECT id, doc_id, title, content, ST_X(geom) AS lng, ST_Y(geom) AS lat,
               1 - (embedding <=> CAST(:q AS vector)) AS score
        FROM rag_chunks
        {where}
        ORDER BY embedding <=> CAST(:q AS vector)
        LIMIT :k
        """
        with self._engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(text(sql), params)]
        return [
            RagHit(
                chunk_id=r["id"],
                doc_id=r["doc_id"],
                title=r["title"],
                text=r["content"],
                longitude=r["lng"],
                latitude=r["lat"],
                score=float(r["score"]),
            )
            for r in rows
        ]
