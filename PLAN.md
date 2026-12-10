# FraudShield: Build Plan (Phase by Phase)

**Goal:** build a working fraud detection backend that you can show on GitHub and explain in interviews.

**Time:** about 7–8 weeks at 2–2.5 hours a day, 6 days a week.

**The one rule:** don't start the next phase until the current phase is **done, tested and committed**.

---

## Quick overview

| Phase | What you build | Time | End result |
| --- | --- | --- | --- |
| 0 | Setup your machine | 1–2 days | Docker, Python and Git all working |
| 1 | Foundation | 1 week | API + DB + Redis running in Docker, login works |
| 2 | Transactions + idempotency | 1 week | Submit transactions, no duplicates ever |
| 3 | Features + rule engine | 1.5 weeks | Every transaction gets a risk score with reasons |
| 4 | ML model | 1.5 weeks | Rules + ML together give the final score |
| 5 | Alerts with Celery | 1 week | Risky transactions create alerts automatically |
| 6 | Testing + performance + CI | 1 week | Real benchmark numbers, green CI badge |
| 7 | README + demo (+ deploy if time) | 3–5 days | Repo ready to show recruiters |

---

## Phase 0: Setup your machine (1–2 days)

### Install these
- [ ] **Python 3.12** (check with `python --version`)
- [ ] **Docker Desktop** for Windows (turn on WSL2 when it asks)
- [ ] **Git** (you already have it)
- [ ] **VS Code** extensions: Python, Docker, and an SQL tool you like (DBeaver or pgAdmin are both fine)
- [ ] **k6** (for load testing later). You can install it in Phase 6.

### Check everything works
```bash
python --version
docker --version
docker compose version
git --version
```

### Create a virtual environment
```bash
python -m venv .venv
.venv\Scripts\activate        # on Windows
pip install --upgrade pip
```

**✅ Done when:** all 4 commands print versions and `docker run hello-world` works.

---

## Phase 1: Foundation (Week 1)

**Goal:** `docker compose up` starts the API, PostgreSQL and Redis. You can register and log in.

### Day 1: Project skeleton
- [ ] Create the folder structure:
```
app/
  main.py
  api/v1/
  core/          (config.py, security.py, logging.py)
  models/
  schemas/
  repositories/
  services/
  db/            (database.py)
tests/
scripts/
docs/
```
- [ ] `requirements.txt` with: `fastapi`, `uvicorn[standard]`, `sqlalchemy>=2`, `psycopg[binary]`, `alembic`, `pydantic-settings`, `redis`, `python-jose[cryptography]`, `passlib[bcrypt]`, `pytest`, `httpx`
- [ ] `.gitignore` (add `.venv/`, `.env`, `__pycache__/`, `*.pkl`, `MY_PROJECT_GUIDE.md`)
- [ ] `.env.example` with all settings, using fake values

### Day 2: Docker
- [ ] `Dockerfile` for the API
- [ ] `docker-compose.yml` with 3 services: `api`, `postgres`, `redis`
- [ ] Add **health checks** so the API waits for Postgres to be ready
- [ ] `GET /health` returns `{"status": "ok"}`

### Day 3: Config + database
- [ ] `core/config.py` reads settings from `.env` using `pydantic-settings`
- [ ] `db/database.py` sets up the SQLAlchemy engine and session
- [ ] Set up Alembic (`alembic init app/db/migrations`)
- [ ] Make `/health` also check the DB and Redis connections

### Day 4–5: Users + JWT login
- [ ] `users` table (id, email, hashed_password, role, created_at) with a migration
- [ ] `POST /api/v1/auth/register`
- [ ] `POST /api/v1/auth/login` returns a JWT
- [ ] `GET /api/v1/auth/me`
- [ ] Roles: `ADMIN`, `ANALYST`
- [ ] A `require_role("ADMIN")` dependency for protected routes

### Day 6: Tests + commit
- [ ] Test: register, then log in, then call `/me`
- [ ] Test: a wrong password returns 401
- [ ] Test: an ANALYST calling an ADMIN route gets 403

**✅ Done when:** a fresh `docker compose up` works, Swagger opens at `localhost:8000/docs`, and you can log in from Swagger.

**Commit example:** `feat: add JWT auth with role-based access`

---

## Phase 2: Transactions + idempotency (Week 2)

**Goal:** submit a transaction, store it, fetch it. Sending the same request twice **never** creates 2 rows.

### Tasks
- [ ] Minimal `merchants` table (id, name, category, risk_level)
- [ ] `transactions` table (use the schema from the roadmap) + migration
  - `NUMERIC(14,2)` for amount (not float!)
  - `TIMESTAMPTZ` for time
  - `idempotency_key` column with a **UNIQUE** constraint
