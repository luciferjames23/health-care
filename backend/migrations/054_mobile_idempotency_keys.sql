-- 054: Remembers which booking a mobile request created, so a retry or double tap with the
-- same idempotency_key returns that booking instead of failing or booking twice.
CREATE TABLE IF NOT EXISTS mobile_idempotency_keys (
    phone VARCHAR(20) NOT NULL,
    idempotency_key VARCHAR(100) NOT NULL,
    request_hash CHAR(64) NOT NULL,
    booking_id VARCHAR(50) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (phone, idempotency_key)
);
