"""Create (or promote) an ADMIN user.

Usage:
    python -m scripts.create_admin --email admin@example.com --name "Admin" --password "..."
    docker compose run --rm api python -m scripts.create_admin --email ... --name ... --password ...
"""

import argparse
import sys

from app.db.database import close_pool, get_pool
from app.models.audit import AuditAction
from app.models.user import Role
from app.repositories.audit_repository import AuditRepository
from app.repositories.user_repository import UserRepository
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def main() -> int:
    parser = argparse.ArgumentParser(description="Create or promote an admin user")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--password", required=True)
    args = parser.parse_args()

    try:
        # The pool's connection() block commits on success and rolls back on error.
        with get_pool().connection() as conn:
            users = UserRepository(conn)
            existing = users.get_by_email(args.email)
            if existing:
                if existing.role is not Role.ADMIN:
                    users.update_role(existing.id, Role.ADMIN)
                    AuditRepository(conn).record(
                        None,
                        AuditAction.USER_ROLE_CHANGED,
                        "user",
                        existing.id,
                        {
                            "before": existing.role.value,
                            "after": Role.ADMIN.value,
                            "via": "scripts.create_admin",
                        },
                    )
                print(f"Promoted existing user {existing.email} to ADMIN")
                return 0

            data = RegisterRequest(email=args.email, full_name=args.name, password=args.password)
            user = AuthService(conn).register(data, role=Role.ADMIN)
            print(f"Created ADMIN user {user.email} (id={user.id})")
            return 0
    finally:
        close_pool()


if __name__ == "__main__":
    sys.exit(main())
