-- Bulk data for load tests and EXPLAIN ANALYZE: 1M transactions over 90 days for 20k
-- customers and 500 merchants, each with its features and assessment.
-- Query plans on a table of a few thousand rows say nothing, so measure on this.
--
--   docker compose exec -T postgres psql -U frauduser -d fraudshield < loadtest/seed.sql
--
-- Re-running it adds another million rows. Rows are tagged with the SEED- prefix.

\set ON_ERROR_STOP on
\timing on
SET synchronous_commit = off;  -- only for this session: faster bulk load

BEGIN;

INSERT INTO customers (external_id)
SELECT 'SEED-C' || g FROM generate_series(1, 20000) g
ON CONFLICT (external_id) DO NOTHING;

INSERT INTO merchants (external_id)
SELECT 'SEED-M' || g FROM generate_series(1, 500) g
ON CONFLICT (external_id) DO NOTHING;

CREATE TEMP TABLE seed_tx ON COMMIT DROP AS
SELECT
    gen_random_uuid() AS transaction_id,
    c.id AS customer_id,
    m.id AS merchant_id,
    round((exp(7 + random() * 2))::numeric, 2) AS amount,
    now() - random() * interval '90 days' AS created_at,
    random() AS r
FROM generate_series(1, 1000000) g
JOIN customers c ON c.external_id = 'SEED-C' || (1 + (g::bigint * 7919) % 20000)
JOIN merchants m ON m.external_id = 'SEED-M' || (1 + (g::bigint * 104729) % 500);

INSERT INTO transactions (
    transaction_id, idempotency_key, request_hash, customer_id, merchant_id,
    amount, currency, device_id, ip_address, country, status, created_at
)
SELECT
    transaction_id,
    'seed-' || transaction_id,
    repeat('0', 64),
    customer_id,
    merchant_id,
    amount,
    'INR',
    'SEED-DEV-' || customer_id,
    '10.0.0.1',
    'IN',
    CASE
        WHEN r < 0.910 THEN 'APPROVED'
        WHEN r < 0.970 THEN 'UNDER_REVIEW'
        WHEN r < 0.995 THEN 'FLAGGED'
        WHEN r < 0.998 THEN 'CONFIRMED_FRAUD'
        ELSE 'CLEARED'
    END,
    created_at
FROM seed_tx;

INSERT INTO transaction_features (
    transaction_id, txn_count_1m, txn_count_5m, txn_count_1h, history_count_30d,
    avg_amount_30d, max_amount_30d, is_new_device, is_new_country, source, created_at
)
SELECT t.id, 0, 0, 1, 15, t.amount, t.amount, false, false, 'POSTGRES', t.created_at
FROM transactions t
WHERE t.idempotency_key LIKE 'seed-%'
  AND NOT EXISTS (SELECT 1 FROM transaction_features f WHERE f.transaction_id = t.id);

INSERT INTO fraud_assessments (
    transaction_id, rule_score, final_risk_score, decision, rule_results,
    ml_score, model_version, created_at
)
SELECT
    t.id,
    s.score, s.score,
    CASE WHEN s.score >= 70 THEN 'FLAG' WHEN s.score >= 30 THEN 'REVIEW' ELSE 'APPROVE' END,
    '[]'::jsonb,
    s.score, '1.0.0', t.created_at
FROM transactions t
CROSS JOIN LATERAL (
    SELECT CASE
        WHEN t.status = 'APPROVED' THEN 10
        WHEN t.status IN ('UNDER_REVIEW', 'CLEARED') THEN 45
        ELSE 85
    END::numeric(5, 2) AS score
) s
WHERE t.idempotency_key LIKE 'seed-%'
  AND NOT EXISTS (SELECT 1 FROM fraud_assessments a WHERE a.transaction_id = t.id);

COMMIT;

VACUUM ANALYZE customers, merchants, transactions, transaction_features, fraud_assessments;
