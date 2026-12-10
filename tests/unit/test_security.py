from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import get_settings
from app.core.security import create_token, decode_token, hash_password, verify_password


def test_password_hash_roundtrip() -> None:
    hashed = hash_password("my-password")
    assert hashed != "my-password"
    assert verify_password("my-password", hashed)
    assert not verify_password("other-password", hashed)


def test_verify_password_handles_garbage_hash() -> None:
    assert not verify_password("x", "not-a-bcrypt-hash")


def test_token_roundtrip() -> None:
    token = create_token(42, "access", "ANALYST")
    payload = decode_token(token, expected_type="access")
    assert payload["sub"] == "42"
    assert payload["role"] == "ANALYST"


def test_wrong_token_type_rejected() -> None:
    token = create_token(1, "refresh", "ANALYST")
    with pytest.raises(jwt.InvalidTokenError):
        decode_token(token, expected_type="access")


def test_expired_token_rejected() -> None:
    settings = get_settings()
    past = datetime.now(UTC) - timedelta(minutes=5)
    token = jwt.encode(
        {"sub": "1", "type": "access", "role": "ANALYST", "exp": past},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_token(token, expected_type="access")


def test_tampered_token_rejected() -> None:
    token = create_token(1, "access", "ANALYST")
    forged = jwt.encode(
        jwt.decode(token, options={"verify_signature": False}) | {"role": "ADMIN"},
        "a-different-secret-key-123",
        algorithm="HS256",
    )
    with pytest.raises(jwt.InvalidSignatureError):
        decode_token(forged, expected_type="access")
