import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.models.user import Role

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"
ME = "/api/v1/auth/me"
USERS = "/api/v1/users"


def _register(client: TestClient, email: str = "new@example.com", password: str = "s3cure-pass"):
    return client.post(REGISTER, json={"email": email, "full_name": "New", "password": password})


# --- register -----------------------------------------------------------------------------


def test_register_creates_analyst(client: TestClient) -> None:
    resp = _register(client)
    assert resp.status_code == 201
    body = resp.json()
    assert body["email"] == "new@example.com"
    assert body["role"] == "ANALYST"
    assert "password" not in body and "hashed_password" not in body


def test_register_ignores_role_in_payload(client: TestClient) -> None:
    payload = {"email": "x@example.com", "full_name": "X", "password": "s3cure-pass"}
    resp = client.post(REGISTER, json={**payload, "role": "ADMIN"})
    assert resp.status_code == 201
    assert resp.json()["role"] == "ANALYST"


def test_register_duplicate_email_is_conflict(client: TestClient) -> None:
    assert _register(client).status_code == 201
    resp = _register(client, email="NEW@example.com")  # emails are case-insensitive
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "CONFLICT"


def test_register_validates_input(client: TestClient) -> None:
    assert _register(client, email="not-an-email").status_code == 422
    assert _register(client, password="short").status_code == 422


# --- login / me ---------------------------------------------------------------------------


def test_login_and_me(client: TestClient, make_user) -> None:
    creds = make_user()
    resp = client.post(LOGIN, json=creds)
    assert resp.status_code == 200
    tokens = resp.json()
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] > 0

    me = client.get(ME, headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert me.status_code == 200
    assert me.json()["email"] == creds["email"]


def test_login_wrong_password(client: TestClient, make_user) -> None:
    creds = make_user()
    resp = client.post(LOGIN, json={**creds, "password": "wrong-password"})
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"


def test_login_unknown_email_same_error_as_wrong_password(client: TestClient) -> None:
    resp = client.post(LOGIN, json={"email": "ghost@example.com", "password": "whatever-1"})
    assert resp.status_code == 401
    assert resp.json()["error"]["message"] == "Incorrect email or password"


def test_me_requires_token(client: TestClient) -> None:
    assert client.get(ME).status_code == 401
    assert client.get(ME, headers={"Authorization": "Bearer garbage"}).status_code == 401


# --- refresh ------------------------------------------------------------------------------


def test_refresh_returns_new_tokens(client: TestClient, make_user) -> None:
    tokens = client.post(LOGIN, json=make_user()).json()
    resp = client.post(REFRESH, json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 200
    new_access = resp.json()["access_token"]
    assert client.get(ME, headers={"Authorization": f"Bearer {new_access}"}).status_code == 200


def test_tokens_cannot_be_swapped(client: TestClient, make_user) -> None:
    tokens = client.post(LOGIN, json=make_user()).json()
    # refresh token must not work as an access token...
    resp = client.get(ME, headers={"Authorization": f"Bearer {tokens['refresh_token']}"})
    assert resp.status_code == 401
    # ...and an access token must not work as a refresh token
    assert client.post(REFRESH, json={"refresh_token": tokens["access_token"]}).status_code == 401


# --- role-based access --------------------------------------------------------------------


def test_analyst_cannot_list_users(client: TestClient, auth_header) -> None:
    resp = client.get(USERS, headers=auth_header(Role.ANALYST))
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"


def test_admin_can_list_users(client: TestClient, auth_header) -> None:
    resp = client.get(USERS, headers=auth_header(Role.ADMIN))
    assert resp.status_code == 200
    assert [u["role"] for u in resp.json()] == ["ADMIN"]


def test_list_users_requires_auth(client: TestClient) -> None:
    assert client.get(USERS).status_code == 401


def test_registration_can_be_turned_off(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "allow_registration", False)
    resp = _register(client)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "REGISTRATION_DISABLED"
