-- 050: One-time passwords for mobile app phone login.
-- Only an HMAC of the code is stored (code_hash); the plain OTP is never saved.
CREATE TABLE IF NOT EXISTS mobile_otp_codes (
    id BIGSERIAL PRIMARY KEY,
    phone VARCHAR(20) NOT NULL,
    code_hash TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    attempts INT DEFAULT 0,
    consumed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_mobile_otp_codes_phone_created
    ON mobile_otp_codes (phone, created_at DESC);
