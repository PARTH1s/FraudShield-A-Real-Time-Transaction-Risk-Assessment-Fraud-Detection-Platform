import enum
from dataclasses import dataclass
from datetime import datetime
from typing import Any


class Role(enum.StrEnum):
    ADMIN = "ADMIN"
    ANALYST = "ANALYST"


@dataclass(slots=True)
class User:
    """A platform operator (admin or fraud analyst), as stored in the `users` table.

    Plain dataclass, not an ORM model: repositories build it from a database row.
    """

    id: int
    email: str
    full_name: str
    hashed_password: str
    role: Role
    is_active: bool
    created_at: datetime

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "User":
        return cls(**{**row, "role": Role(row["role"])})
