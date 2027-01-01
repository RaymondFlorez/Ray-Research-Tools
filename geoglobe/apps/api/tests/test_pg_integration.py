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


API_USER, API_PASSWORD = "geoglobe_api_test", "api-test-password"


@pytest.fixture(scope="module")
def api_engine(engine):
    """The API's own login, created the way `migrate` does it with an admin URL."""
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url

    from geoglobe_api.db_roles import provision_runtime_role

    assert provision_runtime_role(engine, API_USER, API_PASSWORD, 5000) in ("created", "updated")
    assert provision_runtime_role(engine, API_USER, API_PASSWORD, 5000) == "updated"  # idempotent
    url = make_url(URL).set(username=API_USER, password=API_PASSWORD)  # type: ignore[arg-type]
    eng = create_engine(url)
    yield eng
    eng.dispose()


def test_api_login_can_query_but_not_read_files_or_write(api_engine):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from geoglobe_api.db_roles import sql_role_problem
    from geoglobe_api.postgis import PostgisRepository

    repo = PostgisRepository(engine=api_engine)
    cols, rows = repo.query_sql("SELECT count(*) AS n FROM earthquakes", 1)
    assert cols == ["n"]

    # What the guard would refuse, tried straight against the database as the API login:
    # the role itself stops it.
    attempts = [
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT count(*) FROM pg_authid",
        "SELECT set_config('role', current_setting('is_superuser'), false)",
        "INSERT INTO rag_meta (key, value) VALUES ('x', 'y')",
    ]
    for sql in attempts:
        with api_engine.connect() as conn:
            assert sql_role_problem(conn) is None
            with pytest.raises(DBAPIError):
                conn.execute(text(sql))


def test_raw_sql_is_refused_on_a_superuser_connection(engine):
    from geoglobe_api.postgis import PostgisRepository
    from geoglobe_api.repository import SqlUnavailable

    with pytest.raises(SqlUnavailable, match="superuser"):
        PostgisRepository(engine=engine).query_sql("SELECT 1 AS one", 1)


def test_a_superuser_is_never_turned_into_the_api_login(engine):
    from sqlalchemy.engine import make_url

    from geoglobe_api.db_roles import RoleSetupError, provision_runtime_role

    owner = make_url(URL).username  # type: ignore[arg-type]
    with pytest.raises(RoleSetupError, match="superuser"):
        provision_runtime_role(engine, owner, "whatever", 5000)


def test_rag_startup_on_the_read_only_login_reports_instead_of_crashing(engine, api_engine):
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    from geoglobe_api.config import Settings
    from geoglobe_api.rag.service import build_rag_service

    with engine.begin() as conn:  # an empty corpus recorded for another embedder
        saved = conn.execute(text("SELECT value FROM rag_meta WHERE key = 'embedder'")).scalar()
        conn.execute(text("TRUNCATE rag_chunks"))
        conn.execute(
            text(
                "INSERT INTO rag_meta (key, value) VALUES ('embedder', 'some-other-model') "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
            )
        )
    try:
        api_url = make_url(URL).set(username=API_USER, password=API_PASSWORD)  # type: ignore[arg-type]
        svc = build_rag_service(
            Settings(database_url=api_url.render_as_string(hide_password=False))
        )
        assert svc.unavailable_reason and "rag.ingest" in svc.unavailable_reason
    finally:  # leave the database as other tests (and reruns) expect it
        with engine.begin() as conn:
            if saved is None:
                conn.execute(text("DELETE FROM rag_meta WHERE key = 'embedder'"))
            else:
                conn.execute(
                    text("UPDATE rag_meta SET value = :v WHERE key = 'embedder'"), {"v": saved}
                )


def test_crossing_bbox_and_radius_queries_match_across_the_antimeridian(engine):
    from sqlalchemy import text

    from geoglobe_api.models import GeoQueryRequest
    from geoglobe_api.postgis import PostgisRepository

    pts = {"am-e": (179.0, -18.0), "am-w": (-179.0, -18.0), "am-far": (0.0, -18.0)}
    with engine.begin() as conn:
        for pid, (lng, lat) in pts.items():
            conn.execute(
                text(
                    "INSERT INTO earthquakes (id, geom, mag, depth, place, time) VALUES "
                    "(:id, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326), 9.9, 1, 'test', now())"
                ),
                {"id": pid, "lng": lng, "lat": lat},
            )
    try:
        repo = PostgisRepository(engine=engine)

        def ids(req: GeoQueryRequest) -> list[str]:
            return sorted(f["id"] for f in repo.query_geo(req).features if str(f["id"]).startswith("am-"))

        crossing = GeoQueryRequest(
            dataset="earthquakes", bbox=(170.0, -25.0, -170.0, -10.0), filters={}
        )
        assert ids(crossing) == ["am-e", "am-w"]
        # Great-circle radius on the ellipsoid: each point is ~105.9 km from 180/-18.
        for radius, expected in ((110, ["am-e", "am-w"]), (100, [])):
            req = GeoQueryRequest(dataset="earthquakes", center=(180.0, -18.0), radius_km=radius)
            assert ids(req) == expected
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM earthquakes WHERE id LIKE 'am-%'"))


def test_haversine_agrees_with_postgis_ellipsoidal_distance(engine):
    """Differential check: the in-memory sphere vs PostGIS geography (WGS84 ellipsoid)."""
    import random

    from sqlalchemy import text

    from geoglobe_api.geo import haversine_km

    rng = random.Random(42)
    pairs = [(rng.uniform(-180, 180), rng.uniform(-89, 89), rng.uniform(-180, 180),
              rng.uniform(-89, 89)) for _ in range(200)]
    pairs += [(179.9, 0, -179.9, 0), (0, 89.9, 180, 89.9), (0, 0, 0.0001, 0)]
    with engine.connect() as conn:
        for lng1, lat1, lng2, lat2 in pairs:
            ref_km = conn.execute(
                text(
                    "SELECT ST_Distance(ST_SetSRID(ST_MakePoint(:a, :b), 4326)::geography, "
                    "ST_SetSRID(ST_MakePoint(:c, :d), 4326)::geography) / 1000"
                ),
                {"a": lng1, "b": lat1, "c": lng2, "d": lat2},
            ).scalar()
            assert haversine_km(lng1, lat1, lng2, lat2) == pytest.approx(ref_km, rel=6e-3, abs=1e-6)
