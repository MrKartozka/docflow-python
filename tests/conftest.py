from __future__ import annotations

import os
import tempfile

import pytest
from fastapi.testclient import TestClient

# Изолированная временная БД на сессию тестов
_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db.name}"

from app.db import init_db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client() -> TestClient:
    init_db()
    with TestClient(app) as test_client:
        yield test_client
