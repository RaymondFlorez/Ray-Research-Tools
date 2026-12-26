import pytest
from fastapi.testclient import TestClient

from geoglobe_api.main import create_app
from geoglobe_api.repository import InMemoryRepository


@pytest.fixture
def client() -> TestClient:
    app = create_app(repository=InMemoryRepository())
    return TestClient(app)


@pytest.fixture(autouse=True)
def _fresh_question_quota():
    """Each test starts with unused question quotas (with auth off, every test asks as
    the same anonymous user)."""
    from geoglobe_api import main

    main._quota = None
    yield
    main._quota = None
