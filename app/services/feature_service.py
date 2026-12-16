"""Turns a transaction into the features the fraud engine scores.

PostgreSQL is the source of truth and Redis is a cache in front of it:

    fs:epoch              bumped after a Redis outage; makes every cached customer stale
    fs:c:{id}:ready       the epoch this customer was loaded in (missing/old = reload)
    fs:c:{id}:txns        sorted set: transaction_id -> time in ms (velocity)
    fs:c:{id}:devices     set of known devices
    fs:c:{id}:countries   set of known countries
    fs:c:{id}:base:{cur}  hash with the 30-day count, average and maximum

If Redis fails, the same features are computed from PostgreSQL and marked as such.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from psycopg import Connection
from redis import Redis
from redis.exceptions import RedisError

from app.db.redis import redis_breaker
from app.models.assessment import Features, FeatureSource
from app.repositories.feature_repository import Baseline, FeatureRepository

logger = logging.getLogger(__name__)

EPOCH_KEY = "fs:epoch"
READY_TTL = 24 * 3600
KNOWN_TTL = 48 * 3600  # must outlive READY_TTL, or a loaded customer could lose its sets
TXNS_TTL = 2 * 3600  # longer than the largest window (1 hour)
BASELINE_TTL = 600
# Below this, the baseline changes a lot with each payment (and is cheap to query), so it
# is always read fresh from PostgreSQL.
BASELINE_CACHE_MIN_COUNT = 20


@dataclass(slots=True, frozen=True)
class FeatureRequest:
    transaction_pk: int
    transaction_id: str
    customer_pk: int
    currency: str
    device_id: str | None
    country: str | None
    now: datetime


def _ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


def _key(customer_pk: int, name: str) -> str:
    return f"fs:c:{customer_pk}:{name}"


class FeatureService:
    def __init__(self, conn: Connection[dict[str, Any]], redis: Redis):
        self.repo = FeatureRepository(conn)
        self.redis = redis

    def extract(self, req: FeatureRequest) -> Features:
        if not redis_breaker.is_open():
            try:
                return self._from_redis(req)
            except RedisError as exc:
                redis_breaker.record_failure()
                logger.warning("Redis unavailable, computing features from PostgreSQL: %s", exc)
        return self._from_postgres(req)

    def remember(self, req: FeatureRequest) -> None:
        """Mark this device and country as known. Call only after the commit.

        Doing it earlier would hide a new device if the transaction rolled back and the
        client retried. Best effort: a failure makes the cache reload from PostgreSQL.
        """
        if redis_breaker.is_open():
            return
        try:
            pipe = self.redis.pipeline(transaction=True)
            for name, value in (("devices", req.device_id), ("countries", req.country)):
                if value is not None:
                    key = _key(req.customer_pk, name)
                    pipe.sadd(key, value)
                    pipe.expire(key, KNOWN_TTL)
            pipe.execute()
        except RedisError as exc:
            redis_breaker.record_failure()
            logger.warning("Could not update known devices/countries in Redis: %s", exc)

    def forget_customer(self, customer_pk: int, currency: str) -> None:
        """Drop the cached view of a customer, so the next transaction reloads it.

        Used after an analyst's verdict changes which transactions count as normal. The
        velocity window is kept: it doesn't depend on verdicts.
        """
        try:
            self.redis.delete(
                _key(customer_pk, "ready"),
                _key(customer_pk, "devices"),
                _key(customer_pk, "countries"),
                _key(customer_pk, f"base:{currency}"),
            )
        except RedisError as exc:
            # The cache stays as it was until it expires (READY_TTL).
            redis_breaker.record_failure()
            logger.warning("Could not reset cached features for customer %s: %s", customer_pk, exc)

    # --- Redis ----------------------------------------------------------------------------

    def _from_redis(self, req: FeatureRequest) -> Features:
        if redis_breaker.take_cache_suspect():
            self.redis.incr(EPOCH_KEY)

        state = self._record_and_read(req)
        epoch = state["epoch"] or "0"  # missing only if Redis was flushed
        if state["ready"] != epoch:
            self._load_customer(req, epoch=epoch)
            state = self._record_and_read(req)

        baseline = self._cached_baseline(req, state["baseline"])
        return Features(
            txn_count_1m=state["count_1m"],
            txn_count_5m=state["count_5m"],
            txn_count_1h=state["count_1h"],
            history_count_30d=baseline.count,
            avg_amount_30d=baseline.avg,
            max_amount_30d=baseline.max,
            is_new_device=bool(
                req.device_id and state["device_total"] and not state["device_known"]
            ),
            is_new_country=bool(
                req.country and state["country_total"] and not state["country_known"]
            ),
            source=FeatureSource.REDIS,
        )

    def _record_and_read(self, req: FeatureRequest) -> dict[str, Any]:
        """Add this transaction and read every feature in one atomic round trip (MULTI).

        Recording *before* counting means that in a burst of parallel requests each one sees
        those before it, so a burst can't slip under the velocity limit. The member is the
        transaction id, so a retry is never counted twice.
        """
        now_ms = _ms(req.now)
        txns = _key(req.customer_pk, "txns")
        pipe = self.redis.pipeline(transaction=True)
        pipe.zadd(txns, {req.transaction_id: now_ms})
        pipe.zremrangebyscore(txns, "-inf", now_ms - 3_600_000)
        pipe.expire(txns, TXNS_TTL)
        pipe.zcount(txns, f"({now_ms - 60_000}", "+inf")
        pipe.zcount(txns, f"({now_ms - 300_000}", "+inf")
        pipe.zcard(txns)
        pipe.scard(_key(req.customer_pk, "devices"))
        pipe.sismember(_key(req.customer_pk, "devices"), req.device_id or "")
        pipe.scard(_key(req.customer_pk, "countries"))
        pipe.sismember(_key(req.customer_pk, "countries"), req.country or "")
        pipe.hgetall(_key(req.customer_pk, f"base:{req.currency}"))
        pipe.get(_key(req.customer_pk, "ready"))
        pipe.get(EPOCH_KEY)
        names = [
            "_zadd",
            "_trim",
            "_expire",
            "count_1m",
            "count_5m",
            "count_1h",
            "device_total",
            "device_known",
            "country_total",
            "country_known",
            "baseline",
            "ready",
            "epoch",
        ]
        return dict(zip(names, pipe.execute(), strict=True))

    def _load_customer(self, req: FeatureRequest, *, epoch: str) -> None:
        """Fill the cache for one customer from PostgreSQL.

        Only ever adds to the sets and never deletes them first, so it can safely run at the
        same time as other requests for the same customer.
        """
        recent = self.repo.recent_transactions(req.customer_pk, req.now - timedelta(hours=1))
        known = self.repo.known_places(req.customer_pk, req.now, exclude_pk=req.transaction_pk)

        pipe = self.redis.pipeline(transaction=True)
        if recent:
            pipe.zadd(_key(req.customer_pk, "txns"), {tid: _ms(at) for tid, at in recent})
        for name, values in (("devices", known.devices), ("countries", known.countries)):
            if values:
                pipe.sadd(_key(req.customer_pk, name), *values)
                pipe.expire(_key(req.customer_pk, name), KNOWN_TTL)
        pipe.set(_key(req.customer_pk, "ready"), epoch, ex=READY_TTL)
        pipe.execute()

    def _cached_baseline(self, req: FeatureRequest, cached: dict[str, str]) -> Baseline:
        if cached:
            return Baseline(int(cached["count"]), Decimal(cached["avg"]), Decimal(cached["max"]))
        baseline = self._baseline(req)
        if baseline.count >= BASELINE_CACHE_MIN_COUNT:
            key = _key(req.customer_pk, f"base:{req.currency}")
            pipe = self.redis.pipeline(transaction=True)
            pipe.hset(
                key,
                mapping={
                    "count": baseline.count,
                    "avg": str(baseline.avg),
                    "max": str(baseline.max),
                },
            )
            pipe.expire(key, BASELINE_TTL)
            pipe.execute()
        return baseline

    # --- PostgreSQL -----------------------------------------------------------------------

    def _baseline(self, req: FeatureRequest) -> Baseline:
        return self.repo.baseline(
            req.customer_pk, req.currency, req.now, exclude_pk=req.transaction_pk
        )

    def _from_postgres(self, req: FeatureRequest) -> Features:
        velocity = self.repo.velocity(req.customer_pk, req.now, exclude_pk=req.transaction_pk)
        known = self.repo.known_places(req.customer_pk, req.now, exclude_pk=req.transaction_pk)
        baseline = self._baseline(req)
        return Features(
            txn_count_1m=velocity.count_1m + 1,  # + 1 for the transaction itself
            txn_count_5m=velocity.count_5m + 1,
            txn_count_1h=velocity.count_1h + 1,
            history_count_30d=baseline.count,
            avg_amount_30d=baseline.avg,
            max_amount_30d=baseline.max,
            is_new_device=bool(
                req.device_id and known.devices and req.device_id not in known.devices
            ),
            is_new_country=bool(
                req.country and known.countries and req.country not in known.countries
            ),
            source=FeatureSource.POSTGRES,
        )
