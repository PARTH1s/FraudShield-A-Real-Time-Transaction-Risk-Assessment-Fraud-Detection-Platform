import jwt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import create_token, decode_token, hash_password, verify_password
from app.models.user import Role, User
from app.repositories.user_repository import UserRepository
from app.schemas.auth import RegisterRequest, TokenResponse


class AuthService:
    def __init__(self, db: Session):
        self.db = db
        self.users = UserRepository(db)

    def register(self, data: RegisterRequest, role: Role = Role.ANALYST) -> User:
        if self.users.get_by_email(data.email):
            raise ConflictError("A user with this email already exists")
        try:
            user = self.users.create(
                email=data.email,
                full_name=data.full_name,
                hashed_password=hash_password(data.password),
                role=role,
            )
            self.db.commit()
        except IntegrityError as exc:  # two registrations racing for the same email
            self.db.rollback()
            raise ConflictError("A user with this email already exists") from exc
        return user

    def login(self, email: str, password: str) -> TokenResponse:
        user = self.users.get_by_email(email)
        # Same error for "no such user" and "wrong password" so emails can't be probed.
        if not user or not verify_password(password, user.hashed_password):
            raise AuthenticationError("Incorrect email or password")
        if not user.is_active:
            raise AuthenticationError("This account is disabled")
        return self._issue_tokens(user)

    def refresh(self, refresh_token: str) -> TokenResponse:
        try:
            payload = decode_token(refresh_token, expected_type="refresh")
        except jwt.PyJWTError as exc:
            raise AuthenticationError("Invalid or expired refresh token") from exc

        user = self.users.get_by_id(int(payload["sub"]))
        if not user or not user.is_active:
            raise AuthenticationError("Invalid or expired refresh token")
        return self._issue_tokens(user)

    @staticmethod
    def _issue_tokens(user: User) -> TokenResponse:
        settings = get_settings()
        return TokenResponse(
            access_token=create_token(user.id, "access", user.role.value),
            refresh_token=create_token(user.id, "refresh", user.role.value),
            expires_in=settings.access_token_expire_minutes * 60,
        )
