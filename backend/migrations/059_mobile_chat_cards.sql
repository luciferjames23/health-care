-- 059: The cards of the app chat's answers (tables of appointments, lists of doctors), so that the history can
-- show them again. Not in messages.metadata: the agent keeps its own state there and overwrites it.
CREATE TABLE IF NOT EXISTS mobile_chat_cards (
    message_id BIGINT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    cards JSONB NOT NULL
);
