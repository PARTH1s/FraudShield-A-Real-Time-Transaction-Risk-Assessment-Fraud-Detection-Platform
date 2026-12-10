from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import DbSession, require_roles
from app.models.user import Role, User
from app.repositories.user_repository import UserRepository
from app.schemas.auth import UserResponse

router = APIRouter(prefix="/users", tags=["users"])

AdminUser = Annotated[User, Depends(require_roles(Role.ADMIN))]


@router.get("", response_model=list[UserResponse])
def list_users(
    _: AdminUser,
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[UserResponse]:
    """Admin only: list platform users."""
    users = UserRepository(db).list(offset=(page - 1) * size, limit=size)
    return [UserResponse.model_validate(u) for u in users]
