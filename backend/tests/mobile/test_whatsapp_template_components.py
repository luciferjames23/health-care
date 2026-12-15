"""send_template_message(components=...): the OTP reaches Meta but never the logs."""
import pytest

from voice import whatsapp_client as wa

CODE = "483920"
COMPONENTS = [{"type": "body", "parameters": [{"type": "text", "text": CODE}]}]


class FakeResponse:
    def __init__(self, ok):
        self.ok = ok
        self.status_code = 200 if ok else 400
        self.text = "error"

    def json(self):
        if self.ok:
            return {"messages": [{"id": "wamid.1"}]}
        return {"error": {"code": 132000, "message": "Parameter mismatch"}}


class FakeSession:
    def __init__(self):
        self.ok = True
        self.error = None
        self.sent = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.sent.append(json)
        if self.error:
            raise self.error
        return FakeResponse(self.ok)


@pytest.fixture
def session(monkeypatch):
    fake = FakeSession()
    monkeypatch.setattr(wa, "is_mock_mode", lambda: False)
    monkeypatch.setattr(wa, "get_http_session", lambda: fake)
    monkeypatch.setattr(wa, "get_access_token", lambda: "test-token")
    monkeypatch.setattr(wa, "get_phone_number_id", lambda: "1")
    return fake


@pytest.fixture
def logged(monkeypatch):
    entries = []
    monkeypatch.setattr(wa, "log_outbound_simulation", lambda *args: entries.append(args))
    return entries


def test_components_are_sent(session, logged):
    result = wa.send_template_message("919810009201", "mobile_login_otp", components=COMPONENTS)
    assert result["success"] is True
    assert session.sent[0]["template"] == {
        "name": "mobile_login_otp", "language": {"code": "en"}, "components": COMPONENTS}


def test_default_payload_is_unchanged(session, logged):
    wa.send_template_message("919810009201")
    assert session.sent == [{
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": wa.clean_whatsapp_number("919810009201"),
        "type": "template",
        "template": {"name": "hospital_patient_welcome", "language": {"code": "en"}},
    }]


@pytest.mark.parametrize("case", ["rejected", "exception", "mock"])
def test_code_is_never_logged(session, logged, monkeypatch, capsys, case):
    if case == "rejected":
        session.ok = False
    elif case == "exception":
        session.error = RuntimeError("connection reset")
    else:
        monkeypatch.setattr(wa, "is_mock_mode", lambda: True)
    result = wa.send_template_message("919810009201", "mobile_login_otp", components=COMPONENTS)
    out = capsys.readouterr()
    assert result["success"] is (case == "mock")
    assert len(logged) == 1
    assert CODE not in repr(logged) + out.out + out.err
