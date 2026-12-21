-- 065: Razorpay webhook events (Test Mode): idempotency key and audit trail.
--
-- One row per verified webhook event. Holds internal ids, gateway ids and the amount only:
-- never the raw payload, nor the customer's phone, email or name.
--
-- result  processed     the event was applied to the payment
--         duplicate     repeat of an event already applied
--         ignored       nothing to do (event type not handled, payment unknown, ...)
--         needs_review  money may have moved but the payment was NOT changed: staff must check
--         rejected      the event was refused
--
-- Additive. Idempotent: safe to re-run.

CREATE TABLE IF NOT EXISTS razorpay_webhook_events (
    id                 BIGSERIAL PRIMARY KEY,
    event_id           VARCHAR(128) NOT NULL UNIQUE,  -- header X-Razorpay-Event-Id
    event_type         VARCHAR(64),
    payment_id         INT REFERENCES payments(id) ON DELETE SET NULL,
    gateway_link_id    VARCHAR(64),
    gateway_order_id   VARCHAR(64),
    gateway_payment_id VARCHAR(64),
    amount_paise       BIGINT,
    result             VARCHAR(20) NOT NULL
        CHECK (result IN ('processed', 'duplicate', 'ignored', 'needs_review', 'rejected')),
    note               TEXT,
    received_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_razorpay_webhook_events_payment_id
    ON razorpay_webhook_events (payment_id)
    WHERE payment_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_razorpay_webhook_events_needs_review
    ON razorpay_webhook_events (received_at)
    WHERE result = 'needs_review';
