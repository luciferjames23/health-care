"""A typed phone never becomes the chat's WhatsApp number, and only changes the sender's own record.

Offline (no DB / network):  cd backend && python -m pytest tests -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent.agent_service as agent_service  # noqa: E402

MINE, OTHER, TYPED = "919876543210", "919123456780", "9555512345"
WA = f"WA_{MINE}_1"


class FakeConnection:
    record = (None, None, None)   # phone, whatsapp_number, guardian_phone of patient 7
    writes = []

    def cursor(self, **_):
        return self

    def execute(self, sql, params=()):
        self.row = None
        if sql.split()[0] in ("UPDATE", "INSERT"):
            self.writes.append((" ".join(sql.split()), params))
            if "RETURNING id, patient_code" in sql:
                self.row = (50, "MER-PAT-0000050")
        elif "SELECT phone, whatsapp_number, guardian_phone FROM patients" in sql:
            self.row = self.record
        elif "FROM patients WHERE id" in sql:
            self.row = (50, "MER-PAT-0000050", "Asha", "K")

    def fetchone(self):
        return self.row

    def fetchall(self):
        return []

    def close(self):
        pass

    commit = rollback = close


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(agent_service.db_config, "get_db_connection", FakeConnection)
    monkeypatch.setattr(FakeConnection, "writes", [])
    for name in ("log_message_to_db", "log_agent_action"):
        monkeypatch.setattr(agent_service, name, lambda *a, **k: None)
    monkeypatch.setattr(agent_service.state_manager, "save_conversation_state", lambda *a, **k: None)
    monkeypatch.setattr(agent_service.cache_service, "invalidate_cache", lambda *a, **k: None)
    monkeypatch.setattr(agent_service, "build_patient_profile_response", lambda *a, **k: {"response": "PROFILE"})
    monkeypatch.setattr(agent_service.patient_service, "get_next_canonical_patient_id", lambda cur: (50, "MER-PAT-0000050"))


def writes_to(table):
    return [(sql, params) for sql, params in FakeConnection.writes if table in sql]


def chat_number_untouched():
    return not any("whatsapp_number" in sql for sql, _ in writes_to("conversations"))


def update_phone(monkeypatch, record):
    monkeypatch.setattr(FakeConnection, "record", record)
    state = {"profile_update_stage": "AWAITING_NEW_VALUE", "profile_update_field": "PHONE", "patient_id": 7, "entities": {}}
    return agent_service.handle_profile_update_flow(WA, state, TYPED, "ENGLISH")


@pytest.mark.parametrize("record", [("+91 98765 43210", None, None), (None, MINE, None), (OTHER, None, MINE)])
def test_profile_update_changes_only_the_contact_phone(monkeypatch, record):
    reply = update_phone(monkeypatch, record)
    assert "updated successfully" in reply["response"]
    [(sql, params)] = writes_to("patients")
    assert "SET phone = %s, whatsapp_number = COALESCE(NULLIF(whatsapp_number, ''), %s)" in sql
    assert params == (TYPED, "9876543210", 7)   # the fallback is the sender's number, not the typed one
    assert chat_number_untouched()


def test_profile_update_refuses_someone_elses_record(monkeypatch):
    reply = update_phone(monkeypatch, (OTHER, OTHER, None))
    assert reply["success"] is False and FakeConnection.writes == []


def register_card(state):
    state["reg_confirmation_pending"] = True
    return agent_service.handle_registration_confirmation(WA, state, "ENGLISH")


def register_typed(state):
    state.update(reg_confirmation_pending=True, intent="REGISTER_PATIENT")
    return agent_service.process_agent_message("WEB_chat", None, "these details are correct")   # only chats without a number get here


@pytest.mark.parametrize("register,identical,record,linked", [
    (register_card, None, (None, None, None), 50),              # new patient
    (register_card, (7, "P1001"), (MINE, None, None), 7),       # already registered under the sender's number
    (register_card, (7, "P1001"), (OTHER, OTHER, None), 50),    # a stranger's name, birth date and phone
    (register_typed, None, (None, None, None), 50),
    (register_typed, (7, "P1001"), (OTHER, OTHER, None), 50),
])
def test_registration(monkeypatch, register, identical, record, linked):
    monkeypatch.setattr(FakeConnection, "record", record)
    monkeypatch.setattr(agent_service.patient_service, "find_identical_registered_patient", lambda *a, **k: identical)
    monkeypatch.setattr(agent_service.patient_id_service, "get_all_patients_by_phone", lambda *a, **k: [])
    monkeypatch.setattr(agent_service.patient_id_service, "identify_patient_by_phone", lambda *a, **k: {"found": False})
    monkeypatch.setattr(agent_service.llm_intent_router, "get_recent_conversation_history", lambda *a, **k: [])
    monkeypatch.setattr(agent_service.llm_intent_router, "route_patient_message_llm",
                        lambda **_: {"intent": "REGISTER_PATIENT", "language": "ENGLISH", "confidence": 1.0})
    if register is register_typed:  # reach the older REGISTER_PATIENT branch, not the confirmation card
        monkeypatch.setattr(agent_service, "handle_unknown_patient_identification_flow", lambda *a, **k: pytest.fail("wrong path"))
    state = agent_service.state_manager.get_default_state()
    state["registration_fields"] = {"first_name": "Asha", "last_name": "K", "date_of_birth": "1990-05-17",
                                    "gender": "Female", "phone": TYPED}
    monkeypatch.setattr(agent_service.state_manager, "get_conversation_state", lambda *a, **k: state)
    register(state)
    assert state["patient_id"] == linked
    assert chat_number_untouched()
    for sql, params in writes_to("patients"):
        assert 7 not in params or linked == 7
        if sql.startswith("INSERT"):
            phone, whatsapp_number = params[6:8]
            assert phone == "+91" + TYPED and TYPED not in whatsapp_number
