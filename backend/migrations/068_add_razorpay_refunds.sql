-- 068: Razorpay refunds.
--
-- refunds gets what is needed to send a refund to Razorpay once, retry it safely and match
-- its webhook events. Mock refunds leave all these columns empty.
--
-- gateway             'razorpay' for refunds made through the Razorpay refund API
-- gateway_payment_id  Razorpay payment being refunded (pay_...)
-- gateway_refund_id   Razorpay refund id (rfnd_...), empty until Razorpay accepted the refund
-- gateway_status      status at Razorpay: pending | processed | failed
-- refund_kind         'AUTO'      full refund of a captured payment that cannot be used
--                     'REQUESTED' cancellation or reschedule refund, may be partial
-- conversation_code   conversation the patient is told in
-- attempts            API attempts that failed
-- next_attempt_at     when the background job looks at a PENDING refund again
-- last_error          error class of the last failed attempt, never personal details
--
-- payments.payment_status is free text: it now also holds REFUND_PENDING.
-- All columns are nullable with no default, so existing rows are left unchanged.
-- Additive. Idempotent: safe to re-run.

ALTER TABLE refunds ADD COLUMN IF NOT EXISTS gateway            VARCHAR(20);
ALTER TABLE refunds ADD COLUMN IF NOT EXISTS gateway_payment_id VARCHAR(64);
ALTER TABLE refunds ADD COLUMN IF NOT EXISTS gateway_refund_id  VARCHAR(64);
ALTER TABLE refunds ADD COLUMN IF NOT EXISTS gateway_status     VARCHAR(30);
ALTER TABLE refunds ADD COLUMN IF NOT EXISTS refund_kind        VARCHAR(20);
ALTER TABLE refunds ADD COLUMN IF NOT EXISTS conversation_code  VARCHAR(255);
ALTER TABLE refunds ADD COLUMN IF NOT EXISTS attempts           INT;
ALTER TABLE refunds ADD COLUMN IF NOT EXISTS next_attempt_at    TIMESTAMPTZ;
ALTER TABLE refunds ADD COLUMN IF NOT EXISTS last_error         TEXT;

-- One automatic refund per Razorpay payment.
CREATE UNIQUE INDEX IF NOT EXISTS uq_refunds_auto_gateway_payment
    ON refunds (gateway_payment_id)
    WHERE refund_kind = 'AUTO';

-- One row per Razorpay refund (also the webhook lookup key).
CREATE UNIQUE INDEX IF NOT EXISTS uq_refunds_gateway_refund_id
    ON refunds (gateway_refund_id)
    WHERE gateway_refund_id IS NOT NULL;

-- The background job's lookup.
CREATE INDEX IF NOT EXISTS idx_refunds_gateway_pending
    ON refunds (next_attempt_at)
    WHERE gateway IS NOT NULL AND status = 'PENDING';
