"""A typed patient ID only works from a phone already on that patient's record.

Offline (no DB / network):  cd backend && python -m pytest tests -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent.agent_service as agent_service  # noqa: E402

MINE, OTHER = "919876543210", "919123456780"
WA = f"WA_{MINE}_1"


class FakeConnection:
    phones = (None, None, None)   # phone, whatsapp_number, guardian_phone of patient P1001
    app_phone = None              # number on a MOBILE_APP conversation
    updates = []

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        self.rows = []
        if sql.lstrip().startswith("UPDATE"):
            self.updates.append(sql)
        elif "FROM patients" in sql and "P1001" in params:
            self.rows = [(7, "P1001", "Secret", "Name", None, None) + self.phones]
        elif "channel = 'MOBILE_APP'" in sql and self.app_phone:
            self.rows = [(self.app_phone,)]

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def close(self):
        pass

    commit = rollback = close


@pytest.fixture
def send(monkeypatch):
    monkeypatch.setattr(agent_service.db_config, "get_db_connection", FakeConnection)
    monkeypatch.setattr(agent_service, "log_message_to_db", lambda *a, **k: None)
    monkeypatch.setattr(agent_service.state_manager, "save_conversation_state", lambda *a, **k: None)

    def _send(text, phones=(None, None, None), code=WA, app_phone=None):
        monkeypatch.setattr(FakeConnection, "phones", phones)
        monkeypatch.setattr(FakeConnection, "app_phone", app_phone)
        monkeypatch.setattr(FakeConnection, "updates", [])
        state = {"patient_identification_stage": "AWAITING_PATIENT_ID", "entities": {}}
        reply = agent_service.handle_unknown_patient_identification_flow(code, state, text, "ENGLISH")
        return reply, state, FakeConnection.updates
    return _send


@pytest.mark.parametrize("phones", [(MINE, None, None), (OTHER, "+91 98765 43210", None), (None, None, "9876543210")])
def test_phone_on_the_record_is_accepted_without_relinking(send, phones):
    reply, state, updates = send("P1001", phones)
    assert "Secret Name" in reply["response"] and state["patient_id"] == 7
    assert not any("UPDATE patients" in sql for sql in updates)


@pytest.mark.parametrize("phones", [(OTHER, OTHER, None), (None, None, None)])
def test_someone_elses_id_looks_like_an_unknown_id(send, phones):
    reply, state, updates = send("P1001", phones)
    unknown, _, _ = send("P9999")
    assert reply == unknown
    assert "patient_id" not in state and not updates


def test_web_chat_has_no_verified_phone(send):
    reply, state, updates = send("P1001", (MINE, MINE, None), code=f"WEB_{MINE}")
    assert "Secret" not in reply["response"] and "patient_id" not in state and not updates


@pytest.mark.parametrize("app_phone,accepted", [(MINE, True), (OTHER, False)])
def test_mobile_app_uses_the_signed_in_number(send, app_phone, accepted):
    _, state, _ = send("P1001", (MINE, None, None), code="MOB_x", app_phone=app_phone)
    assert (state.get("patient_id") == 7) is accepted
