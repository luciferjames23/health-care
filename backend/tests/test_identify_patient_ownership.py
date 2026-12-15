"""IDENTIFY_PATIENT: a typed patient ID or phone only finds patients under the sender's own number.

Offline (no DB / network):  cd backend && python -m pytest tests -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent.agent_service as agent_service  # noqa: E402

MINE, OTHER, CHILD_PHONE, NEW = "919876543210", "919123456780", "919555512345", "919444412345"

# id, first_name, last_name, patient_code, phone, whatsapp_number, guardian_phone
CHILD = (6, "Kid", "Own", "MER-PAT-0000006", CHILD_PHONE, None, "9876543210")
SELF = (7, "Asha", "Own", "P1001", "+91 98765 43210", None, None)
STRANGER = (8, "Secret", "Name", "P1002", OTHER, OTHER, None)
STRANGER_NEW_ID = (9, "Secret", "Name", "MER-PAT-0000009", OTHER, None, None)
SELF_PAT = (10, "Ravi", "Own", "PAT-123456", MINE, None, None)
CHILD_PAT = (11, "Minu", "Own", "PAT-234567", None, None, "+91 98765 43210")
STRANGER_PAT = (12, "Secret", "Name", "PAT-345678", OTHER, OTHER, None)
EVERYONE = [CHILD, SELF, STRANGER, STRANGER_NEW_ID, SELF_PAT, CHILD_PAT, STRANGER_PAT]


class FakeConnection:
    updates = []

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        self.rows = []
        if sql.lstrip().startswith("UPDATE"):
            self.updates.append((sql, params))
        elif "guardian_phone" in sql and "FROM patients" in sql:
            # Everyone, whatever the phone filter: the Python check must hold on its own.
            self.rows = EVERYONE
        elif "FROM patients" in sql:
            # A lookup by ID or phone without the owner check (the old bug) does find the stranger.
            self.rows = [p[:3] for p in EVERYONE if {p[3], p[4]} & set(params)]
        elif "SELECT whatsapp_number FROM conversations" in sql:
            self.rows = [(OTHER,)]  # as if a typed phone had overwritten the conversation's number

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def close(self):
        pass

    commit = rollback = close


@pytest.fixture
def identify(monkeypatch):
    """Send one IDENTIFY_PATIENT message through process_agent_message."""
    monkeypatch.setattr(agent_service.db_config, "get_db_connection", FakeConnection)
    for name in ("log_message_to_db", "log_agent_action"):
        monkeypatch.setattr(agent_service, name, lambda *a, **k: None)
    monkeypatch.setattr(agent_service.state_manager, "save_conversation_state", lambda *a, **k: None)
    monkeypatch.setattr(agent_service.patient_id_service, "get_all_patients_by_phone", lambda *a, **k: [])
    monkeypatch.setattr(agent_service.patient_id_service, "identify_patient_by_phone", lambda *a, **k: {"found": False})
    monkeypatch.setattr(agent_service.llm_intent_router, "get_recent_conversation_history", lambda *a, **k: [])
    monkeypatch.setattr(agent_service.llm_intent_router, "route_patient_message_llm",
                        lambda **_: {"intent": "IDENTIFY_PATIENT", "language": "ENGLISH", "confidence": 1.0})

    def send(text, sender=MINE):
        monkeypatch.setattr(FakeConnection, "updates", [])
        state = agent_service.state_manager.get_default_state()
        state["patient_identification_stage"] = "COMPLETED"
        state["intent"] = "IDENTIFY_PATIENT"
        monkeypatch.setattr(agent_service.state_manager, "get_conversation_state", lambda *a, **k: state)
        reply = agent_service.process_agent_message(f"WA_{sender}_1", None, text)
        return reply, state, FakeConnection.updates
    return send


@pytest.mark.parametrize("text,patient", [
    ("I am an existing patient", SELF),               # own number, own record before the child's
    ("existing patient P1001", SELF),
    ("existing patient 9876543210", SELF),
    ("existing patient MER-PAT-0000006", CHILD),      # child under the guardian's number
    ("existing patient 9555512345", CHILD),
    ("existing patient PAT-123456", SELF_PAT),
    ("existing patient pat-123456", SELF_PAT),
    ("existing patient PAT123456", SELF_PAT),
    ("existing patient PAT-234567", CHILD_PAT),       # child under the guardian's number
    ("existing patient pat234567", CHILD_PAT),
])
def test_own_family_is_found(identify, text, patient):
    reply, state, updates = identify(text)
    assert f"Welcome back, {patient[1]}" in reply["response"]
    assert state["patient_id"] == patient[0]
    assert not any("UPDATE patients" in sql for sql, _ in updates)


@pytest.mark.parametrize("text", ["existing patient P1002", "existing patient MER-PAT-0000009",
                                  "existing patient PAT-345678", "existing patient pat345678",
                                  "existing patient 9123456780"])
def test_someone_else_looks_like_unknown(identify, text):
    reply, state, updates = identify(text)
    unknown, _, _ = identify("existing patient P9999")
    assert "couldn't find" in reply["response"] and "Secret" not in str(reply)
    assert reply["response"] == unknown["response"]
    assert reply["interactive_buttons"] == unknown["interactive_buttons"]
    assert not state["patient_id"] and not state["entities"]["patient_id"] and updates == []


def test_new_number_is_still_offered_registration(identify):
    reply, state, updates = identify("I am an existing patient", sender=NEW)
    assert "register as a new patient" in reply["response"]
    assert [b["id"] for b in reply["interactive_buttons"]] == ["btn_first_time"]
    assert not state["patient_id"] and updates == []


def test_web_chat_has_no_verified_number(identify):
    assert agent_service.find_senders_patient(f"WEB_{MINE}", "P1001") is None
