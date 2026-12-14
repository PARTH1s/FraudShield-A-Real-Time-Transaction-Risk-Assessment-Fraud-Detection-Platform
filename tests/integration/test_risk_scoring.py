"""Scoring through the real service, PostgreSQL and Redis."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from app.db.database import get_pool
from app.db.redis import get_redis, redis_breaker
from app.models.assessment import Decision
from app.repositories.assessment_repository import AssessmentRepository
from app.schemas.transaction import TransactionCreate
from app.services.transaction_service import SubmitResult, TransactionService


class BrokenRedis:
    """Behaves like a Redis client whose server is down."""

    calls = 0

    def pipeline(self, *_, **__):
        type(self).calls += 1
        raise RedisConnectionError("redis is down")

    incr = pipeline


def submit(redis: Redis | BrokenRedis | None = None, **overrides) -> SubmitResult:
    body = {
        "transaction_id": uuid.uuid4(),
        "customer_id": "C1",
        "merchant_id": "M1",
        "amount": Decimal("100"),
        "device_id": "PHONE",
        "country": "IN",
        **overrides,
    }
    with get_pool().connection() as conn:
        return TransactionService(conn, redis).submit(
            TransactionCreate(**body), idempotency_key=str(uuid.uuid4()), submitted_by=None
        )


def reasons(result: SubmitResult) -> set[str]:
    assert result.assessment is not None
    return {r.rule for r in result.assessment.rule_results if r.triggered}


def scalar(query: str):
    with get_pool().connection() as conn:
        row = conn.execute(query).fetchone()
        assert row is not None
        return next(iter(row.values()))


@pytest.fixture(params=["redis", "postgres"])
def backend(request):
    """Run a test with Redis and again with the PostgreSQL fallback: same answers expected."""
    return None if request.param == "redis" else BrokenRedis()


def test_first_transaction_is_approved(backend) -> None:
    result = submit(backend)
    assert reasons(result) == set()  # no history yet, so nothing counts as "new"
    assert result.assessment.decision is Decision.APPROVE
    assert result.transaction.status == "APPROVED"


def test_new_device_and_country(backend) -> None:
    submit(backend)
    result = submit(backend, device_id="LAPTOP", country="US")
    assert reasons(result) == {"NEW_DEVICE", "NEW_COUNTRY"}
    assert result.assessment.decision is Decision.REVIEW  # 15 + 20
    assert result.transaction.status == "UNDER_REVIEW"
    assert reasons(submit(backend, device_id="LAPTOP", country="US")) == set()  # now known


def test_missing_device_is_not_a_new_device(backend) -> None:
    submit(backend)
    assert reasons(submit(backend, device_id=None, country=None)) == set()


def test_high_amount_needs_history_in_the_same_currency(backend) -> None:
    for _ in range(5):
        submit(backend)
    assert reasons(submit(backend, amount=Decimal("5000"), currency="USD")) == set()
    assert reasons(submit(backend, amount=Decimal("5000"))) == {"HIGH_AMOUNT"}


def test_fifteen_quick_transactions_trigger_velocity(backend) -> None:
    triggered = ["HIGH_VELOCITY" in reasons(submit(backend)) for _ in range(15)]
    assert triggered == [False] * 10 + [True] * 5


def test_customers_do_not_affect_each_other(backend) -> None:
    for _ in range(11):
        submit(backend)
    assert reasons(submit(backend, customer_id="C2", device_id="X", country="US")) == set()


def test_flagged_device_does_not_become_known(backend) -> None:
    for _ in range(11):
        submit(backend)
    attack = {"amount": Decimal("5000"), "device_id": "STOLEN", "country": "RU"}
    first, second = submit(backend, **attack), submit(backend, **attack)
    assert first.assessment.decision is Decision.FLAG
    assert first.transaction.status == "FLAGGED"
    assert {"NEW_DEVICE", "NEW_COUNTRY"} <= reasons(second)  # still suspicious


# --- storage ------------------------------------------------------------------------------


def test_assessment_and_features_are_stored() -> None:
    result = submit()
    with get_pool().connection() as conn:
        stored = AssessmentRepository(conn).get_by_transaction(result.transaction.id)
    assert stored == result.assessment
    assert scalar("SELECT source FROM transaction_features") == "REDIS"


def test_nothing_is_saved_if_scoring_fails(monkeypatch) -> None:
    def boom(*_, **__):
        raise RuntimeError("scoring failed")

    monkeypatch.setattr("app.services.risk_service.RiskService.assess", boom)
    with pytest.raises(RuntimeError):
        submit()
    assert scalar("SELECT count(*) FROM transactions") == 0


# --- concurrency and outages --------------------------------------------------------------


def test_parallel_burst_cannot_slip_under_the_velocity_limit() -> None:
    submit()  # creates the customer
    barrier = threading.Barrier(50)

    def worker(_: int) -> SubmitResult:
        barrier.wait()
        return submit()

    with ThreadPoolExecutor(max_workers=50) as ex:
        results = list(ex.map(worker, range(50)))

    # 51 in total and 10 are allowed, so exactly 41 must trigger, whatever the order.
    assert sum("HIGH_VELOCITY" in reasons(r) for r in results) == 41


def test_redis_outage_is_degraded_and_then_recovers_with_correct_counts() -> None:
    for _ in range(5):
        submit()

    BrokenRedis.calls = 0
    broken = BrokenRedis()
    during = [submit(broken, device_id="TABLET") for _ in range(6)]
    assert all(r.assessment.degraded for r in during)
    assert all(r.assessment.degraded_reason == "REDIS_UNAVAILABLE" for r in during)
    assert BrokenRedis.calls == 1  # the breaker stops us from retrying on every request

    # Redis is back, but its data is from before the outage. It must not be trusted as is.
    redis_breaker._open_until = 0.0
    after = submit(device_id="TABLET")
    assert after.assessment.degraded is False
    assert reasons(after) == {"HIGH_VELOCITY"}  # 12th transaction, and TABLET is known


def test_flushed_redis_is_reloaded_from_postgres() -> None:
    for _ in range(10):
        submit()
    get_redis().flushdb()
    assert reasons(submit(device_id="NEW")) == {"HIGH_VELOCITY", "NEW_DEVICE"}