- [ ] Indexes: `(user_id, created_at DESC)`, `(device_id, created_at DESC)`
- [ ] Pydantic schema: validate amount > 0, currency is 3 letters, valid IP, country is 2 letters
- [ ] Repository: `transaction_repository.py` (only DB code here)
- [ ] Service: `transaction_service.py` (business logic here)
- [ ] Endpoints:
  - [ ] `POST /api/v1/transactions` (needs an `Idempotency-Key` header)
  - [ ] `GET /api/v1/transactions?page=1&size=20&status=...`
  - [ ] `GET /api/v1/transactions/{id}`
  - [ ] `GET /api/v1/transactions/user/{user_id}`

### How idempotency should work
1. Try to `INSERT` the transaction.
2. If the DB says "unique violation" on `idempotency_key`, **don't fail**. Fetch the existing row and return it.
3. Same key + **different body** returns `409 Conflict`.

Don't do "check first, then insert". Two requests at the same moment can both pass the check. Let the **database** decide.

### Tests
- [ ] Same key twice gives 1 row and the same response both times
- [ ] **100 requests at the same time with the same key gives exactly 1 row** ← your best test
- [ ] Invalid amount returns 422
- [ ] Pagination works

**✅ Done when:** the concurrency test passes every time.

---

## Phase 3: Features + rule engine (Weeks 3–4, about 1.5 weeks)

**Goal:** every transaction gets a risk score (0–100), a decision, and reasons.

### Part A: Feature extraction with Redis (4 days)
- [ ] `feature_service.py`
- [ ] **Velocity** with Redis sorted sets:
  - Key: `user:{id}:txns`, score = timestamp, member = transaction id
  - Count with `ZCOUNT` for the last 1 min, 5 min and 1 hour
  - Remove old entries with `ZREMRANGEBYSCORE`
  - Use a **pipeline** so it all happens in one round trip
- [ ] **Average and max amount**: keep running totals in a Redis hash
- [ ] **New device**: Redis set `user:{id}:devices` with `SISMEMBER`
- [ ] **New country**: Redis set `user:{id}:countries`
- [ ] Save features to the `transaction_features` table
- [ ] **If Redis is down:** calculate from PostgreSQL instead (slower) and mark `degraded = true`

### Part B: Rule engine (3 days)
- [ ] Base class for rules. Every rule returns `{rule, triggered, score, reason}`.
- [ ] `rules/amount_rule.py`: amount > 5× user's average → +25
- [ ] `rules/velocity_rule.py`: more than 10 transactions in 5 min → +25
- [ ] `rules/device_rule.py`: new device → +15
- [ ] `rules/geo_rule.py`: new country → +20
- [ ] `rule_registry.py`: list of active rules (easy to add more)
- [ ] `rule_engine.py`: runs all rules and returns the results. It does **not** touch the DB.

### Part C: Scoring + saving (2 days)
- [ ] `scoring.py`: total the rule scores (cap at 100)
- [ ] Decision: 0–29 → APPROVE, 30–69 → REVIEW, 70–100 → FLAG (put the thresholds in config)
- [ ] `fraud_assessments` table + migration
- [ ] `POST /transactions` now returns the score, decision and reasons
- [ ] `GET /transactions/{id}/risk`

### Tests
- [ ] A unit test for **each rule** (triggered and not triggered)
- [ ] A test for the decision thresholds (29, 30, 69, 70 exactly)
- [ ] Test: Redis down still gives an assessment, marked degraded

**✅ Done when:** sending 15 quick transactions from one user makes the later ones show `HIGH_VELOCITY`.

---

## Phase 4: Machine learning (Weeks 4–5, about 1.5 weeks)

**Goal:** add an ML score next to the rule score.

### Part A: Data (3 days)
- [ ] `scripts/generate_data.py`: create about 200K synthetic transactions over 90 days
  - Normal users: regular amounts, the same 1–2 devices, one country
  - Fraud (about 1–2%): big amounts, new devices, bursts of transactions, a different country
  - Add some **noise**, so not every fraud case is obvious (otherwise the model looks unrealistically good)
- [ ] Save it to `ml_training/datasets/`
- [ ] A short notebook to look at the data (fraud %, amount distribution)

### Part B: Training (3 days)
- [ ] `ml/feature_pipeline.py`: the **same** feature code used in training AND in the API (very important!)
- [ ] Features: amount, hour_of_day, txn_count_5m, txn_count_1h, avg_amount_30d, amount_deviation, is_new_device, is_new_country
- [ ] **Split by time**: first 70% of days = train, next 15% = validation, last 15% = test
- [ ] Train a `RandomForestClassifier` or `HistGradientBoostingClassifier` (use `class_weight="balanced"`)
- [ ] `ml/evaluate.py`: precision, recall, F1, **PR-AUC**, and a confusion matrix
- [ ] Save the model as `artifacts/model_v1.0.0.joblib` plus a `metadata.json` (features, metrics, date)

### Part C: Use it in the API (3 days)
- [ ] `model_versions` table, and save the metrics there
- [ ] `ml/predict.py`: load the model **once** at startup, not on every request
- [ ] Final score = `0.4 × rule_score + 0.6 × ml_score`
- [ ] Save `model_version` with every assessment
- [ ] **If the model fails:** use the rule score only and mark `degraded = true`
- [ ] `GET /analytics/model-performance` shows the stored metrics

