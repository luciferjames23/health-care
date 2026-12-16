-- 060: What was changed on a patient from the mobile app, one row per field.
-- changed_by_account is the phone number of the signed-in account. The values are personal data: never log them.
CREATE TABLE IF NOT EXISTS mobile_patient_changes (
    id BIGSERIAL PRIMARY KEY,
    patient_id BIGINT NOT NULL REFERENCES patients(id),
    changed_by_account VARCHAR(20) NOT NULL,
    field_name VARCHAR(50) NOT NULL,
    old_value TEXT,
    new_value TEXT,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_mobile_patient_changes_patient
    ON mobile_patient_changes (patient_id, changed_at DESC);
