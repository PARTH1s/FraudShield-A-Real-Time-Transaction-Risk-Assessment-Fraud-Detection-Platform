# FraudShield

[![CI](https://github.com/PARTH1s/FraudShield-A-Real-Time-Transaction-Risk-Assessment-Fraud-Detection-Platform/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/PARTH1s/FraudShield-A-Real-Time-Transaction-Risk-Assessment-Fraud-Detection-Platform/actions/workflows/ci.yml)

**A real-time transaction risk assessment and fraud detection backend.** It scores every payment
with a rule engine and a machine-learning model, explains the score, and gives fraud analysts an
alert and investigation workflow.

FastAPI · PostgreSQL (raw SQL, psycopg 3) · Redis · Celery · scikit-learn · Alembic · Docker

![Demo: a normal payment, a safe retry, a flagged payment, and its investigation](docs/images/demo.gif)

*A real run of [`scripts/demo.py`](scripts/demo.py). You can run it yourself, see below.*

## Highlights

- **A decision in the response.** Each payment gets a score from 0 to 100, `APPROVE`, `REVIEW` or
  `FLAG`, and the reasons, with the points each one added.
- **Retries never charge twice.** `Idempotency-Key` is enforced by the database and tested with 100
  identical requests at the same moment.
- **Alerts survive outages.** A transactional outbox means a broker or worker outage delays an alert
  but doesn't lose it. This was checked by stopping each one.
- **Keeps deciding when parts fail.** If Redis or the model is down, it falls back to PostgreSQL or to
  rules only, and marks the result `degraded`.
- **One analyst per alert.** Row locks settle simultaneous claims, and every action goes to an
  audit log on which the database blocks edits and deletes.
- **Measured, then fixed.** Load testing on 1M+ payments found a CPU problem in model scoring and
  took 50 clients from 77 to 304 requests/s.

## Architecture

```mermaid
flowchart LR
    client([Payment client]) -->|POST /transactions| api
    analyst([Fraud analyst]) -->|claim, resolve| api
    subgraph FraudShield
        api["FastAPI<br/>rules + ML model"]
        pg[("PostgreSQL<br/>source of truth, outbox, audit log")]
        redis[("Redis<br/>customer features, task queue")]
        worker["Celery worker<br/>creates alerts"]
        beat["Celery beat<br/>re-queues missed events"]
    end
    api <-->|"payment + decision + event,<br/>one transaction"| pg
    api <-->|features| redis
    api -.->|queue event| redis
    beat -.-> redis
    redis -.-> worker
    worker <--> pg
    worker -->|signed webhook| hook([Your system])
```

The payment, its risk decision and its alert event are saved in **one database transaction**, so
there is never a payment without a decision or a flagged payment without an alert on the way.

## Quick start

You need Docker.

```bash
cp .env.example .env
docker compose up -d --build
docker compose exec api python -m scripts.seed_database   # demo users, customers and history
docker compose exec api python -m scripts.demo            # the tour shown above
```

Then open http://127.0.0.1:8000/docs. The seed script prints the demo logins. To create your own
admin:

```bash
docker compose exec api python -m scripts.create_admin \
    --email admin@example.com --name "Admin" --password "a-strong-password"
```

To put it on a server with HTTPS, follow the [deployment guide](docs/deployment.md).

## How a payment is scored

```
risk_score = 0.4 x rule points + 0.6 x (model fraud probability x 100)
```

| Score | Decision | What happens |
| --- | --- | --- |
| 0-29 | `APPROVE` | Nothing more |
| 30-69 | `REVIEW` | MEDIUM alert |
| 70-100 | `FLAG` | HIGH alert |

The rules look at amount, velocity, new devices and new countries. The model is gradient boosting
over 11 features. Results on the newest 15% of the data, which was never used for training or tuning:

| Approach | PR-AUC |
| --- | --- |
| Rules only | 0.12 |
| Isolation Forest (unsupervised) | 0.43 |
| Served blend (rules + model) | 0.75 |
| Gradient boosting model alone | 0.80 |

The blend scores a little lower than the model alone. The rules stay because people can read them,
they change without retraining, and they still work if the model breaks.

**The data is synthetic.** These numbers show the pipeline is built and measured properly, not that
it catches real fraud. See the [model card](docs/model-card.md).

## Performance

`POST /transactions` latency; throughput is all requests. Locust and the whole stack on one laptop,
1.15M payments stored.

| Clients | Version | Requests/s | p95 | Errors |
| ---: | --- | ---: | ---: | ---: |
| 50 | Before | 77 | 780 ms | 0% |
| 50 | **After** (4 API workers) | **304** | **130 ms** | 0% |
| 200 | Before | 18 | 20,000 ms | 22% |
| 200 | **After** (4 API workers) | **268** | **660 ms** | 0.24% |
| 200 | **After** (8 API workers) | **539** | **440 ms** | 0% |

What was slow, how it was found and the query plans: [docs/performance.md](docs/performance.md).

## API

Interactive docs with every field are at `/docs` once it's running ([screenshot](docs/images/swagger.png)).

| Method | Endpoint                | Auth        | Purpose                         |
| ------ | ----------------------- | ----------- | ------------------------------- |
| GET    | `/health`               | none        | Process is up                   |
| GET    | `/health/ready`         | none        | PostgreSQL and Redis reachable  |
| POST   | `/api/v1/auth/register` | none        | Create an analyst account (can be turned off) |
| POST   | `/api/v1/auth/login`    | none        | Get access and refresh tokens   |
| POST   | `/api/v1/auth/refresh`  | none        | Exchange refresh for new tokens |
| GET    | `/api/v1/auth/me`       | any user    | Current user                    |
| GET    | `/api/v1/users`         | ADMIN       | List users (paginated)          |
| POST   | `/api/v1/transactions`  | any user    | Submit a transaction (needs `Idempotency-Key`) |
| GET    | `/api/v1/transactions`  | any user    | List, newest first. Filters: `status`, `customer_id`, `merchant_id`, `created_from`, `created_to` |
| GET    | `/api/v1/transactions/{transaction_id}` | any user | One transaction |
| GET    | `/api/v1/transactions/{transaction_id}/risk` | any user | Stored risk assessment with explanations |
| GET    | `/api/v1/transactions/customer/{customer_id}` | any user | A customer's history |
| GET    | `/api/v1/analytics/model-performance` | any user | Active model, its test metrics and live decision counts |
| GET    | `/api/v1/alerts` | any user | Review queue (HIGH first, then oldest). Filters: `status`, `severity`, `mine`, `transaction_id` |
| GET    | `/api/v1/alerts/{id}` | any user | Alert with its transaction and risk explanation |
| POST   | `/api/v1/alerts/{id}/assign` | any user | Claim an open alert; admins can assign anyone |
| POST   | `/api/v1/alerts/{id}/resolve` | assignee or ADMIN | `CONFIRMED_FRAUD` or `FALSE_POSITIVE`, with notes |
| GET    | `/api/v1/audit-logs` | ADMIN | Who did what, newest first. Filters: `entity_type`, `entity_id`, `actor_id`, `action` |

### Submitting a transaction

```bash
curl -X POST http://127.0.0.1:8000/api/v1/transactions \
  -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: pay-7f3c9a" \
  -H "Content-Type: application/json" \
  -d '{
        "transaction_id": "c1209e21-3d85-4bc9-9fa1-17b62a2d1001",
        "customer_id": "USER501",
        "merchant_id": "MERCHANT101",
        "amount": "85000.00",
        "currency": "INR",
        "device_id": "DEVICE501",
        "ip_address": "103.21.45.10",
        "country": "IN"
      }'
```

| What happens | Response |
| --- | --- |
| New key | `201 Created` |
| Same key, same body (a retry) | `200 OK` with the original transaction and `Idempotent-Replayed: true` |
| Same key, different body | `409` with `IDEMPOTENCY_KEY_REUSED` |
| New key, but a `transaction_id` that already exists | `409` with `DUPLICATE_TRANSACTION` |

Errors use one shape:

```json
{ "error": { "code": "FORBIDDEN", "message": "You do not have permission to perform this action" } }
```

## Design decisions

| Decision | Why |
| --- | --- |
| Raw SQL, no ORM | Every query is visible, easy to `EXPLAIN`, and always parameterized |
| Idempotency enforced by unique constraints | Checking in code first leaves a gap between two simultaneous requests |
| Transactional outbox | Queuing straight from the request can lose alerts, or run before the commit |
| One codebase, separate API and worker processes | One thing to deploy and test; splitting into services would add cost without a need |
| Redis is only a cache | Losing it costs speed, not data |
| Time-based train/test split | A random split lets the model peek at the future |
| PR-AUC, not accuracy | With 0.6% fraud, approving everything is 99.4% accurate |

The full reasoning, failure handling and the purpose of each index are in
[docs/architecture.md](docs/architecture.md).

## Development

```bash
py -3.12 -m venv .venv
.venv\Scripts\activate                 # Windows  (source .venv/bin/activate on Linux/macOS)
pip install -r requirements-dev.txt    # includes pandas for training

docker compose up -d postgres redis    # tests use a separate fraudshield_test DB and Redis DB 15
pytest
ruff check . && ruff format --check .
```

### Load testing

```bash
docker compose up -d --build
docker compose exec -T postgres psql -U frauduser -d fraudshield < loadtest/seed.sql   # 1M rows
pip install -r loadtest/requirements.txt
# register a user first (POST /api/v1/auth/register), then:
LOAD_EMAIL=... LOAD_PASSWORD=... locust -f loadtest/locustfile.py --host http://127.0.0.1:8000
```

Results, profiling and the query plans are in [docs/performance.md](docs/performance.md).

### Retraining the model

```bash
python -m scripts.generate_data          # ~270k synthetic transactions -> ml_training/datasets/
python -m app.ml.train --version 1.0.1   # trains, evaluates, writes the artifact and docs/model-card.md
```

Then set `MODEL_PATH=app/ml/artifacts/fraud-model-v1.0.1.joblib`. On startup the API checks the
file's SHA-256, the feature list and the scikit-learn version against the metadata, and registers
the model as the active row in `model_versions`.

## Project structure

```
app/
  api/            routes (thin: validate input, call a service, return a schema)
  core/           config, security (JWT, hashing), logging, error handling
  fraud_engine/   rules and scoring (pure Python, no I/O)
  ml/             feature vector (shared by training and API), training, evaluation, inference
    artifacts/    the trained model + its metadata (versioned, checksummed)
  db/             connection pool, Redis client, Alembic migrations
  models/         plain dataclasses built from database rows (no ORM)
  schemas/        Pydantic request/response models
  repositories/   all SQL lives here (parameterized queries only)
  services/       business logic (scoring, features, alerts workflow, webhook notifier)
  workers/        Celery app, tasks (alert processing, notifications, outbox relay)
scripts/          demo data, guided demo, admin creation, synthetic data generator
deploy/           Caddy (HTTPS) config for production
docs/             architecture, performance report, model card, deployment guide
loadtest/         Locust load test and a 1M-row seed script
tests/            unit, API, integration and training/serving parity tests
```

## Limitations

- **Synthetic data only.** The model has never seen real fraud, and it catches only about 7% of
  "subtle" fraud, the kind done from the customer's own phone.
- **Verdicts don't retrain the model.** They update the customer's known devices and countries, but
  retraining is a manual step.
- **One server.** No replicas or failover for PostgreSQL or Redis.
- **No login rate limiting** and no metrics endpoint yet.
- **Analysts see every payment.** There are only two roles and no per-team access.
- Smaller limits are listed in the [architecture](docs/architecture.md) and
  [performance](docs/performance.md#known-limits) docs.
