-- 064: Razorpay Payment Link columns on payments (Test Mode WhatsApp payments).
--
-- gateway_link_id          Razorpay payment link id (plink_...), also the webhook lookup key
-- gateway_link_url         short_url sent to the patient
-- gateway_link_expires_at  when Razorpay expires the link
-- checkout_context         what the webhook needs to finish the purchase (e.g. the booking
--                          details for a new appointment). Kept in our database only.
--
-- All columns are nullable with no default, so existing rows are left unchanged.
-- Backward compatible. Idempotent: safe to re-run.

ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_link_id         VARCHAR(64);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_link_url        TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_link_expires_at TIMESTAMPTZ;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS checkout_context        JSONB;

-- One payment link maps to exactly one payment row.
CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_gateway_link_id
    ON payments (gateway_link_id)
    WHERE gateway_link_id IS NOT NULL;
