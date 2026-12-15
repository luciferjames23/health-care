"""A registered guardian may type the P... ID of a child linked only by guardian phone.

Offline (no DB / network):  cd backend && python -m pytest tests -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent.agent_service as agent_service  # noqa: E402

MINE, OTHER = "919876543210", "919123456780"
WA = f"WA_{MINE}_1"
# id -> code, first_name, last_name, phone, whatsapp_number, guardian_phone
PATIENTS = {
    7: ("P1001", "Asha", "Own", MINE, None, None),
    6: ("P1006", "Kid", "Own", None, None, "9876543210"),
    8: ("P1002", "Secret", "Name", OTHER, OTHER, None),
    9: ("P1009", "Second", "Own", MINE, None, None),
}


def by_phone(*ids):
    return [{"id": i, "patient_code": PATIENTS[i][0], "first_name": PATIENTS[i][1], "last_name": PATIENTS[i][2],
             "full_name": f"{PATIENTS[i][1]} {PATIENTS[i][2]}"} for i in ids]


class FakeConnection:
    updates = []

    def cursor(self, **_):
        return self

    def execute(self, sql, params=()):
        self.rows = []
        if sql.lstrip().startswith("UPDATE"):
            self.updates.append((sql, params))
        elif "SELECT phone, whatsapp_number, guardian_phone FROM patients" in sql:
            self.rows = [PATIENTS[params[0]][3:]] if params[0] in PATIENTS else []
        elif "patient_code, phone, whatsapp_number, guardian_phone" in sql:
            self.rows = [(i, p[1], p[2], p[0]) + p[3:] for i, p in PATIENTS.items()]
        elif "WHERE (CAST(id AS TEXT) = %s" in sql and int(params[0]) in PATIENTS:   # profile card
            p = PATIENTS[int(params[0])]
            self.rows = [(int(params[0]),) + p[:5] + (None, None)]
        elif "SELECT id, patient_code, first_name, last_name FROM patients WHERE id" in sql and params[0] in PATIENTS:
            self.rows = [(params[0],) + PATIENTS[params[0]][:3]]

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def close(self):
        pass

    commit = rollback = close


@pytest.fixture
def chat(monkeypatch):
    """One conversation; send() keeps its state between messages."""
    monkeypatch.setattr(agent_service.db_config, "get_db_connection", FakeConnection)
    monkeypatch.setattr(FakeConnection, "updates", [])
    for name in ("log_message_to_db", "log_agent_action"):
        monkeypatch.setattr(agent_service, name, lambda *a, **k: None)
    state = agent_service.state_manager.get_default_state()
    state["patient_identification_stage"] = "COMPLETED"
    monkeypatch.setattr(agent_service.state_manager, "save_conversation_state", lambda *a, **k: None)
    monkeypatch.setattr(agent_service.state_manager, "get_conversation_state", lambda *a, **k: state)
    monkeypatch.setattr(agent_service.llm_intent_router, "get_recent_conversation_history", lambda *a, **k: [])
    monkeypatch.setattr(agent_service.llm_intent_router, "route_patient_message_llm",
                        lambda **_: {"intent": "GREETING", "language": "ENGLISH", "confidence": 1.0})

    def send(text, registered=(7,)):
        monkeypatch.setattr(agent_service.patient_id_service, "get_all_patients_by_phone", lambda *a, **k: by_phone(*registered))
        return agent_service.process_agent_message(WA, None, text)
    send.state = state
    return send


@pytest.mark.parametrize("registered", [(7,), (7, 9)])
def test_guardian_can_select_the_child_and_stays_on_it(chat, registered):
    reply = chat("P1006", registered)
    assert "Access denied" not in reply["response"]
    assert chat.state["patient_id"] == chat.state["selected_patient_id"] == 6
    chat("hello there", registered)
    assert chat.state["patient_id"] == chat.state["selected_patient_id"] == 6


@pytest.mark.parametrize("registered", [(7,), (7, 9)])
def test_reports_billing_and_cancel_gate_keeps_the_child(chat, registered):
    chat("P1006", registered)
    assert agent_service.ensure_patient_selected(WA, chat.state, "ENGLISH", "PATIENT_REPORTS") == (True, None)
    assert chat.state["patient_id"] == chat.state["entities"]["patient_id"] == 6


def test_guardian_can_switch_back(chat):
    chat("P1006")
    chat("P1001")
    assert chat.state["patient_id"] == 7


@pytest.mark.parametrize("code", ["P1002", "P9999"])
def test_other_ids_are_still_denied(chat, code):
    reply = chat(code)
    assert reply["response"] == f"Access denied. Patient ID *{code}* is not associated with this WhatsApp number."
    assert chat.state.get("selected_patient_id") is None and FakeConnection.updates == []


def test_typed_button_for_a_stranger_is_denied(chat):
    assert "Access denied" in chat("btn_select_pat_8")["response"]
    assert "Access denied" not in chat("btn_select_pat_6")["response"]


def test_a_stale_selection_of_a_stranger_is_dropped(chat):
    chat.state["selected_patient_id"] = 8
    chat("btn_cat_appts")
    assert chat.state["patient_id"] == 7
