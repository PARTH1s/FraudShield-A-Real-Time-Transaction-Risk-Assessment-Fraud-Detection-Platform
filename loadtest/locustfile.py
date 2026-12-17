"""Load test for the FraudShield API.

Each simulated client logs in once, then mostly submits transactions (the hot path) and
sometimes reads them back. Customers are drawn from a fixed pool, so their history and
Redis features grow during the run like real traffic, not one-off customers.

    pip install -r loadtest/requirements.txt
    LOAD_EMAIL=... LOAD_PASSWORD=... locust -f loadtest/locustfile.py --host http://127.0.0.1:8000

The user must exist already (see `scripts/create_admin.py`, or POST /api/v1/auth/register).
"""

import os
import random
import uuid

from locust import HttpUser, between, events, task

EMAIL = os.environ.get("LOAD_EMAIL", "loadtest@fraudshield.dev")
PASSWORD = os.environ.get("LOAD_PASSWORD", "load-test-password")
CUSTOMERS = int(os.environ.get("LOAD_CUSTOMERS", "5000"))
MERCHANTS = int(os.environ.get("LOAD_MERCHANTS", "300"))
# A small share of traffic looks risky (big amount, new device, foreign country), so the
# REVIEW/FLAG path, outbox insert and Celery queueing are part of the measured load.
RISKY_SHARE = float(os.environ.get("LOAD_RISKY_SHARE", "0.05"))
# Per-run prefix, so customers from earlier runs don't carry over their history.
RUN = os.environ.get("LOAD_RUN_ID", uuid.uuid4().hex[:6])


@events.init_command_line_parser.add_listener
def _describe(parser) -> None:  # noqa: ANN001
    parser.description = __doc__


class PaymentClient(HttpUser):
    wait_time = between(0.05, 0.2)

    def on_start(self) -> None:
        self._login()
        self.submitted: list[str] = []

    def _login(self) -> None:
        resp = self.client.post(
            "/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}, name="login"
        )
        resp.raise_for_status()
        self.client.headers["Authorization"] = f"Bearer {resp.json()['access_token']}"

    def _body(self) -> dict:
        n = random.randrange(CUSTOMERS)
        risky = random.random() < RISKY_SHARE
        amount = random.uniform(50_000, 400_000) if risky else random.lognormvariate(7, 1)
        return {
            "transaction_id": str(uuid.uuid4()),
            "customer_id": f"LT{RUN}-C{n}",
            "merchant_id": f"LT-M{random.randrange(MERCHANTS)}",
            "amount": f"{amount:.2f}",
            "currency": "INR",
            "device_id": f"DEV-{uuid.uuid4().hex[:8]}" if risky else f"DEV-{n}",
            "ip_address": f"10.{n % 250}.{random.randrange(250)}.{random.randrange(1, 250)}",
            "country": random.choice(["US", "NG", "RU"]) if risky else "IN",
        }

    @task(16)
    def submit(self) -> None:
        body = self._body()
        with self.client.post(
            "/api/v1/transactions",
            json=body,
            headers={"Idempotency-Key": f"lt-{body['transaction_id']}"},
            name="POST /transactions",
            catch_response=True,
        ) as resp:
            if resp.status_code == 401:  # access token expired during a long run
                resp.success()
                self._login()
            elif resp.status_code != 201:
                resp.failure(f"{resp.status_code}: {resp.text[:200]}")
            else:
                if len(self.submitted) < 200:
                    self.submitted.append(body["transaction_id"])

    @task(2)
    def retry_submit(self) -> None:
        """A client retrying an earlier request with the same key: must replay, not duplicate."""
        body = self._body()
        headers = {"Idempotency-Key": f"lt-{body['transaction_id']}"}
        url = "/api/v1/transactions"
        first = self.client.post(url, json=body, headers=headers, name="POST /transactions")
        if first.status_code != 201:
            return  # nothing was stored (e.g. a 503), so there is nothing to replay
        with self.client.post(
            url,
            json=body,
            headers=headers,
            name="POST /transactions (replay)",
            catch_response=True,
        ) as resp:
            if resp.status_code != 200 or resp.headers.get("Idempotent-Replayed") != "true":
                resp.failure(f"expected a replay, got {resp.status_code}")

    @task(1)
    def read_risk(self) -> None:
        if self.submitted:
            tid = random.choice(self.submitted)
            self.client.get(f"/api/v1/transactions/{tid}/risk", name="GET /transactions/{id}/risk")

    @task(1)
    def list_recent(self) -> None:
        self.client.get("/api/v1/transactions?size=20", name="GET /transactions")

    @task(1)
    def analyst_queue(self) -> None:
        """An analyst paging through one status, as the review screens do."""
        status = random.choice(["UNDER_REVIEW", "FLAGGED", "CONFIRMED_FRAUD", "CLEARED"])
        page = random.randint(1, 20)
        self.client.get(
            f"/api/v1/transactions?status={status}&size=20&page={page}",
            name="GET /transactions?status=",
        )
