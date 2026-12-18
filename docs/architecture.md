# Architecture and design decisions

The reasoning behind FraudShield, in more depth than the [README](../README.md).

- [Design decisions](#design-decisions)
- [How fraud scoring works](#how-fraud-scoring-works)
- [Alerts and investigations](#alerts-and-investigations)
- [Indexes](#indexes-and-why-each-exists)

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

Customers and merchants are looked up first and created with `INSERT ... ON CONFLICT DO NOTHING`
only when missing. It never locks an existing row, so many transactions for the same customer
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

Full details, including per-feature importance, are in [docs/model-card.md](model-card.md).

Known limits: while Redis is down, velocity counts only committed transactions, so a parallel
burst can be under-counted. Failed-payment signals aren't used because the API doesn't receive them.

## Alerts and investigations

```
 POST /transactions                        Celery worker                      analyst
 ───────────────────                       ─────────────                      ───────
 score ─► REVIEW/FLAG                      process_event:                     claim  ─► IN_REVIEW
 one DB transaction:                         lock event (SKIP LOCKED)         resolve ─► RESOLVED
   transaction + assessment                  create alert (1 per txn)           txn ─► CONFIRMED_FRAUD
   + outbox_events row                       audit ALERT_CREATED                    or CLEARED
 commit, then queue the task  ──broker──►    mark event processed              customer cache reset
                                           notify: signed webhook, retried
 beat, every 30 s: re-queue events and notifications that are overdue
```

**Why an outbox?** Queuing a Celery task straight from the request can go wrong two ways: the
task runs before the transaction commits (and can't see it), or the commit succeeds but
queuing fails (and the alert is lost). Writing the event in the *same* database transaction
as the decision means it exists if and only if the decision does. Queuing is then just a fast
path: if the broker is down, the request skips it (no waiting on a timeout), and the relay
queues the event once it's overdue.

**Safe to run twice.** Celery acknowledges a task only after it finishes, so a worker crash
means the task runs again. Every step allows that:
- events are locked with `FOR UPDATE SKIP LOCKED` and marked processed in the same
  transaction that creates the alert;
- alerts are `UNIQUE` per transaction;
- a webhook is marked sent only after it succeeded. Delivery is at-least-once, so receivers
  de-duplicate on `event_id`.

**Webhook signature:** `X-FraudShield-Signature: t=<unix time>,v1=<hex HMAC-SHA256(secret, "<t>.<body>")>`.
The timestamp is signed too, so an old request can't be replayed unnoticed.

**Workflow rules** (checked in code *and* by database constraints):

| Action | Allowed when | Otherwise |
| --- | --- | --- |
| Claim | Alert is `OPEN` (or already yours, which is a no-op) | `409 ALERT_ALREADY_ASSIGNED` |
| Assign to someone else | You are ADMIN, alert not resolved | `403` / `409 ALERT_RESOLVED` |
| Resolve | Alert is `IN_REVIEW`, and it's yours or you are ADMIN | `409 ALERT_NOT_CLAIMED` / `403` |

Each change locks the alert row (`SELECT ... FOR UPDATE`) before checking these rules. A test
has 10 analysts claim one alert at the same moment: exactly one wins and only one audit entry
is written. Without the lock, the test fails with two winners.

Known limits:
- A resolved alert can't be reopened yet.
- If Redis is down at the moment a verdict is recorded, the customer's cached features stay
  as they were until they expire (24 h). Cache reloads only add devices, never remove them.
- Analysts' verdicts are labels the model could learn from, but retraining on them isn't
  wired up.

**Verdicts teach the system.** `FALSE_POSITIVE` marks the transaction `CLEARED`, so its device
and country become known to the customer. `CONFIRMED_FRAUD` keeps them out of "normal
behaviour", even if the transaction was only sent for review. The customer's cached features
in Redis are reset, so the next payment reloads them from PostgreSQL.

Checked end to end in Docker:
- Worker stopped: the payment is still scored. Its alert appears within a second of the worker
  starting again (the message waits in Redis).
- Redis (the broker) stopped: the payment is still answered in about 10 ms, marked
  `REDIS_UNAVAILABLE`. The relay created its alert about a minute after Redis came back.

## Indexes and why each exists

| Index | Query it serves |
| --- | --- |
| `(customer_id, created_at DESC)` | Customer history and velocity features |
| `(merchant_id, created_at DESC)` | Merchant views |
| `(device_id, created_at DESC) WHERE device_id IS NOT NULL` | "Has this device been seen?" (partial index: skips rows with no device) |
| `(created_at DESC)` | Newest-first transaction list |
| `(status, created_at DESC, id DESC)` | List filtered by status, e.g. the analysts' "CLEARED" view (52 ms → 7.5 ms on 1M rows, see [performance](performance.md)) |
| `UNIQUE (idempotency_key)`, `UNIQUE (transaction_id)` | Idempotency and duplicate protection |
| `fraud_assessments (model_version)` | Live decision counts per model on `/analytics/model-performance` |
| `UNIQUE (is_active) WHERE is_active` on `model_versions` | At most one active model, enforced by the database |
| `outbox_events (created_at) WHERE processed_at IS NULL` | The relay's "what's overdue" scan; stays tiny because processed rows drop out |
| `fraud_alerts (status, severity, created_at DESC)` | The review queue |
| `fraud_alerts (assigned_to, status)` | "My alerts" |
| `audit_logs (entity_type, entity_id, created_at DESC)` | An entity's history |
