import pytest
from fastapi.testclient import TestClient

from geoglobe_api.main import create_app
from geoglobe_api.repository import InMemoryRepository


@pytest.fixture
def client() -> TestClient:
    app = create_app(repository=InMemoryRepository())
    return TestClient(app)


@pytest.fixture(autouse=True)
def _fresh_per_process_state():
    """Each test starts with unused question quotas and an empty trace store (with auth
    off, every test asks as the same anonymous user)."""
    from geoglobe_api import main

    main._quota = main._trace_store = None
    yield
    main._quota = main._trace_store = None
