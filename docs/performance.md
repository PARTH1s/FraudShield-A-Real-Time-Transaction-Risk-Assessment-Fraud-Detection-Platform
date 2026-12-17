# Performance

How fast FraudShield is, where the time went, and what changed it. All numbers are from
real runs and are written down as measured, including the bad ones.

## Setup

| | |
|---|---|
| Machine | Laptop, Intel i7-13620H, 16 GB RAM, Windows 11 |
| Stack | `docker compose` (Docker 29.9): API, Postgres 17, Redis 7, Celery worker and beat |
| Data | 1.15M transactions (1M from [`loadtest/seed.sql`](../loadtest/seed.sql) plus earlier test data), 20k customers |
| Load | [Locust](../loadtest/locustfile.py), on the same laptop, 60 s per run, ramp 25 users/s |
| Traffic mix | 80% new payments (5% of them risky, so REVIEW/FLAG, the outbox and Celery are in the path), 10% retries with the same Idempotency-Key, 10% reads (risk by id, recent list, status-filtered list) |

Each simulated client waits 50 to 200 ms between requests, so "users" here are busy
payment clients, not people. Locust and the server share the CPU, so treat absolute numbers
as a floor; the before/after comparison is what matters.

```bash
docker compose exec -T postgres psql -U frauduser -d fraudshield < loadtest/seed.sql
pip install -r loadtest/requirements.txt
LOAD_EMAIL=... LOAD_PASSWORD=... locust -f loadtest/locustfile.py --host http://127.0.0.1:8000 \
    --headless -u 100 -r 25 -t 60s
```

## Results

`POST /transactions` latency in ms (the payment hot path). Throughput is all requests.

| Version | Users | Req/s | p50 | p95 | p99 | Errors |
|---|---:|---:|---:|---:|---:|---:|
| **Before** (1 process) | 50 | 77 | 540 | 780 | 840 | 0% |
| | 100 | 65 | 570 | 820 | 5,600 | 1.6% |
| | 200 | 18 | 790 | 20,000 | 25,000 | **22%** (500s) |
| + query fixes (1 process) | 50 | 75 | 560 | 820 | 1,000 | 0% |
| | 100 | 15 | 5,200 | 10,000 | 10,000 | 16% (503s) |
| | 200 | 19 | 780 | 15,000 | 25,000 | 18% (503s) |
| + 4 API workers | 50 | 205 | 140 | 260 | 310 | 0% |
| | 100 | 206 | 390 | 590 | 650 | 0% |
| | 200 | 148 | 670 | 5,200 | 5,400 | 1.3% |
| **After**: + `OMP_NUM_THREADS=1` (4 workers, the default) | 50 | **304** | **41** | **130** | **160** | 0% |
| | 100 | 293 | 240 | 320 | 370 | 0% |
| | 200 | 268 | 480 | 660 | 5,100 | 0.24% |
| | 400 | 203 | 380 | 5,100 | 9,900 | 4.1% |
| Same, 8 API workers | 200 | **539** | 240 | 440 | 490 | 0% |
| | 400 | 469 | 520 | 690 | 5,100 | 0.5% |

**Summary at 50 clients: 4x the throughput (77 → 304 req/s) and p95 from 780 ms to 130 ms.
At 200 clients the old version failed 22% of requests; the new one 0.24%, or 0% with 8
workers.** With a single client, a payment takes 19 ms (p50) before and 14 ms after;
nearly all the gain is under load.

Where it breaks now: the API processes are at full CPU (8 workers used ~8 cores, Postgres
under 2), so throughput grows with worker count until the machine runs out of cores. Past
that point requests wait for a database connection and, after 5 s, get a 503.

## What was wrong, and the fixes

### 1. sklearn burning 12x the CPU it needed

With 4 workers the API container used **10.7 cores**, which 4 single-threaded Python
processes can't do. The model (HistGradientBoosting) runs its prediction through OpenMP,
which by default starts a thread per core for every call. For one row that is pure
overhead, and with dozens of requests in parallel those threads fight for the same cores:

| Per prediction, inside the container | Wall | CPU |
|---|---:|---:|
| Default | 1.03 ms | **8.25 ms** |
| `OMP_NUM_THREADS=1` | 0.69 ms | 0.69 ms |

Fix: `OMP_NUM_THREADS=1` in the [`Dockerfile`](../Dockerfile). Requests are already
parallel across processes; parallelising a single 0.7 ms prediction only adds contention.
This alone took 4 workers from 205 to 304 req/s.

### 2. One Python process, one core

