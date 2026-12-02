from fastapi.testclient import TestClient

from alphalytica.api.app import app


def test_health_and_evidence():
    c = TestClient(app)
    h = c.get("/health").json()
    assert h["raw_store_problems"] == [] and h["ledger_problems"] == []
    ev = c.get("/evidence", params={"variable": "idps"}).json()
    assert len(ev) >= 2 and all("url" in e and "root_source" in e for e in ev)
    assert c.get("/history/nope").status_code == 404
