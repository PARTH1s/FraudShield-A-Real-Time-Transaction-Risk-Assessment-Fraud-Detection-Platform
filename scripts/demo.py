"""A guided tour of FraudShield against a running API. Every line shown is a real response.

    docker compose exec api python -m scripts.seed_database
    docker compose exec api python -m scripts.demo

Exits with an error if any step behaves differently than described, so it also works as a
smoke test of the whole stack (API, PostgreSQL, Redis and the Celery worker).
"""

import argparse
import sys
import time
import uuid
from typing import Any

import httpx

from scripts.seed_database import DEMO_PASSWORD, device_of

BOLD, DIM, RED, GREEN, YELLOW, CYAN, RESET = (
    f"\033[{code}m" for code in ("1", "2", "31", "32", "33", "36", "0")
)
DECISION_COLOR = {"APPROVE": GREEN, "REVIEW": YELLOW, "FLAG": RED}


class DemoFailed(Exception):
    pass


class Demo:
    def __init__(self, base_url: str, delay: float):
        self.http = httpx.Client(base_url=base_url, timeout=10)
        self.delay = delay
        self.run = uuid.uuid4().hex[:6]  # new device names every run, so it can be repeated
        self.tokens = {name: self._login(name) for name in ("asha", "ravi", "admin")}

    def _login(self, name: str) -> str:
        resp = self.http.post(
            "/api/v1/auth/login",
            json={"email": f"{name}@demo.fraudshield.dev", "password": DEMO_PASSWORD},
        )
        if resp.status_code != 200:
            raise DemoFailed("Demo users not found. Run `python -m scripts.seed_database` first.")
        return resp.json()["access_token"]

    def call(self, who: str, method: str, path: str, expect: int, **kwargs: Any) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.tokens[who]}", **kwargs.pop("headers", {})}
        resp = self.http.request(method, f"/api/v1{path}", headers=headers, **kwargs)
        if resp.status_code != expect:
            raise DemoFailed(f"{method} {path}: expected {expect}, got {resp.status_code}")
        return resp

    def title(self, text: str) -> None:
        time.sleep(self.delay)
        print(f"\n{BOLD}{CYAN}▶ {text}{RESET}", flush=True)
        time.sleep(self.delay / 2)

    def line(self, text: str) -> None:
        print(f"  {text}", flush=True)
        time.sleep(self.delay / 4)

    def pay(self, customer: str, amount: str, device: str, country: str) -> dict[str, Any]:
        return {
            "transaction_id": str(uuid.uuid4()),
            "customer_id": customer,
            "merchant_id": "GADGET-WORLD",
            "amount": amount,
            "currency": "INR",
            "device_id": device,
            "country": country,
        }

    def submit(self, body: dict[str, Any], *decisions: str, retry: bool = False) -> dict[str, Any]:
        key = {"Idempotency-Key": f"demo-{body['transaction_id']}"}
        expect = 200 if retry else 201
        resp = self.call("asha", "POST", "/transactions", expect, json=body, headers=key)
        data, ms = resp.json(), resp.elapsed.total_seconds() * 1000
        risk = data["risk"]
        color = DECISION_COLOR[risk["decision"]]
        self.line(
            f"{resp.status_code}  score {risk['risk_score']:5.1f}  "
            f"{BOLD}{color}{risk['decision']}{RESET}  {DIM}{ms:.0f} ms{RESET}"
        )
        if risk["decision"] not in decisions:
            raise DemoFailed(f"Expected {' or '.join(decisions)}, got {risk['decision']}")
        return data

    def explain(self, data: dict[str, Any]) -> None:
        for e in data["risk"]["explanations"]:
            if e["contribution"] > 0:
                self.line(f"{DIM}+{e['contribution']:4.1f}{RESET}  {e['reason']}")

    def wait_for_alert(self, transaction_id: str) -> dict[str, Any]:
        """The Celery worker creates alerts in the background, so poll for this one."""
        started = time.monotonic()
        while time.monotonic() - started < 90:  # longer than the relay's catch-up time
            params = {"transaction_id": transaction_id}
            items = self.call("asha", "GET", "/alerts", 200, params=params).json()["items"]
            if items:
                alert = items[0]
                self.line(f"Alert #{alert['id']}  severity {alert['severity']}  {alert['status']}")
                return alert
            time.sleep(0.1)
        raise DemoFailed("No alert appeared. Is the Celery worker running?")

    def resolve(self, alert: dict[str, Any], resolution: str, notes: str) -> None:
        body = {"resolution": resolution, "notes": notes}
        data = self.call("asha", "POST", f"/alerts/{alert['id']}/resolve", 200, json=body).json()
        self.line(f"Asha: {resolution}  ->  payment is now {data['transaction']['status']}")

    def play(self) -> None:
        self.title("1. Priya buys something ordinary: usual phone, usual amount")
        normal = self.pay("DEMO-PRIYA", "1450.00", device_of("DEMO-PRIYA"), "IN")
        self.submit(normal, "APPROVE")

        self.title("2. The network drops and the app retries with the same Idempotency-Key")
        self.submit(normal, "APPROVE", retry=True)
        self.line("200, not 201: the original answer is replayed, nobody is charged twice")

        self.title("3. Minutes later: 60x the usual amount, unknown phone, another country")
        stolen = self.submit(
            self.pay("DEMO-PRIYA", "90000.00", f"UNKNOWN-{self.run}", "RU"), "FLAG"
        )
        self.explain(stolen)

        self.title("4. A Celery worker has already raised an alert. Two analysts grab it")
        alert = self.wait_for_alert(stolen["transaction_id"])
        self.call("asha", "POST", f"/alerts/{alert['id']}/assign", 200)
        self.line(f"Asha: {GREEN}200 claimed{RESET}")
        lost = self.call("ravi", "POST", f"/alerts/{alert['id']}/assign", 409).json()["error"]
        self.line(f"Ravi: {YELLOW}409 {lost['code']}{RESET}")

        self.title("5. Asha calls Priya, who knows nothing about it")
        self.resolve(alert, "CONFIRMED_FRAUD", "Customer did not make this payment")

        self.title("6. The audit log remembers who did what (and can't be edited)")
        params = {"entity_type": "alert", "entity_id": str(alert["id"])}
        entries = self.call("admin", "GET", "/audit-logs", 200, params=params).json()["items"]
        for e in reversed(entries):
            self.line(f"{e['action']:15}  {e['actor_email'] or 'system'}")
        actions = [e["action"] for e in reversed(entries)]
        if actions != ["ALERT_CREATED", "ALERT_ASSIGNED", "ALERT_RESOLVED"]:
            raise DemoFailed(f"Unexpected audit trail: {actions}")
        print(flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Guided tour of a running FraudShield API")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--delay", type=float, default=0.8, help="pause between steps, seconds")
    args = parser.parse_args()
    try:
        Demo(args.base_url, args.delay).play()
    except (DemoFailed, httpx.HTTPError) as exc:
        print(f"{RED}Demo stopped: {exc}{RESET}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
