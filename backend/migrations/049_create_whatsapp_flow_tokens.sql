-- 049: One-time tokens for WhatsApp Flow (native form) messages.
--
-- Each registration form sent to a patient carries a unique flow_token. The token ties the
-- submitted form back to the WhatsApp sender and conversation, expires, and is consumed
-- atomically (PENDING -> CONSUMED) so a retried webhook or a double submit can never create
-- two patients. Stores no form data; only the sender's WhatsApp number (already held in
-- conversations) and the resulting patient_id.
--
-- Backward compatible (new table only). Idempotent: safe to re-run.

CREATE TABLE IF NOT EXISTS whatsapp_flow_tokens (
    flow_token        VARCHAR(64) PRIMARY KEY,
    flow_name         VARCHAR(50) NOT NULL,
    whatsapp_number   VARCHAR(20) NOT NULL,
    conversation_code VARCHAR(100),
    language          VARCHAR(20) NOT NULL DEFAULT 'ENGLISH',
    status            VARCHAR(20) NOT NULL DEFAULT 'PENDING'
                      CHECK (status IN ('PENDING', 'CONSUMED', 'REJECTED', 'FAILED')),
    patient_id        INTEGER,
    consumed_wamid    VARCHAR(255),
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at        TIMESTAMP NOT NULL,
    consumed_at       TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_whatsapp_flow_tokens_number_status
    ON whatsapp_flow_tokens (whatsapp_number, status);
