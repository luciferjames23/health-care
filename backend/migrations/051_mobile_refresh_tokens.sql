-- 051: Mobile app refresh tokens (stored hashed, rotated on every refresh).
-- replaced_by points to the token that superseded this one (reuse detection).
CREATE TABLE IF NOT EXISTS mobile_refresh_tokens (
    id BIGSERIAL PRIMARY KEY,
    phone VARCHAR(20) NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,
    device_id VARCHAR(100),
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    replaced_by BIGINT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- "Revoke every token of this phone" on refresh-token reuse.
CREATE INDEX IF NOT EXISTS idx_mobile_refresh_tokens_phone
    ON mobile_refresh_tokens (phone);
