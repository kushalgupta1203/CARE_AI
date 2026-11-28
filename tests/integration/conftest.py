"""Shared fixtures for API integration tests (disposable MongoDB database)."""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import PyMongoError

from backend.core.config import get_settings
from backend.core.dependencies import get_db
from backend.database.setup import initialise_database
from backend.main import app
from backend.models.user import CreateStaffRequest, Role
from backend.services import auth_service

PASSWORD = "Passw0rdTest"
_counter = itertools.count()


@pytest.fixture(scope="module")
def api_db(request: pytest.FixtureRequest) -> Iterator[Database]:
    name = f"care_ai_t_{request.module.__name__.split('.')[-1]}"[:60]
    client = MongoClient(
        get_settings().mongodb_uri.get_secret_value(), serverSelectionTimeoutMS=2000, tz_aware=True
    )
    try:
        client.admin.command("ping")
    except PyMongoError:
        pytest.skip("MongoDB not reachable")
    client.drop_database(name)
    database = client[name]
    initialise_database(database)
    yield database
    client.drop_database(name)
    client.close()


@pytest.fixture(scope="module")
def api_client(api_db: Database, tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    settings = get_settings()
    original = (settings.attachments_dir, settings.documents_dir, settings.faiss_dir)
    settings.auto_run_workflow = False  # tests start workflows explicitly with a fake LLM
    base = tmp_path_factory.mktemp("data")
    settings.attachments_dir = Path(base / "attachments")
    settings.documents_dir = Path(base / "documents")
    settings.faiss_dir = Path(base / "faiss")
    app.dependency_overrides[get_db] = lambda: api_db
    yield TestClient(app)
    app.dependency_overrides.clear()
    settings.attachments_dir, settings.documents_dir, settings.faiss_dir = original


@pytest.fixture(scope="module")
def make_user(api_db: Database, api_client: TestClient) -> Callable[[Role], dict]:
    """Create a user with the given role and return ``{user, headers}``."""

    def _make(role: Role) -> dict:
        email = f"{role.value}{next(_counter)}@example.com"
        user = auth_service.create_user_as_admin(
            api_db,
            {"_id": None, "role": "system"},
            CreateStaffRequest(email=email, password=PASSWORD, full_name=role.value, role=role),
        )
        r = api_client.post("/auth/login", json={"email": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return {
            "user": user,
            "headers": {"Authorization": f"Bearer {r.json()['access_token']}"},
            "email": email,
        }

    return _make