### Tests
- [ ] The feature pipeline gives the same output for the same input
- [ ] The model file is missing → the API still works (degraded)
- [ ] The prediction is between 0 and 1

**✅ Done when:** the response shows `rule_score`, `ml_score`, `final_risk_score` and `model_version`.

**Write down** the test set metrics. They go in your README.

---

## Phase 5: Alerts with Celery (Week 6)

**Goal:** risky transactions create alerts in the background, and analysts can work on them.

### Tasks
- [ ] Add a `worker` service to docker-compose (same image, runs the `celery` command)
- [ ] `workers/celery_app.py` with Redis as the broker
- [ ] `fraud_alerts` table (UNIQUE on `assessment_id`)
- [ ] `alert_tasks.create_alert(assessment_id)`:
  - Runs when the decision is REVIEW or FLAG
  - **Safe to run twice**: if the alert already exists, do nothing
  - `autoretry_for`, `retry_backoff=True`, `max_retries=5`
  - `acks_late=True`, so the task isn't lost if the worker crashes
- [ ] Send the task **after** the DB commit (otherwise the worker may not find the row yet)
- [ ] Alert endpoints (ANALYST/ADMIN only):
  - [ ] `GET /alerts?status=OPEN`
  - [ ] `GET /alerts/{id}`
  - [ ] `PATCH /alerts/{id}/assign`
  - [ ] `PATCH /alerts/{id}/status` (OPEN → IN_REVIEW → CONFIRMED_FRAUD / FALSE_POSITIVE)
- [ ] `audit_logs` table: who did what, and when (logins, assignments, status changes)

### Tests
- [ ] Running `create_alert` twice for the same assessment gives 1 alert
- [ ] Two analysts assigning the same alert at once → only one wins
- [ ] An invalid status change (e.g. CLOSED → OPEN) returns 400

**✅ Done when:** you submit a risky transaction in Swagger, and a few seconds later it shows up in `GET /alerts`.

---

## Phase 6: Testing, performance + CI (Week 7)

**Goal:** prove it works and get real numbers.

### Load testing (3 days)
- [ ] `scripts/benchmark.js` (k6) or `locustfile.py`
- [ ] Run at 50 users, then 100, then keep increasing until it breaks
- [ ] Record requests/sec, p50, p95, p99 and the error rate
- [ ] Write the results in `docs/performance.md` **as they are, even if slow**

### Optimize (2 days)
- [ ] Run `EXPLAIN ANALYZE` on the slowest queries
- [ ] Fix one thing (an index, the connection pool size, a Redis pipeline)
- [ ] Run the load test again and write down **before vs after**

### CI (1 day)
- [ ] `.github/workflows/ci.yml`:
  - Install dependencies
  - Lint with `ruff`
  - Start Postgres + Redis as services
  - Run `pytest`
  - Build the Docker image
- [ ] Add the green badge to the README

**✅ Done when:** CI is green and `docs/performance.md` has a before/after table.

---

## Phase 7: README + demo (3–5 days)

### Must do
- [ ] README with:
  - One-line description + architecture diagram (draw it in excalidraw.com)
  - Features list
  - How to run (`docker compose up`, the seed script, the Swagger link)
  - API examples
  - How the fraud scoring works (rules + ML + weights)
  - Design decisions (why idempotency is enforced in the DB, why a modular monolith, why a time-based split)
  - Benchmark table
  - ML metrics table
  - **Limitations** (synthetic data, single node, etc.)
- [ ] `scripts/seed_database.py`: creates demo users, merchants and transactions
- [ ] Screenshots of Swagger and an alert flow
- [ ] A 2–3 minute demo video or GIF

### Only if you have time
- [ ] Deploy to a VPS with Nginx + HTTPS
- [ ] Prometheus `/metrics` + one Grafana dashboard
- [ ] Switch between model versions
- [ ] Replay old transactions through a new model

---

## Daily routine (keep it simple)

1. **Start (5 min):** pick 1–2 checkboxes from this file
2. **Build (1.5–2 hrs):** code + a test for it
3. **End (10 min):** run the tests, commit, tick the boxes

**Commit style:**
```
feat: add velocity rule using Redis sorted sets
fix: handle duplicate idempotency key under concurrency
test: add concurrency test for transaction submission
docs: add benchmark results
```

---

## If you get stuck

- Stuck more than 1 hour? Write down the problem in one line, take a break, then ask.
- Behind schedule? **Cut features, not tests.** Drop things from the "only if you have time" list first.
- Don't rewrite working code to make it "perfect". Move forward.

---

## Start TODAY with

1. Phase 0: install Docker Desktop + Python 3.12
2. Create the folders from Phase 1, Day 1
3. Write `docker-compose.yml` with postgres + redis and run `docker compose up`

When `localhost:8000/health` says `ok`, you've started. 🚀
