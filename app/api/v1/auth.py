from fastapi import APIRouter, status

from app.api.dependencies import CurrentUser, DbConn
from app.core.config import get_settings
from app.core.exceptions import PermissionDeniedError
from app.schemas.auth import (
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, db: DbConn) -> UserResponse:
    """Create an analyst account. Admins are created with `scripts/create_admin.py`."""
    if not get_settings().allow_registration:
        raise PermissionDeniedError("Registration is disabled", code="REGISTRATION_DISABLED")
    user = AuthService(db).register(body)
    return UserResponse.model_validate(user)


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: DbConn) -> TokenResponse:
    return AuthService(db).login(body.email, body.password)


@router.post("/refresh", response_model=TokenResponse)
def refresh(body: RefreshRequest, db: DbConn) -> TokenResponse:
    return AuthService(db).refresh(body.refresh_token)


@router.get("/me", response_model=UserResponse)
def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
