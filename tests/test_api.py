from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app


def test_sante(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        res = TestClient(app).get("/api/sante")
    finally:
        app.dependency_overrides.clear()
    assert res.status_code == 200
    assert res.json()["base"] == "ok"
