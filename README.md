# FraudShield

**A real-time transaction risk assessment and fraud detection backend.**

FastAPI · PostgreSQL (raw SQL, psycopg 3) · Redis · Alembic · Docker

> 🚧 Work in progress. Built phase by phase. See the [roadmap](#roadmap) below.

---

## What it does (target)

FraudShield receives payment transactions, scores their fraud risk in real time using a
rule engine plus a machine-learning model, explains *why* a transaction got its score,
and gives fraud analysts an alert and investigation workflow.

## Current status: Phase 4 (rules + ML model)

- Every transaction gets a **risk score (0-100), a decision and the reasons** in the same response
- The score blends a **rule engine** with a **gradient boosting model** (40% / 60%). If the
  model can't be loaded, rules decide alone and the result is marked `degraded`.
- The model is trained on **synthetic data**, judged on a time-based test split, and compared
  with honest baselines. Results are in the [model card](docs/model-card.md).
- Customer behaviour features from **Redis**, with an automatic **PostgreSQL fallback** that is
  always marked as `degraded`, never hidden
- Transaction ingestion with **`Idempotency-Key`** support. Retries never create duplicates,
  even with 100 identical requests at the same moment (this is tested).
- Customers and merchants are created automatically the first time a transaction mentions them
- Transaction list with filters and pagination, customer history, and lookup by id
- Money stored as `NUMERIC(14,2)` and returned as an exact string (`"85000.00"`), never a float
- FastAPI app with versioned API (`/api/v1`) and OpenAPI docs
- PostgreSQL with hand-written SQL (psycopg 3 + connection pool), no ORM
- Alembic migrations written in raw SQL
- Redis connection
- JWT authentication (short-lived access token + refresh token)
- Role-based access control: `ADMIN`, `ANALYST`
- Liveness (`/health`) and readiness (`/health/ready`) checks
- Fully Dockerized: `postgres`, `redis`, a one-shot `migrate` job, and `api`
- Tests run against real PostgreSQL and Redis

## Quick start

Requirements: Docker Desktop.

```bash
cp .env.example .env          # set JWT_SECRET_KEY; if you change POSTGRES_PASSWORD, update DATABASE_URL too
docker compose up -d --build
```

- API docs (Swagger): http://127.0.0.1:8000/docs
- Health: http://127.0.0.1:8000/health/ready

Create an admin user:

```bash
docker compose run --rm api python -m scripts.create_admin \
    --email admin@example.com --name "Admin" --password "a-strong-password"
```

## API (so far)

| Method | Endpoint                | Auth        | Purpose                         |
| ------ | ----------------------- | ----------- | ------------------------------- |
| GET    | `/health`               | none        | Process is up                   |
| GET    | `/health/ready`         | none        | PostgreSQL and Redis reachable  |
| POST   | `/api/v1/auth/register` | none        | Create an analyst account       |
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

## Running tests locally

```bash
py -3.12 -m venv .venv
.venv\Scripts\activate                 # Windows  (source .venv/bin/activate on Linux/macOS)
pip install -r requirements-dev.txt    # includes pandas for training

docker compose up -d postgres redis    # tests use a separate fraudshield_test DB and Redis DB 15
pytest
ruff check . && ruff format --check .
```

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
  services/       business logic
scripts/          admin scripts and the synthetic data generator
docs/             model card (generated)
tests/            unit, API, integration and training/serving parity tests
```

## Design decisions

- **Raw SQL, no ORM.** Every query is hand-written in `app/repositories/`. That keeps the SQL
  visible, easy to `EXPLAIN ANALYZE`, and free of hidden ORM queries. Queries always use bound
  parameters (`%(name)s`) and never f-strings, which rules out SQL injection.
- **The database enforces the rules, not just the code.** There is a `CHECK` constraint on
  `role`, a case-insensitive `UNIQUE` index on `lower(email)`, and ids are
  `GENERATED ALWAYS AS IDENTITY`, so they can't be set by hand. Tests prove each of these.
- **One pooled connection and one transaction per request.** The pool commits if the request
  succeeds and rolls back on any error. Each connection is checked before use, so the API
  recovers by itself after a Postgres restart.
- **Routes contain no business logic.** Routes call services, and services use repositories.
  This keeps each layer easy to test on its own.
- **The role is checked against the database on every request, not trusted from the token.**
  If an admin removes someone's role, it takes effect right away instead of when the token expires.
- **Access and refresh tokens are typed.** A refresh token can't be used as an access token,
  and an access token can't be used as a refresh token.
- **Login gives the same error for an unknown email and a wrong password**, so nobody can use
  it to find out which emails have accounts.
- **Self-registration always creates an `ANALYST`.** Admins are created only through a script.
- **Migrations run as a separate one-shot container** before the API starts. The API never
  changes the schema itself.
- **Duplicate emails are prevented by a unique index in the database.** The service also checks
  first, but two registrations arriving at the same time are still caught by the database.

### How idempotency works

1. **Fingerprint the request.** The normalized body is hashed with SHA-256 and stored with the
   key, so `85000`, `85000.0` and `85000.00` count as the same request.
2. **Fast path for retries.** If the key already exists, answer from the database without
   writing anything. The response is `200` if the body matches and `409` if it doesn't.
3. **Insert with `ON CONFLICT DO NOTHING`.** `idempotency_key` and `transaction_id` are both
   `UNIQUE`. If two identical requests race, Postgres makes the second insert wait for the
   first to commit, and then it does nothing. The second request then reads the committed
   row and replays it.
4. **No check-then-insert in application code.** The database constraint is the only thing
   that decides, which is why the 100-thread concurrency test always ends with exactly one row.

Customers and merchants are created with the same pattern (`INSERT ... ON CONFLICT DO NOTHING`,
then `SELECT`). It never locks an existing row, so many transactions for the same customer
don't queue behind each other.

## How fraud scoring works

| Rule | Triggers when | Points |
| --- | --- | --- |
| `HIGH_AMOUNT` | Amount is more than 5x the customer's 30-day average in that currency (needs 5+ earlier payments) | 25 |
| `HIGH_VELOCITY` | More than 10 transactions in 5 minutes | 25 |
| `NEW_COUNTRY` | Customer has paid from other countries, but never this one | 20 |
| `NEW_DEVICE` | Customer has used other devices, but never this one | 15 |

The final score is

```
risk_score = 0.4 x rule points + 0.6 x (model fraud probability x 100)
```

and **0-29 is `APPROVE`, 30-69 `REVIEW`, 70-100 `FLAG`**. Weights (`RISK_RULE_WEIGHT`,
`RISK_ML_WEIGHT`) and thresholds are settings. They are demo values, not a calibrated fraud
policy. Every explanation shows how many points it added, and the points add up to the score.

If the model is missing or fails, the score is the **full** rule score (not 0.4 x rules), so an
outage never quietly approves more payments, and `degraded_reason` says `MODEL_UNAVAILABLE`.

```json
"risk": {
  "risk_score": 93.74,
  "rule_score": 85.0,
  "ml_score": 99.57,
  "model_version": "1.0.0",
  "risk_level": "HIGH",
  "decision": "FLAG",
  "reasons": ["HIGH_AMOUNT", "HIGH_VELOCITY", "NEW_DEVICE", "NEW_COUNTRY", "HIGH_ML_SCORE"],
  "explanations": [
    {"source": "RULE", "name": "HIGH_AMOUNT", "contribution": 10.0, "reason": "Amount 30000.00 is 20.0x the 30-day average of 1500.00"},
    {"source": "RULE", "name": "HIGH_VELOCITY", "contribution": 10.0, "reason": "21 transactions in 5 minutes (limit 10)"},
    {"source": "RULE", "name": "NEW_DEVICE", "contribution": 6.0, "reason": "Device not previously used by this customer"},
    {"source": "RULE", "name": "NEW_COUNTRY", "contribution": 8.0, "reason": "Country not previously used by this customer"},
    {"source": "MODEL", "name": "ML_MODEL", "contribution": 59.74, "reason": "Model v1.0.0 estimates a 99.6% chance of fraud"}
  ],
  "degraded": false,
  "degraded_reason": null
}
```

### Design notes

- **Velocity uses a Redis sorted set** (transaction id -> time). Adding the transaction and
  counting the windows is one atomic `MULTI`, so a burst of parallel requests can't slip under the
  limit. A test sends 50 at once and checks that exactly the right number trigger.
- **PostgreSQL is the source of truth, Redis is a cache.** A customer missing from Redis is
  loaded from PostgreSQL on demand.
- **Redis outage:** features come from PostgreSQL and the assessment is stored with
  `degraded = true`. A small circuit breaker skips Redis for 5 seconds after a failure, so
  requests don't each wait for a timeout.
- **After an outage, old Redis data is not trusted.** It missed the transactions made meanwhile,
  so an epoch counter is bumped and every customer is reloaded.
- **The transaction, its features and its assessment are committed together.** A transaction is
  never stored without a decision.
- **Flagged transactions don't teach the system.** Their device, country and amount are not
  treated as the customer's normal behaviour.

### The ML model

> Trained and tested on **synthetic data** from `scripts/generate_data.py`. The numbers show the
> pipeline is built and measured correctly. They say nothing about catching real fraud.

The generator makes ~270k payments from 4,000 customers over 90 days, 0.6% of them fraud:
account takeovers, card testing and "subtle" fraud that uses the customer's own phone at a few
times their usual amount. It also makes honest behaviour that *looks* risky (trips abroad, new
phones, big purchases, shopping bursts, night owls), so neither rules nor the model can be perfect.

Test results on the **newest 15%** of the data (time-based split, never used to choose anything):

| Approach | PR-AUC |
| --- | --- |
| Rules only | 0.12 |
| Isolation Forest (unsupervised) | 0.43 |
| Gradient boosting model | 0.80 |
| Served blend (0.4 rules + 0.6 ML) | 0.75 |

At the default thresholds, REVIEW-or-FLAG catches **63% of fraud with 91% precision** while
sending 0.4% of payments to review. It catches about 80% of takeovers and card testing, and only
7% of subtle fraud, which the current features can't really see.

Honest notes:
- **PR-AUC, not accuracy.** With 0.6% fraud, "approve everything" is 99.4% accurate.
- The pure model ranks better than the blend. The 0.4 rule weight is kept on purpose: rules are
  readable, can be changed without retraining, and keep working if the model breaks.
- **One feature pipeline.** `app/ml/feature_pipeline.py` builds the model input for both training
  and the API. A parity test sends real transactions through the API and checks the pandas
  training features come out identical.
- **Known skew:** the API skips FLAGGED payments when learning what is normal for a customer;
  training data has no decisions, so it can't.
- The model file is committed (550 KB) and loaded only after its checksum is verified, because
  joblib files are pickles and can run code.

Full details, including per-feature importance, are in [docs/model-card.md](docs/model-card.md).

Known limits: while Redis is down, velocity counts only committed transactions, so a parallel
burst can be under-counted. Failed-payment signals aren't used because the API doesn't receive them.

### Indexes and why each exists

| Index | Query it serves |
| --- | --- |
| `(customer_id, created_at DESC)` | Customer history and velocity features |
| `(merchant_id, created_at DESC)` | Merchant views |
| `(device_id, created_at DESC) WHERE device_id IS NOT NULL` | "Has this device been seen?" (partial index: skips rows with no device) |
| `(created_at DESC)` | Newest-first transaction list |
| `UNIQUE (idempotency_key)`, `UNIQUE (transaction_id)` | Idempotency and duplicate protection |
| `fraud_assessments (model_version)` | Live decision counts per model on `/analytics/model-performance` |
| `UNIQUE (is_active) WHERE is_active` on `model_versions` | At most one active model, enforced by the database |

## Roadmap

- [x] **Phase 1:** Foundation (Docker, DB, migrations, JWT auth, RBAC)
- [x] **Phase 2:** Transaction ingestion with idempotency keys
- [x] **Phase 3:** Redis feature extraction and rule engine
- [x] **Phase 4:** ML risk model (training, evaluation, inference)
- [ ] **Phase 5:** Async fraud alerts with Celery and an investigation workflow
- [ ] **Phase 6:** Load testing, query optimization, CI
- [ ] **Phase 7:** Docs, demo, deployment
