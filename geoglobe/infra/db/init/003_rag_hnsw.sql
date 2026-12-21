-- Replace the RAG ivfflat index with HNSW.
--
-- ivfflat picks its cluster centroids from the rows present when the index is built.
-- 002 builds it on an empty table, so every vector lands in poorly placed lists and a
-- search (which probes 1 list by default) can miss most documents. HNSW has no training
-- step, works from an empty table, and gives better recall at this corpus size.

DROP INDEX IF EXISTS rag_chunks_embedding_ivf;

CREATE INDEX IF NOT EXISTS rag_chunks_embedding_hnsw
  ON rag_chunks USING hnsw (embedding vector_cosine_ops);
