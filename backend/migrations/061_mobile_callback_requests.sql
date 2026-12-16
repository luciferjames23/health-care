-- 061: "Please call me back" requests from the mobile app (Help screen and chat).
-- account_phone is the number of the signed-in account. It and the note are personal data: never log them.
-- escalation_id is the entry in the staff dashboard's escalation list (no foreign key: the request outlives it).
CREATE TABLE IF NOT EXISTS mobile_callback_requests (
    id BIGSERIAL PRIMARY KEY,
    patient_id BIGINT NOT NULL REFERENCES patients(id),
    account_phone VARCHAR(20) NOT NULL,
    preferred_time VARCHAR(10) NOT NULL CHECK (preferred_time IN ('NOW', 'MORNING', 'AFTERNOON', 'EVENING')),
    note VARCHAR(200),
    status VARCHAR(20) NOT NULL DEFAULT 'NEW' CHECK (status IN ('NEW', 'IN_PROGRESS', 'DONE')),
    escalation_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_mobile_callback_requests_account
    ON mobile_callback_requests (account_phone, created_at DESC);
