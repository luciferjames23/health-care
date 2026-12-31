-- 067: One-use tokens for self-registration in the mobile app, given after an OTP check of a number without a patient.
-- Only the SHA-256 of a token is stored. patient_id is what the token was used for, so a retry returns the same patient.
CREATE TABLE IF NOT EXISTS mobile_registration_tokens (
    id BIGSERIAL PRIMARY KEY,
    phone VARCHAR(20) NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,
    scope VARCHAR(20) NOT NULL DEFAULT 'register',
    device_id VARCHAR(100),
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    patient_id BIGINT REFERENCES patients(id),
    created_patient BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- "How many patients did this phone register today?"
CREATE INDEX IF NOT EXISTS idx_mobile_registration_tokens_phone_used
    ON mobile_registration_tokens (phone, used_at DESC);
