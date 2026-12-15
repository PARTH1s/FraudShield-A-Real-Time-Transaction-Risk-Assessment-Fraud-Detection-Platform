"""Generate a labelled synthetic transaction dataset for training the fraud model.

    python -m scripts.generate_data --customers 4000 --days 90 --seed 42

Synthetic data has real limits: the fraud patterns are ones we wrote ourselves, so a model
that does well here has only learned *our* patterns. That's why the generator also adds
legitimate behaviour that looks suspicious (travel, new phones, big purchases, shopping
bursts) and fraud that looks normal (known device, home country, modest amount). A model
can't score perfectly on this data.
"""

import argparse
import csv
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

START = datetime(2026, 7, 1, tzinfo=UTC)
COUNTRIES_ABROAD = ["US", "GB", "AE", "SG", "DE", "TH", "FR", "NG", "RU", "BR"]
IST_OFFSET_H = 5.5


@dataclass
class Txn:
    at: datetime
    customer: str
    amount: float
    device: str | None
    country: str
    is_fraud: int
    kind: str


@dataclass
class Customer:
    cid: str
    join_day: float
    rate: float  # transactions per day
    median: float  # typical amount
    home: str
    hour: float  # usual hour of activity, local time
    devices: list[str] = field(default_factory=list)


class Generator:
    def __init__(self, seed: int, days: int):
        self.rng = np.random.default_rng(seed)
        self.days = days
        self.txns: list[Txn] = []

    # --- helpers ----------------------------------------------------------------------

    def _time(self, c: Customer, day: float) -> datetime:
        local_hour = float(np.clip(self.rng.normal(c.hour, 2.5), 0, 23.99))
        utc_hour = (local_hour - IST_OFFSET_H) % 24
        return START + timedelta(
            days=int(day), hours=utc_hour, seconds=float(self.rng.uniform(0, 60))
        )

    def _amount(self, c: Customer, scale: float = 1.0) -> float:
        return round(max(1.0, float(self.rng.lognormal(np.log(c.median * scale), 0.6))), 2)

    def _add(
        self,
        c: Customer,
        at: datetime,
        amount: float,
        device: str | None,
        country: str,
        fraud: int,
        kind: str,
    ) -> None:
        end = START + timedelta(days=self.days)
        if START <= at < end:
            self.txns.append(Txn(at, c.cid, round(amount, 2), device, country, fraud, kind))

    def _burst_times(self, start: datetime, n: int, mean_gap_s: float) -> list[datetime]:
        gaps = self.rng.exponential(mean_gap_s, n).cumsum() - mean_gap_s
        return [start + timedelta(seconds=float(max(g, 0))) for g in gaps]

    # --- customers --------------------------------------------------------------------

    def customer(self, i: int) -> Customer:
        r = self.rng
        c = Customer(
            cid=f"CUST{i:05d}",
            join_day=0.0 if r.random() < 0.8 else float(r.uniform(0, self.days - 10)),
            rate=float(np.clip(r.lognormal(np.log(0.6), 0.7), 0.05, 6)),
            median=float(np.clip(r.lognormal(np.log(1500), 0.9), 50, 50_000)),
            home="IN" if r.random() < 0.9 else str(r.choice(COUNTRIES_ABROAD[:5])),
            # most people pay in the day, ~10% are night owls (so "night" alone is not fraud)
            hour=float(r.uniform(9, 22)) if r.random() < 0.9 else float(r.uniform(0, 4)),
        )
        c.devices = [f"{c.cid}-D{k}" for k in range(1 if r.random() < 0.7 else 2)]
        return c

    def legit(self, c: Customer) -> None:
        r = self.rng
        n = r.poisson(c.rate * (self.days - c.join_day))
        days = np.sort(r.uniform(c.join_day, self.days, n))

        upgrade_day = float(r.uniform(c.join_day, self.days)) if r.random() < 0.15 else None
        trip = None
        if r.random() < 0.05:
            start = float(r.uniform(c.join_day, self.days))
            trip = (
                start,
                start + float(r.uniform(3, 10)),
                str(r.choice(COUNTRIES_ABROAD)),
                f"{c.cid}-TRAVEL" if r.random() < 0.3 else None,
            )

        for day in days:
            devices = list(c.devices)
            if upgrade_day is not None and day >= upgrade_day:
                devices = [f"{c.cid}-NEW", *devices]  # legit new phone becomes the main one
            device = devices[0] if r.random() < 0.8 else str(r.choice(devices))
            if r.random() < 0.05:
                device = None  # some clients don't send a device id
            country = c.home
            if trip and trip[0] <= day < trip[1]:
                country = trip[2]
                device = trip[3] or device
            scale = float(r.uniform(5, 15)) if r.random() < 0.01 else 1.0  # rare big purchase
            at = self._time(c, day)
            self._add(c, at, self._amount(c, scale), device, country, 0, "legit")

            if r.random() < 0.02:  # legit shopping burst
                for t in self._burst_times(at, int(r.integers(2, 7)), 50):
                    self._add(c, t, self._amount(c, 0.5), device, country, 0, "legit_burst")

    # --- fraud ------------------------------------------------------------------------

    def _fraud_start(self, c: Customer) -> datetime | None:
        lo = c.join_day + 5
        if lo >= self.days - 1:
            return None
        return self._time(c, float(self.rng.uniform(lo, self.days)))

    def account_takeover(self, c: Customer) -> None:
        """Stolen account: attacker's device, often a foreign country, quick high-value burst."""
        r, start = self.rng, self._fraud_start(c)
        if start is None:
            return
        start = start + timedelta(hours=float(r.uniform(-8, 8)))  # attackers keep other hours
        device = f"ATTACKER-{uuid.UUID(int=int(r.integers(0, 2**63))).hex[:10]}"
        country = str(r.choice(COUNTRIES_ABROAD)) if r.random() < 0.6 else c.home
        for t in self._burst_times(start, int(r.integers(2, 13)), 45):
            self._add(c, t, c.median * float(r.uniform(3, 20)), device, country, 1, "takeover")

    def card_testing(self, c: Customer) -> None:
        """Many tiny payments to test a card, then a large one."""
        r, start = self.rng, self._fraud_start(c)
        if start is None:
            return
        device = f"BOT-{uuid.UUID(int=int(r.integers(0, 2**63))).hex[:10]}"
        country = c.home if r.random() < 0.5 else str(r.choice(COUNTRIES_ABROAD))
        times = self._burst_times(start, int(r.integers(6, 21)), 20)
        for t in times:
            self._add(c, t, float(r.uniform(1, 100)), device, country, 1, "card_testing")
        for t in self._burst_times(times[-1] + timedelta(minutes=1), int(r.integers(1, 3)), 60):
            self._add(c, t, c.median * float(r.uniform(5, 15)), device, country, 1, "card_testing")

    def subtle(self, c: Customer) -> None:
        """Hard case: known device, home country, only a few times the usual amount.
        Half of it happens at night, half at the customer's usual hours."""
        r, start = self.rng, self._fraud_start(c)
        if start is None or not c.devices:
            return
        if r.random() < 0.5:
            start = start.replace(hour=int(r.integers(18, 23)))  # 23:30-04:30 IST
        for k in range(int(r.integers(1, 5))):
            t = start + timedelta(minutes=float(r.uniform(0, 90)) * k)
            self._add(c, t, c.median * float(r.uniform(2, 6)), c.devices[0], c.home, 1, "subtle")

    def run(self, n_customers: int) -> list[Txn]:
        for i in range(n_customers):
            c = self.customer(i)
            self.legit(c)
            roll = self.rng.random()
            if roll < 0.03:
                self.account_takeover(c)
            elif roll < 0.042:
                self.card_testing(c)
            elif roll < 0.07:
                self.subtle(c)
        self.txns.sort(key=lambda t: t.at)
        return self.txns


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--customers", type=int, default=4000)
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("ml_training/datasets/transactions.csv"))
    args = parser.parse_args()

    gen = Generator(args.seed, args.days)
    txns = gen.run(args.customers)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "transaction_id",
                "customer_id",
                "merchant_id",
                "amount",
                "currency",
                "device_id",
                "country",
                "created_at",
                "is_fraud",
                "fraud_type",
            ]
        )
        for t in txns:
            w.writerow(
                [
                    uuid.UUID(int=int(gen.rng.integers(0, 2**63))),
                    t.customer,
                    f"M{int(gen.rng.integers(0, 500)):03d}",
                    f"{t.amount:.2f}",
                    "INR",
                    t.device or "",
                    t.country,
                    t.at.isoformat(),
                    t.is_fraud,
                    t.kind,
                ]
            )

    frauds = sum(t.is_fraud for t in txns)
    print(f"Wrote {len(txns):,} transactions to {args.out}")
    print(f"Fraud: {frauds:,} ({frauds / len(txns):.2%})")


if __name__ == "__main__":
    main()
