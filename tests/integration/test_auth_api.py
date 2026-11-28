"""End-to-end auth API tests against a disposable MongoDB database."""

from collections.abc import Iterator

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

TEST_DB = "care_ai_test_auth"
PASSWORD = "Passw0rdTest"


@pytest.fixture(scope="module")
def db() -> Iterator[Database]:
    client = MongoClient(
        get_settings().mongodb_uri.get_secret_value(),
        serverSelectionTimeoutMS=2000,
        tz_aware=True,
    )
    try:
        client.admin.command("ping")
    except PyMongoError:
        pytest.skip("MongoDB not reachable")
    client.drop_database(TEST_DB)
    database = client[TEST_DB]
    initialise_database(database)
    yield database
    client.drop_database(TEST_DB)
    client.close()


@pytest.fixture(scope="module")
def client(db: Database) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _register(client: TestClient, email: str) -> dict:
    r = client.post(
        "/auth/register", json={"email": email, "password": PASSWORD, "full_name": "Test User"}
    )
    assert r.status_code == 201, r.text
    return r.json()


def _login(client: TestClient, email: str, password: str = PASSWORD) -> dict:
    r = client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _auth(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


@pytest.fixture(scope="module")
def admin_tokens(client: TestClient, db: Database) -> dict:
    auth_service.create_user_as_admin(
        db,
        {"_id": None, "role": "system"},
        CreateStaffRequest(
            email="admin@example.com", password=PASSWORD, full_name="Admin", role=Role.ADMIN
        ),
    )
    return _login(client, "admin@example.com")


def test_register_creates_customer_and_hides_hash(client: TestClient, db: Database) -> None:
    body = _register(client, "Alice@Example.com")
    assert body["role"] == "customer" and body["email"] == "alice@example.com"
    assert "password_hash" not in body
    stored = db.users.find_one({"email": "alice@example.com"})
    assert stored["password_hash"].startswith("$argon2")


def test_register_cannot_choose_role(client: TestClient) -> None:
    r = client.post(
        "/auth/register",
        json={"email": "evil@example.com", "password": PASSWORD, "full_name": "E", "role": "admin"},
    )
    assert r.status_code == 201 and r.json()["role"] == "customer"


def test_duplicate_email_conflict(client: TestClient) -> None:
    _register(client, "dup@example.com")
    r = client.post(
        "/auth/register",
        json={"email": "DUP@example.com", "password": PASSWORD, "full_name": "D"},
    )
    assert r.status_code == 409


def test_weak_password_rejected(client: TestClient) -> None:
    r = client.post(
        "/auth/register", json={"email": "w@example.com", "password": "short", "full_name": "W"}
    )
    assert r.status_code == 422


def test_login_failure_is_generic_and_audited(client: TestClient, db: Database) -> None:
    _register(client, "bob@example.com")
    wrong = client.post("/auth/login", json={"email": "bob@example.com", "password": "Nope12345"})
    ghost = client.post("/auth/login", json={"email": "ghost@example.com", "password": "Nope12345"})
    assert wrong.status_code == ghost.status_code == 401
    assert wrong.json() == ghost.json()
    assert db.audit_logs.count_documents({"action": "auth.login", "outcome": "failure"}) >= 2


def test_me_requires_valid_token(client: TestClient) -> None:
    assert client.get("/users/me").status_code == 401
    assert client.get("/users/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
    tokens = _login(client, "alice@example.com")
    r = client.get("/users/me", headers=_auth(tokens))
    assert r.status_code == 200 and r.json()["email"] == "alice@example.com"


def test_profile_update(client: TestClient) -> None:
    tokens = _login(client, "alice@example.com")
    r = client.patch("/users/me", json={"full_name": "Alice B"}, headers=_auth(tokens))
    assert r.status_code == 200 and r.json()["full_name"] == "Alice B"


def test_refresh_rotation_and_reuse_detection(client: TestClient) -> None:
    first = _login(client, "alice@example.com")
    r = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert r.status_code == 200
    second = r.json()
    assert second["refresh_token"] != first["refresh_token"]

    # Replaying the old token is rejected and revokes the new one too.
    replay = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert replay.status_code == 401
    after = client.post("/auth/refresh", json={"refresh_token": second["refresh_token"]})
    assert after.status_code == 401


def test_logout_revokes_refresh_token(client: TestClient) -> None:
    tokens = _login(client, "bob@example.com")
    assert client.post("/auth/logout", json={"refresh_token": tokens["refresh_token"]}).status_code == 204
    r = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.status_code == 401


def test_customer_cannot_access_admin_endpoints(client: TestClient, db: Database) -> None:
    tokens = _login(client, "alice@example.com")
    assert client.get("/users", headers=_auth(tokens)).status_code == 403
    assert db.audit_logs.count_documents({"action": "authz.denied"}) >= 1


def test_admin_can_list_create_and_change_role(client: TestClient, admin_tokens: dict) -> None:
    h = _auth(admin_tokens)
    assert client.get("/users", headers=h).status_code == 200
    created = client.post(
        "/users",
        json={
            "email": "agent@example.com",
            "password": PASSWORD,
            "full_name": "Agent",
            "role": "support_agent",
        },
        headers=h,
    )
    assert created.status_code == 201 and created.json()["role"] == "support_agent"

    target = _register(client, "carol@example.com")
    carol = _login(client, "carol@example.com")
    r = client.patch(f"/users/{target['id']}/role", json={"role": "support_agent"}, headers=h)
    assert r.status_code == 200 and r.json()["role"] == "support_agent"
    # Existing sessions are revoked on role change.
    assert client.post("/auth/refresh", json={"refresh_token": carol["refresh_token"]}).status_code == 401


def test_admin_cannot_change_own_role(client: TestClient, admin_tokens: dict) -> None:
    h = _auth(admin_tokens)
    me = client.get("/users/me", headers=h).json()
    r = client.patch(f"/users/{me['id']}/role", json={"role": "customer"}, headers=h)
    assert r.status_code == 422


def test_deactivated_user_loses_access(client: TestClient, admin_tokens: dict) -> None:
    target = _register(client, "dave@example.com")
    dave = _login(client, "dave@example.com")
    r = client.patch(
        f"/users/{target['id']}/active", json={"is_active": False}, headers=_auth(admin_tokens)
    )
    assert r.status_code == 200
    assert client.get("/users/me", headers=_auth(dave)).status_code == 401
    bad = client.post("/auth/login", json={"email": "dave@example.com", "password": PASSWORD})
    assert bad.status_code == 401


def test_password_change_revokes_sessions(client: TestClient) -> None:
    _register(client, "erin@example.com")
    tokens = _login(client, "erin@example.com")
    wrong = client.post(
        "/users/me/password",
        json={"current_password": "Wrong12345", "new_password": "NewPassw0rd1"},
        headers=_auth(tokens),
    )
    assert wrong.status_code == 401
    ok = client.post(
        "/users/me/password",
        json={"current_password": PASSWORD, "new_password": "NewPassw0rd1"},
        headers=_auth(tokens),
    )
    assert ok.status_code == 204
    assert client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401
    _login(client, "erin@example.com", "NewPassw0rd1")


def test_audit_trail_has_no_secrets(db: Database) -> None:
    dump = str(list(db.audit_logs.find({}, {"_id": 0})))
    assert PASSWORD not in dump and "refresh_token" not in dump
    actions = {d["action"] for d in db.audit_logs.find({}, {"action": 1})}
    assert {"auth.login", "user.register", "auth.refresh", "auth.logout", "user.role_change"} <= actions
