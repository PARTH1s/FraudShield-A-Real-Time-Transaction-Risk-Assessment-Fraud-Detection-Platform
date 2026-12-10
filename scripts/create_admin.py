"""Create (or promote) an ADMIN user.

Usage:
    python -m scripts.create_admin --email admin@example.com --name "Admin" --password "..."
    docker compose run --rm api python -m scripts.create_admin --email ... --name ... --password ...
"""

import argparse
import sys

from app.db.database import SessionLocal
from app.models.user import Role
from app.repositories.user_repository import UserRepository
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def main() -> int:
    parser = argparse.ArgumentParser(description="Create or promote an admin user")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--password", required=True)
    args = parser.parse_args()

    with SessionLocal() as db:
        existing = UserRepository(db).get_by_email(args.email)
        if existing:
            existing.role = Role.ADMIN
            db.commit()
            print(f"Promoted existing user {existing.email} to ADMIN")
            return 0

        data = RegisterRequest(email=args.email, full_name=args.name, password=args.password)
        user = AuthService(db).register(data, role=Role.ADMIN)
        print(f"Created ADMIN user {user.email} (id={user.id})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
