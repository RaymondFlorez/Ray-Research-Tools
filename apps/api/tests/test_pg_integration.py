"""Integration tests against a real PostGIS + pgvector database.

Skipped unless GEOGLOBE_TEST_DATABASE_URL points at a disposable database built from
infra/db (CI starts one). The tests run the real migrations, then exercise the
production code paths the offline suite can only cover through in-memory doubles.

    docker build -t geoglobe/db infra/db
    docker run -d --rm -p 55432:5432 -e POSTGRES_PASSWORD=test geoglobe/db
    GEOGLOBE_TEST_DATABASE_URL=postgresql+psycopg://postgres:test@localhost:55432/postgres \\
        pytest tests/test_pg_integration.py
"""

import os

import pytest

URL = os.environ.get("GEOGLOBE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="GEOGLOBE_TEST_DATABASE_URL not set")


@pytest.fixture(scope="module")
def engine():
    from sqlalchemy import create_engine, text

    from geoglobe_api import migrate
    from geoglobe_api.config import get_settings

    os.environ["GEOGLOBE_DATABASE_URL"] = URL  # type: ignore[assignment]
    get_settings.cache_clear()
    try:
        migrate.run()
        assert migrate.run() == []  # idempotent
        eng = create_engine(URL)  # type: ignore[arg-type]
        with eng.begin() as conn:
            conn.execute(text("TRUNCATE rag_chunks"))
        yield eng
    finally:
        os.environ.pop("GEOGLOBE_DATABASE_URL", None)
        get_settings.cache_clear()


def test_hnsw_index_replaced_ivfflat(engine):
    from sqlalchemy import text

    with engine.connect() as conn:
        names = set(
            conn.execute(
                text("SELECT indexname FROM pg_indexes WHERE tablename = 'rag_chunks'")
            ).scalars()
        )
    assert "rag_chunks_embedding_hnsw" in names
    assert "rag_chunks_embedding_ivf" not in names


def test_pgvector_store_ingest_search_replace_and_bbox(engine):
    from geoglobe_api.rag import RagService
    from geoglobe_api.rag.ingest import load_documents
    from geoglobe_api.rag.postgis_rag import PgVectorStore
    from geoglobe_api.rag.service import DATA

    svc = RagService(store=PgVectorStore(engine))
    docs = load_documents(DATA)
    svc.ingest(docs)
    assert svc.count() == len(docs)
    svc.ingest(docs)  # re-ingest is a replace, not a duplicate
    assert svc.count() == len(docs)

    # Every document is findable by its own title (recall check for the ANN index).
    for doc in docs:
        hits = svc.search(doc["title"], k=3)
        assert doc["id"] in {h.doc_id for h in hits}, doc["title"]

    # A bbox restricts results to documents inside it.
    japan = (128.0, 30.0, 146.0, 46.0)
    for hit in svc.search("earthquake", bbox=japan, k=10):
        assert 128 <= hit.longitude <= 146 and 30 <= hit.latitude <= 46

    # Shrinking a document removes its stale chunks.
    first = docs[0]
    svc.ingest([{**first, "text": "short"}])
    assert svc.count() == len(docs)
    assert svc.search("short", k=1)[0].doc_id == first["id"]
