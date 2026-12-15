-- 052: Push notification device tokens registered by the mobile app.
CREATE TABLE IF NOT EXISTS mobile_device_tokens (
    id BIGSERIAL PRIMARY KEY,
    phone VARCHAR(20) NOT NULL,
    token TEXT UNIQUE NOT NULL,
    platform VARCHAR(10) CHECK (platform IN ('android', 'ios')),
    device_id VARCHAR(100),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    last_seen_at TIMESTAMPTZ DEFAULT NOW(),
    revoked_at TIMESTAMPTZ
);

-- Look up a phone's active devices when sending pushes.
CREATE INDEX IF NOT EXISTS idx_mobile_device_tokens_phone
    ON mobile_device_tokens (phone);
