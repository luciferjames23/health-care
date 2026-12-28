-- 063: Payment gateway (Razorpay) tracking columns on payments.
--
-- Adds only the columns that are missing (gateway, gateway_order_id, gateway_payment_id,
-- gateway_status). updated_at already exists on payments (migration 020) and is not touched.
-- All new columns are nullable with no default, so existing rows are left unchanged.
--
-- Backward compatible. Idempotent: safe to re-run.

ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway            VARCHAR(20);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_order_id   VARCHAR(64);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_payment_id VARCHAR(64);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_status     VARCHAR(30);

-- One gateway order maps to exactly one payment row (also the webhook lookup key).
CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_gateway_order_id
    ON payments (gateway_order_id)
    WHERE gateway_order_id IS NOT NULL;
