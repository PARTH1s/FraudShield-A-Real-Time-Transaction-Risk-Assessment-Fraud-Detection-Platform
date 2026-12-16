import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from psycopg import Connection
from redis import Redis

from app.core.config import get_settings
from app.core.exceptions import ConflictError, NotFoundError
from app.db.redis import get_redis
from app.ml.predict import get_model
from app.models.alert import AlertSeverity
from app.models.assessment import Assessment, Decision
from app.models.transaction import Transaction, TransactionStatus
from app.repositories.assessment_repository import AssessmentRepository
from app.repositories.feature_repository import FeatureRepository
from app.repositories.outbox_repository import ALERT_REQUESTED, OutboxRepository
from app.repositories.party_repository import CustomerRepository, MerchantRepository
from app.repositories.transaction_repository import TransactionFilters, TransactionRepository
from app.schemas.transaction import TransactionCreate
from app.services.feature_service import FeatureRequest, FeatureService
from app.services.risk_service import RiskService
from app.workers.dispatch import queue_alert_event

SEVERITY_FOR_DECISION = {Decision.REVIEW: AlertSeverity.MEDIUM, Decision.FLAG: AlertSeverity.HIGH}
STATUS_FOR_DECISION = {
    Decision.APPROVE: TransactionStatus.APPROVED,
    Decision.REVIEW: TransactionStatus.UNDER_REVIEW,
    Decision.FLAG: TransactionStatus.FLAGGED,
}


@dataclass(slots=True)
class SubmitResult:
    transaction: Transaction
    assessment: Assessment | None  # None only for transactions older than the fraud engine
    created: bool  # False means this was a replay of an earlier identical request


def request_fingerprint(body: TransactionCreate) -> str:
    """SHA-256 of the normalized request body.

    Stored with the idempotency key, so we can tell "the same request sent again" (safe to
    replay) apart from "a different request reusing the key" (a client bug, rejected).
    """
    canonical = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class TransactionService:
    def __init__(self, conn: Connection[dict[str, Any]], redis: Redis | None = None):
        self.conn = conn
        self.assessments = AssessmentRepository(conn)
        self.feature_rows = FeatureRepository(conn)
        self.features = FeatureService(conn, redis if redis is not None else get_redis())
        self.risk = RiskService(get_settings(), get_model())
        self.transactions = TransactionRepository(conn)
        self.customers = CustomerRepository(conn)
        self.merchants = MerchantRepository(conn)
        self.outbox = OutboxRepository(conn)

    def submit(
        self, body: TransactionCreate, *, idempotency_key: str, submitted_by: int | None
    ) -> SubmitResult:
        fingerprint = request_fingerprint(body)

        # 1. Fast path for retries: if we've seen this key, answer from the database
        #    without writing anything.
        existing = self.transactions.get_by_idempotency_key(idempotency_key)
        if existing:
            return self._replay(existing, fingerprint)

        # 2. Insert. The unique constraints, not the check above, are what guarantee no
        #    duplicates when many identical requests arrive at the same moment.
        customer_pk = self.customers.get_or_create(body.customer_id)
        new_id = self.transactions.insert_if_new(
            transaction_id=body.transaction_id,
            idempotency_key=idempotency_key,
            request_hash=fingerprint,
            customer_pk=customer_pk,
            merchant_pk=self.merchants.get_or_create(body.merchant_id),
            submitted_by=submitted_by,
            amount=body.amount,
            currency=body.currency,
            device_id=body.device_id,
            ip_address=str(body.ip_address) if body.ip_address else None,
            country=body.country,
        )
        if new_id is not None:
            return self._score_and_commit(new_id, customer_pk, body)

        # 3. The insert did nothing, so we lost a race or hit a unique column. Find out which.
        existing = self.transactions.get_by_idempotency_key(idempotency_key)
        if existing:
            return self._replay(existing, fingerprint)
        raise ConflictError(
            "A transaction with this transaction_id already exists under a different "
            "Idempotency-Key",
            code="DUPLICATE_TRANSACTION",
        )

    def _score_and_commit(self, pk: int, customer_pk: int, body: TransactionCreate) -> SubmitResult:
        """Score the new transaction and commit it together with its assessment.

        One database transaction covers everything, so there is never a stored transaction
        without a decision: either all of it is saved or none of it is.
        """
        request = FeatureRequest(
            transaction_pk=pk,
            transaction_id=str(body.transaction_id),
            customer_pk=customer_pk,
            currency=body.currency,
            device_id=body.device_id,
            country=body.country,
            now=datetime.now(UTC),
        )
        features = self.features.extract(request)
        self.feature_rows.save(pk, features)
        assessment = self.assessments.create(
            pk, self.risk.assess(features, body.amount, request.now)
        )
        self.transactions.update_status(pk, STATUS_FOR_DECISION[assessment.decision])
        created = self.transactions.get_by_id(pk)
        assert created is not None
        # Written in the same transaction: an alert is never lost and never made for a
        # transaction that rolled back.
        event_id = None
        if assessment.decision is not Decision.APPROVE:
            event_id = self.outbox.add(
                ALERT_REQUESTED,
                pk,
                {
                    "transaction_id": str(body.transaction_id),
                    "decision": assessment.decision.value,
                    "severity": SEVERITY_FOR_DECISION[assessment.decision].value,
                    "risk_score": assessment.final_risk_score,
                },
            )
        self.conn.commit()

        if event_id is not None:
            queue_alert_event(event_id)

        # A flagged device or country must not become "known".
        if assessment.decision is not Decision.FLAG:
            self.features.remember(request)
        return SubmitResult(created, assessment, created=True)

    def get_risk(self, transaction_id: UUID) -> Assessment:
        assessment = self.assessments.get_by_transaction(self.get(transaction_id).id)
        if assessment is None:
            raise NotFoundError("This transaction has no risk assessment")
        return assessment

    def get(self, transaction_id: UUID) -> Transaction:
        txn = self.transactions.get_by_transaction_id(transaction_id)
        if txn is None:
            raise NotFoundError("Transaction not found")
        return txn

    def list(self, filters: TransactionFilters, *, page: int, size: int) -> tuple[list, bool]:
        # Fetch one extra row to know if there is a next page, without a COUNT(*).
        rows = self.transactions.list(filters, offset=(page - 1) * size, limit=size + 1)
        return rows[:size], len(rows) > size

    def _replay(self, existing: Transaction, fingerprint: str) -> SubmitResult:
        if existing.request_hash != fingerprint:
            raise ConflictError(
                "This Idempotency-Key was already used for a different request",
                code="IDEMPOTENCY_KEY_REUSED",
            )
        assessment = self.assessments.get_by_transaction(existing.id)
        return SubmitResult(existing, assessment, created=False)
