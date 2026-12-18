"""Fill an empty database with demo data: three users, merchants, and customers with history.

    docker compose exec api python -m scripts.seed_database

Safe to run twice: rows that already exist are left alone. The demo logins have a public
password, so this refuses to run with APP_ENV=production.
"""

import hashlib
import random
import sys
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.config import get_settings
from app.db.database import close_pool, get_pool
from app.models.user import Role
from app.repositories.party_repository import CustomerRepository, MerchantRepository
from app.repositories.user_repository import UserRepository
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService

DEMO_PASSWORD = "demo-password-123"
USERS = [
    ("admin@demo.fraudshield.dev", "Demo Admin", Role.ADMIN),
    ("asha@demo.fraudshield.dev", "Asha (analyst)", Role.ANALYST),
    ("ravi@demo.fraudshield.dev", "Ravi (analyst)", Role.ANALYST),
]
MERCHANTS = ["GROCERY-MART", "METRO-RIDES", "BOOK-HOUSE", "CITY-PHARMACY", "GADGET-WORLD"]
# customer id -> usual amount in INR. The first two are the characters in scripts/demo.py.
CUSTOMERS = {"DEMO-PRIYA": 1500, "DEMO-KABIR": 2500} | {f"DEMO-C{n}": 800 * n for n in range(1, 11)}
PAYMENTS_PER_CUSTOMER = 30
HISTORY_DAYS = 28  # inside the 30-day window the features look at


def device_of(customer: str) -> str:
    return f"{customer}-PHONE"


def main() -> int:
    if get_settings().app_env == "production":
        print("Refusing to create demo users with a public password in production.")
        return 1
    try:
        with get_pool().connection() as conn:
            users = UserRepository(conn)
            for email, name, role in USERS:
                if users.get_by_email(email) is None:
                    data = RegisterRequest(email=email, full_name=name, password=DEMO_PASSWORD)
                    AuthService(conn).register(data, role=role)

            merchants = [MerchantRepository(conn).get_or_create(m) for m in MERCHANTS]
            rng = random.Random(42)
            now = datetime.now(UTC)
            added = 0
            for customer, usual in CUSTOMERS.items():
                customer_pk = CustomerRepository(conn).get_or_create(customer)
                for n in range(PAYMENTS_PER_CUSTOMER):
                    # A fixed id per payment, so a second run hits ON CONFLICT DO NOTHING.
                    tid = uuid.uuid5(uuid.NAMESPACE_URL, f"fraudshield-demo/{customer}/{n}")
                    ago = timedelta(days=1 + rng.random() * (HISTORY_DAYS - 1))
                    # Imported history: it happened before FraudShield was scoring, so these
                    # rows have no risk assessment. Only here do we set created_at ourselves.
                    cur = conn.execute(
                        """
                        INSERT INTO transactions (
                            transaction_id, idempotency_key, request_hash, customer_id,
                            merchant_id, amount, currency, device_id, ip_address, country,
                            status, created_at
                        )
                        VALUES (
                            %(tid)s, %(key)s, %(hash)s, %(customer)s, %(merchant)s, %(amount)s,
                            'INR', %(device)s, '10.0.0.1', 'IN', 'APPROVED', %(created_at)s
                        )
                        ON CONFLICT DO NOTHING
                        """,
                        {
                            "tid": tid,
                            "key": f"demo-seed-{tid}",
                            "hash": hashlib.sha256(tid.bytes).hexdigest(),
                            "customer": customer_pk,
                            "merchant": rng.choice(merchants),
                            "amount": Decimal(usual * rng.uniform(0.6, 1.4)).quantize(
                                Decimal("0.01")
                            ),
                            "device": device_of(customer),
                            "created_at": now - ago,
                        },
                    )
                    added += cur.rowcount
        print(f"Demo data ready: {len(USERS)} users, {len(CUSTOMERS)} customers, {added} new rows")
        print(f"Password for all demo users: {DEMO_PASSWORD}")
        for email, _, role in USERS:
            print(f"  {role.value:8} {email}")
        return 0
    finally:
        close_pool()


if __name__ == "__main__":
    sys.exit(main())
