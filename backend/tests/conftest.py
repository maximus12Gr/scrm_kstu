import os
import tempfile
from pathlib import Path

# Тесты работают с отдельной базой, чтобы не трогать рабочие данные
_test_directory = tempfile.TemporaryDirectory(prefix="traffic-tests-")
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or (
    "sqlite:///" + (Path(_test_directory.name) / "test.db").as_posix()
)
os.environ.setdefault("SNAPSHOT_INTERVAL", "5")
os.environ.setdefault("BROADCAST_INTERVAL", "0.1")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from app import models  # noqa: F401
    from app.main import app

    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        response = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert response.status_code == 200, response.text
        yield c
    Base.metadata.drop_all(bind=engine)


def pytest_sessionfinish(session, exitstatus):
    engine.dispose()
    _test_directory.cleanup()
