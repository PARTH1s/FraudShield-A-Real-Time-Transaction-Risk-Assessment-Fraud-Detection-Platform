from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.user import Role, User


class UserRepository:
    """All database access for users lives here. No business rules."""

    def __init__(self, db: Session):
        self.db = db

    def get_by_id(self, user_id: int) -> User | None:
        return self.db.get(User, user_id)

    def get_by_email(self, email: str) -> User | None:
        return self.db.scalar(select(User).where(func.lower(User.email) == email.lower()))

    def create(self, *, email: str, full_name: str, hashed_password: str, role: Role) -> User:
        user = User(
            email=email.lower(),
            full_name=full_name,
            hashed_password=hashed_password,
            role=role,
        )
        self.db.add(user)
        self.db.flush()
        return user

    def list(self, *, offset: int, limit: int) -> list[User]:
        stmt = select(User).order_by(User.id).offset(offset).limit(limit)
        return list(self.db.scalars(stmt))