Endpoints are synchronous (psycopg 3, sync driver) and run in a thread pool, but the GIL
lets only one thread run Python at a time. Profiling one submit (`cProfile`, 400 requests)
showed about half the time waiting on Postgres and Redis (the GIL is released there) and
half running Python. One process flattened out at ~77 req/s, about 13 ms of CPU per request,
and adding clients only made the queue longer.

Fix: run several uvicorn workers (`WEB_CONCURRENCY`, default 4, in
[`docker-compose.yml`](../docker-compose.yml)). Each worker has its own connection pool,
now sized by `DB_POOL_MAX_SIZE` (10 per API worker, so 40 connections; Postgres allows 100).

### 3. Overload returned 500 Internal Server Error

At 200 clients, 22% of requests failed with **500**. The log showed
`psycopg_pool.PoolTimeout: couldn't get a connection after 5.00 sec`: 40 threads queued
for 20 connections, and threads holding a connection were waiting for the GIL. Nothing was
broken. The server was full, and a 500 tells clients the opposite of what they should do.

Fix: a `PoolTimeout` now returns **503 `SERVICE_BUSY` with `Retry-After: 1`**
([`app/core/exceptions.py`](../app/core/exceptions.py), tested in
[`tests/api/test_overload.py`](../tests/api/test_overload.py)). Clients and load balancers
back off and retry, and an alert on the 5xx rate can tell "overloaded" from "bug".

The second row group in the table shows this did not make the single process faster: it is
the same server, failing honestly. The 100-client run collapsed there while the "before"
run at 100 had survived. One process at 100 clients sits right at its limit, where a burst
(here, 100 logins at once, each doing a 250 ms bcrypt check while holding a connection) can
tip it over.

### 4. Two round trips per known customer

Logging every query of one submit gave 13 to 14 round trips: the pool's connection check,
auth user lookup, idempotency check, customer, merchant, insert, one to three feature
queries (depending on what Redis has cached), features, assessment, status update, and the
final read. Customer and merchant were each
`INSERT ... ON CONFLICT DO NOTHING` followed by a `SELECT` when the row already existed,
which is nearly always.

Fix: `SELECT` first and insert only if missing
([`party_repository.py`](../app/repositories/party_repository.py)). Still safe under
concurrency: if two requests create the same new customer, the second waits on the
unique index and then finds the committed row. Saves 2 round trips per payment from a
known customer at a known merchant. It didn't move the load test numbers, since the bottleneck at that point was CPU, not
Postgres.

### 5. Status-filtered list scanning the table

`EXPLAIN ANALYZE` on the 1.15M-row table, for the list analysts use
(`GET /transactions?status=...`, newest first, 20 per page):

| Query | Before | After |
|---|---|---:|
| `status=CLEARED`, page 1 | walked `ix_transactions_created`, discarded 13,536 rows: 20.4 ms | 0.58 ms |
| `status=CLEARED`, page 50 | parallel **seq scan**, discarded 1M rows: 52.2 ms | 7.5 ms |
| `status=FLAGGED`, last 7 days, page 10 | discarded 10,897 rows: 4.6 ms | 1.3 ms |
| `status=FLAGGED`, page 1 | 0.65 ms (FLAGGED is common, found quickly) | unchanged |

The old plan was fine for common statuses and terrible for rare ones (the ones analysts
care about), and it got slower as the table grew. Fix: migration
[`0006`](../app/db/migrations/versions/0006_index_transactions_status.py) adds
`(status, created_at DESC, id DESC)`, built `CONCURRENTLY` so inserts keep flowing during
the build.

Other queries checked and left alone:
- **Customer history** (`customer_id = ?`, newest first): 0.5 ms through
  `ix_transactions_customer_created`.
- **Feature queries** (customer's last hour and 30 days): index range scans, under 1 ms.

## Known limits

- **`GET /analytics/model-performance`** aggregates every assessment for the model
  version: a parallel seq scan, 88 ms on 1M rows, growing linearly. Fine for an admin
  screen opened now and then. At scale it should read from a rollup table updated by the
  worker, or be limited to a time window.
- **Login holds a database connection for the whole bcrypt check** (~250 ms). Under a login
  storm that starves the pool. Loading the user, releasing the connection, then checking
  the password would fix it.
- **The pool checks every connection before handing it out** (one extra round trip per
  request). Safer after a Postgres restart, at a small latency cost.
- **Offset pagination** gets slower for deep pages (page 50 above). Keyset pagination
  (`WHERE (created_at, id) < (...)`) would keep every page as fast as the first.
- Both Locust and the server ran on one laptop. A separate load generator would give
  higher absolute numbers.
