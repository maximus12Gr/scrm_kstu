import os

# Тесты работают с отдельной базой, чтобы не трогать рабочие данные
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://stc:stc@localhost:5432/stc_test"
)
os.environ.setdefault("SNAPSHOT_INTERVAL", "5")
os.environ.setdefault("BROADCAST_INTERVAL", "0.2")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from app import models  # noqa: F401
    from app.main import app

    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)
