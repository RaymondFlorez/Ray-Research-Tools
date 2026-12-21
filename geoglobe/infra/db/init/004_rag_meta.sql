-- Record which embedder built the RAG corpus, so the API can refuse to search vectors
-- made by a different model (same-dimension models would otherwise mix silently).
-- Until now only the 256-d hashing embedder existed, which matches 002's column.

CREATE TABLE IF NOT EXISTS rag_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

INSERT INTO rag_meta (key, value) VALUES ('embedder', 'hashing-256')
  ON CONFLICT (key) DO NOTHING;

GRANT SELECT ON rag_meta TO geoglobe_ro;
