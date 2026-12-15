"""A WhatsApp sender may only see, cancel or reschedule bookings of their own family.

Offline (no DB / network):  cd backend && python -m pytest tests -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent.agent_service as agent_service  # noqa: E402

MINE, OTHER = "919876543210", "919123456780"
WA = f"WA_{MINE}_1"

# appointments.id, booking ID -> patient_id, phone, whatsapp_number, guardian_phone, guardian's phone, guardian's whatsapp
BOOKINGS = {
    (1, "APT10001"): (7, MINE, None, None, None, None),
    (2, "APT10002"): (8, OTHER, OTHER, None, None, None),
    (3, "APT10003"): (9, None, None, "+91 98765 43210", None, None),    # child, guardian_phone
    (4, "APT10004"): (10, None, None, None, "9876543210", None),        # child, linked guardian
    (5, "APT10005"): (11, None, None, None, None, None),                # no phone at all
}


class FakeConnection:
    conversation = (MINE, 7, "WHATSAPP")

    def __init__(self):
        self.rows = []

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        if "FROM conversations" in sql and "channel" in sql:
            self.rows = [self.conversation] if self.conversation else []
        elif "p.guardian_phone, g.phone" in sql:
            ref = str(params[0]).lower()
            self.rows = [v for (i, b), v in BOOKINGS.items() if ref in (str(i), b.lower())]
        else:
            self.rows = []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def close(self):
        pass

    commit = rollback = close


@pytest.fixture(autouse=True)
def database(monkeypatch):
    monkeypatch.setattr(agent_service.db_config, "get_db_connection", FakeConnection)
    monkeypatch.setattr(FakeConnection, "conversation", (MINE, 7, "WHATSAPP"))


@pytest.mark.parametrize("ref,expected", [
    ("APT10001", True), ("apt10001", True), (1, True),
    ("APT10003", True), ("APT10004", True),
    ("APT10002", False), (2, False), ("APT10005", False), ("APT99999", False), ("", False), (None, False),
])
def test_owner_is_decided_by_phone(ref, expected):
    assert agent_service.sender_owns_booking(WA, {}, ref) is expected


def test_patient_claimed_in_the_chat_does_not_count_on_whatsapp():
    claimed = {"patient_id": 8, "selected_patient_id": 8, "dependent_patient_id": 8}
    assert agent_service.sender_owns_booking(WA, claimed, "APT10002") is False


def test_number_comes_from_the_session_code_when_the_row_has_none(monkeypatch):
    monkeypatch.setattr(FakeConnection, "conversation", None)
    assert agent_service.sender_owns_booking(WA, {}, "APT10001") is True
    assert agent_service.sender_owns_booking(WA, {}, "APT10002") is False


def test_web_chat_uses_the_identified_patient(monkeypatch):
    monkeypatch.setattr(FakeConnection, "conversation", ("919999999999", None, "WEB"))
    assert agent_service.sender_owns_booking("CONV_ABC", {"patient_id": 8}, "APT10002") is True
    assert agent_service.sender_owns_booking("CONV_ABC", {"patient_id": 8}, "APT10001") is False
    assert agent_service.sender_owns_booking("CONV_ABC", {}, "APT10002") is False


def test_mobile_app_chat_also_accepts_the_patient_the_app_selected(monkeypatch):
    monkeypatch.setattr(FakeConnection, "conversation", (MINE, 11, "MOBILE_APP"))
    assert agent_service.sender_owns_booking("MOB_x", {}, "APT10005") is True
    assert agent_service.sender_owns_booking("MOB_x", {}, "APT10002") is False


def test_lookup_error_means_not_owned(monkeypatch):
    def broken():
        raise OSError("database down")
    monkeypatch.setattr(agent_service.db_config, "get_db_connection", broken)
    assert agent_service.sender_owns_booking(WA, {}, "APT10001") is False


# --- through process_agent_message ---------------------------------------------------------

@pytest.fixture
def chat(monkeypatch):
    """Send one message as MINE; returns (reply, calls to the tools, state)."""
    calls = []
    details = {"booking_id": "X", "patient_name": "Secret Name"}
    monkeypatch.setattr(agent_service, "fetch_appointment_details_by_booking_id", lambda b: details)
    monkeypatch.setattr(agent_service, "format_single_appointment_card", lambda a: "CARD " + a["patient_name"])
    monkeypatch.setattr(agent_service, "log_message_to_db", lambda *a, **k: None)
    monkeypatch.setattr(agent_service, "log_agent_action", lambda *a, **k: None)
    monkeypatch.setattr(agent_service.state_manager, "save_conversation_state", lambda *a, **k: None)
    monkeypatch.setattr(agent_service.patient_id_service, "get_all_patients_by_phone", lambda *a, **k: [])
    for name in ("tool_cancel_appointment", "tool_reschedule_appointment"):
        monkeypatch.setattr(agent_service.tool_registry, name,
                            lambda *a, _n=name, **k: calls.append((_n, k.get("booking_id"))) or {"success": True, "data": {}})

    def route(**_):
        return {"intent": route.intent, "language": "ENGLISH", "confidence": 1.0}
    monkeypatch.setattr(agent_service.llm_intent_router, "route_patient_message_llm", route)
    monkeypatch.setattr(agent_service.llm_intent_router, "get_recent_conversation_history", lambda *a, **k: [])

    def send(text, intent="UNKNOWN", **entities):
        state = agent_service.state_manager.get_default_state()
        state["patient_identification_stage"] = "COMPLETED"
        state["patient_id"] = 7
        state["entities"].update(entities)
        state["intent"] = route.intent = intent
        monkeypatch.setattr(agent_service.state_manager, "get_conversation_state", lambda *a, **k: state)
        reply = agent_service.process_agent_message(WA, None, text)
        return reply["response"], calls, state
    return send


def test_show_typed_booking(chat):
    assert chat("APT10001")[0] == "CARD Secret Name"
    reply, _, state = chat("APT10002")
    assert "Could not find" in reply and "Secret" not in reply
    assert state["entities"]["booking_id"] is None


CANCEL = dict(intent="CANCEL_APPOINTMENT", reason="travelling")
MOVE = dict(intent="RESCHEDULE_APPOINTMENT", appointment_date="2027-01-04", appointment_time="10:00")


@pytest.mark.parametrize("extra,tool", [(CANCEL, "tool_cancel_appointment"), (MOVE, "tool_reschedule_appointment")])
def test_cancel_and_reschedule_typed_booking(chat, extra, tool):
    reply, calls, _ = chat("please go ahead with it", booking_id="APT10002", **extra)
    assert "Could not find" in reply and calls == []
    reply, calls, _ = chat("please go ahead with it", booking_id="APT10001", **extra)
    assert calls == [(tool, "APT10001")], reply


def test_typed_reschedule_button_for_someone_elses_booking(chat):
    reply, calls, state = chat("btn_reschedule_existing_2")
    assert "Unable to process" in reply and calls == []
    assert not state.get("modifying_booking_id")
