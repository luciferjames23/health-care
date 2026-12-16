-- 058: What the patient said about insurance when booking in the app chat: INSURED, SELF_PAY or NOT_SURE.
-- Empty for all other bookings. Adding an empty column does not rewrite the table.
ALTER TABLE appointments ADD COLUMN IF NOT EXISTS insurance_status VARCHAR(20)
    CHECK (insurance_status IN ('INSURED', 'SELF_PAY', 'NOT_SURE'));
