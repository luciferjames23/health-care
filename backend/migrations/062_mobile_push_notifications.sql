-- 062: Push notifications for the mobile app (Expo push service).
-- Apply this file on its own with psql (see docs/MOBILE_API_CHANGES.md), not through run_migrations.py.
-- Running it again is safe.

-- One row per reminder that was sent. The unique key is what stops a restart, or a second backend
-- process, from sending the same reminder twice: a sender first claims the row, then sends.
CREATE TABLE IF NOT EXISTS notification_log (
    id BIGSERIAL PRIMARY KEY,
    booking_id VARCHAR(50) NOT NULL,
    kind VARCHAR(30) NOT NULL,
    sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_notification_log_booking_kind UNIQUE (booking_id, kind)
);

-- Settings of a mobile account (= the phone number it signs in with). No row means the defaults.
CREATE TABLE IF NOT EXISTS mobile_account_settings (
    phone VARCHAR(20) PRIMARY KEY,
    notifications_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Expo push tickets whose receipt has not been read yet. Expo keeps receipts for 24 hours.
-- token is a push token: never log it.
CREATE TABLE IF NOT EXISTS mobile_push_tickets (
    ticket_id VARCHAR(100) PRIMARY KEY,
    token TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_mobile_push_tickets_created
    ON mobile_push_tickets (created_at);
