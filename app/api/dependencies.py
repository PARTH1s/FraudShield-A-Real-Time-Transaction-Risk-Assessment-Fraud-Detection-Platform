from collections.abc import Callable
from typing import Annotated, Any

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg import Connection

from app.core.exceptions import AuthenticationError, PermissionDeniedError
from app.core.security import decode_token
from app.db.database import get_db
from app.models.user import Role, User
from app.repositories.user_repository import UserRepository

DbConn = Annotated[Connection[dict[str, Any]], Depends(get_db)]

_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    db: DbConn,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None:
        raise AuthenticationError("Not authenticated")
    try:
        payload = decode_token(credentials.credentials, expected_type="access")
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid or expired token") from exc

    user = UserRepository(db).get_by_id(int(payload["sub"]))
    if not user or not user.is_active:
        raise AuthenticationError("Invalid or expired token")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: Role) -> Callable[[User], User]:
    """Dependency factory: allow the request only if the user has one of `roles`."""

    def _check(user: CurrentUser) -> User:
        if user.role not in roles:
            raise PermissionDeniedError("You do not have permission to perform this action")
        return user

    return _check
