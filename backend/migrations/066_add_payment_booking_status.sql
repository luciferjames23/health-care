-- 066: Booking outcome of a paid Razorpay checkout (Test Mode WhatsApp payments).
--
-- After a verified payment the appointment saved in checkout_context is booked
-- (razorpay_booking_service.on_payment_confirmed). These columns record how that went,
-- so a paid payment is never lost when the booking cannot be made.
--
-- booking_status      NULL      not attempted yet
--                     BOOKED    appointment booked and linked (appointment_id)
--                     RETRY     a temporary error: the reconcile job tries again
--                     FAILED    cannot be booked (e.g. slot gone): staff must arrange a refund
-- booking_attempts    number of booking attempts made
-- booking_error       short reason for the last failure (error code, never personal details)
-- booking_updated_at  when booking_status last changed
--
-- All columns are nullable with no default, so existing rows are left unchanged.
-- Additive. Idempotent: safe to re-run.

ALTER TABLE payments ADD COLUMN IF NOT EXISTS booking_status     VARCHAR(20);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS booking_attempts   INT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS booking_error      TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS booking_updated_at TIMESTAMPTZ;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_payments_booking_status' AND conrelid = 'payments'::regclass
    ) THEN
        ALTER TABLE payments ADD CONSTRAINT chk_payments_booking_status
            CHECK (booking_status IS NULL OR booking_status IN ('BOOKED', 'RETRY', 'FAILED'));
    END IF;
END $$;

-- The reconcile job's lookup: paid gateway payments not yet linked to an appointment.
CREATE INDEX IF NOT EXISTS idx_payments_paid_unbooked
    ON payments (id)
    WHERE payment_status = 'SUCCESS' AND appointment_id IS NULL AND gateway IS NOT NULL;
