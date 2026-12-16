-- 056: What the app chat is doing for the patient (booking, rescheduling, cancelling), one row per conversation.
-- `version` goes up with every step, so a tap on an old card can be recognised. Rows are ignored after expires_at.
CREATE TABLE IF NOT EXISTS mobile_chat_flows (
    id SERIAL PRIMARY KEY,
    conversation_id INTEGER NOT NULL UNIQUE REFERENCES conversations(id) ON DELETE CASCADE,
    flow VARCHAR(20) NOT NULL,
    step VARCHAR(20) NOT NULL,
    data JSONB NOT NULL DEFAULT '{}',
    version INTEGER NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL
);
