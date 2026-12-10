# Import every model here so Alembic autogenerate can see them.
from app.models.user import Role, User

__all__ = ["Role", "User"]
