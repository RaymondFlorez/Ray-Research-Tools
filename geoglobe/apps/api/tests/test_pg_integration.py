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
    assert "rag_chunks_embedding_hnsw" in names  # recreated by embedder switches too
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


def test_switching_embedders_is_explicit(engine):
    from geoglobe_api.rag import RagService
    from geoglobe_api.rag.embed import HashingEmbedder
    from geoglobe_api.rag.ingest import load_documents
    from geoglobe_api.rag.postgis_rag import EmbedderMismatch, PgVectorStore
    from geoglobe_api.rag.service import DATA

    store = PgVectorStore(engine)
    old, new = HashingEmbedder(256), HashingEmbedder(64)  # different name and dimension
    assert store.ensure_embedder(old) == "ok"
    svc = RagService(embedder=old, store=store)
    svc.ingest(load_documents(DATA))
    count = svc.count()

    # A different model against a non-empty corpus is refused, not silently mixed.
    with pytest.raises(EmbedderMismatch, match="--reindex"):
        store.ensure_embedder(new)

    # Reindex re-embeds the stored chunks in place: same corpus, new vectors and column.
    assert store.ensure_embedder(new, reindex=True) == "reindexed"
    assert store.embedder_state() == ("hashing-64", 64, count)
    hits = RagService(embedder=new, store=store).search("Himalayan Collision Zone", k=1)
    assert hits[0].doc_id == "himalaya-collision"

    # An empty corpus adapts automatically (nothing to lose).
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text("TRUNCATE rag_chunks"))
    assert store.ensure_embedder(old) == "adapted"
    assert store.embedder_state() == ("hashing-256", 256, 0)


def test_rag_reports_unavailable_on_mismatch(engine, monkeypatch):
    from geoglobe_api.config import Settings
    from geoglobe_api.rag import RagUnavailable, build_rag_service
    from geoglobe_api.rag.embed import HashingEmbedder
    from geoglobe_api.rag.ingest import load_documents
    from geoglobe_api.rag.postgis_rag import PgVectorStore
    from geoglobe_api.rag.service import DATA, RagService

    store = PgVectorStore(engine)
    store.ensure_embedder(HashingEmbedder(64), reindex=True)
    RagService(embedder=HashingEmbedder(64), store=store).ingest(load_documents(DATA))

    # Configured for the default 256-d hashing embedder, but the corpus is 64-d.
    svc = build_rag_service(Settings(database_url=URL))
    assert svc.unavailable_reason and "--reindex" in svc.unavailable_reason
    with pytest.raises(RagUnavailable):
        svc.search("anything")

    # Clean up for other tests: back to the default embedder.
    store.ensure_embedder(HashingEmbedder(256), reindex=True)


def test_seed_survives_an_embedder_mismatch(engine, capsys):
    """Upgrading v0.1.0 → v0.2.0 under Compose: the corpus was built by another embedder.
    The migrate container's seed step must not fail (that would keep the API down); it
    skips RAG seeding and says how to re-embed."""
    from geoglobe_api.config import get_settings
    from geoglobe_api.rag.embed import HashingEmbedder
    from geoglobe_api.rag.ingest import load_documents
    from geoglobe_api.rag.postgis_rag import PgVectorStore
    from geoglobe_api.rag.service import DATA, RagService
    from geoglobe_api.seed import seed

    store = PgVectorStore(engine)
    store.ensure_embedder(HashingEmbedder(64), reindex=True)
    RagService(embedder=HashingEmbedder(64), store=store).ingest(load_documents(DATA))
    get_settings.cache_clear()
    try:
        assert seed() > 0  # earthquakes still seeded
        err = capsys.readouterr().err
        assert "--reindex" in err
        assert store.count() > 0  # the existing corpus is left alone
    finally:
        store.ensure_embedder(HashingEmbedder(256), reindex=True)
