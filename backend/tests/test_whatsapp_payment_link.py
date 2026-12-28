"""
Tests for sending a payment link over WhatsApp: the CTA URL payload, its text fallback and
the follow-up message. No request leaves the machine: the HTTP session and every sender
are replaced.

Run from backend/:  python -m pytest tests/test_whatsapp_payment_link.py -q
"""
from unittest.mock import MagicMock

import pytest

import api.whatsapp_routes as routes
import voice.whatsapp_client as wc

URL = "https://rzp.io/rzp/TEST123"
TO = "919876543210"


class FakeResponse:
    def __init__(self, ok=True, data=None, status_code=200):
        self.ok = ok
        self._data = data or {}
        self.status_code = status_code
        self.text = "{}"

    def json(self):
        return self._data


@pytest.fixture
def real_mode(monkeypatch):
    """Real Meta API mode with a fake HTTP session that records the payload."""
    session = MagicMock()
    session.post.return_value = FakeResponse(data={"messages": [{"id": "wamid.CTA1"}]})
    monkeypatch.setattr(wc, "is_mock_mode", lambda: False)
    monkeypatch.setattr(wc, "get_http_session", lambda: session)
    monkeypatch.setattr(wc, "get_api_url", lambda: "https://graph.example.invalid/v0")
    monkeypatch.setattr(wc, "get_phone_number_id", lambda: "PNID")
    monkeypatch.setattr(wc, "get_access_token", lambda: "token")
    monkeypatch.setattr(wc, "parse_and_log_meta_error", lambda res: None)
    monkeypatch.setattr(wc, "get_meta_error_message", lambda res: "meta error")
    text_sender = MagicMock()
    monkeypatch.setattr(wc, "send_text_message", text_sender)
    session.text_sender = text_sender
    return session


# ─── send_cta_url_message ─────────────────────────────────────────────────────

def test_cta_payload(real_mode):
    res = wc.send_cta_url_message(TO, "Please pay for your appointment.", "Pay ₹800", URL)

    assert res["success"] is True and res["message_id"] == "wamid.CTA1"
    payload = real_mode.post.call_args.kwargs["json"]
    assert payload["to"] == TO
    assert payload["type"] == "interactive"
    inter = payload["interactive"]
    assert inter["type"] == "cta_url"
    assert inter["body"] == {"text": "Please pay for your appointment."}
    assert inter["action"] == {"name": "cta_url", "parameters": {"display_text": "Pay ₹800", "url": URL}}


def test_cta_limits(real_mode):
    wc.send_cta_url_message(TO, "x" * 2000, "Pay the full amount due now please", URL)
    inter = real_mode.post.call_args.kwargs["json"]["interactive"]
    assert inter["action"]["parameters"]["display_text"] == "Pay the full amount "  # 20 chars
    assert len(inter["action"]["parameters"]["display_text"]) == 20
    assert len(inter["body"]["text"]) == 1024


def test_cta_failure_returns_false_without_fallback(real_mode):
    real_mode.post.return_value = FakeResponse(ok=False, status_code=400)
    res = wc.send_cta_url_message(TO, "body", "Pay", URL)
    assert res == {"success": False, "error": "meta error", "status_code": 400}
    real_mode.text_sender.assert_not_called()


def test_cta_exception_returns_false(real_mode):
    real_mode.post.side_effect = ConnectionError("down")
    res = wc.send_cta_url_message(TO, "body", "Pay", URL)
    assert res["success"] is False
    real_mode.text_sender.assert_not_called()


@pytest.mark.parametrize("bad_url", ["http://rzp.io/x", "", None, "javascript:alert(1)"])
def test_cta_rejects_non_https(real_mode, bad_url):
    assert wc.send_cta_url_message(TO, "body", "Pay", bad_url)["success"] is False
    real_mode.post.assert_not_called()


def test_cta_mock_mode_logs_simulation(monkeypatch):
    logged = []
    session = MagicMock()
    monkeypatch.setattr(wc, "is_mock_mode", lambda: True)
    monkeypatch.setattr(wc, "get_http_session", lambda: session)
    monkeypatch.setattr(wc, "log_outbound_simulation", lambda kind, to, payload: logged.append((kind, to, payload)))

    res = wc.send_cta_url_message(TO, "body", "Pay ₹800", URL)

    assert res["success"] is True and res["message_id"].startswith("wam.mock_cta_")
    assert logged and logged[0][0] == "cta_url" and logged[0][1] == TO
    assert logged[0][2]["interactive"]["action"]["parameters"]["url"] == URL
    session.post.assert_not_called()


# ─── whatsapp_routes dispatch ─────────────────────────────────────────────────

@pytest.fixture
def senders(monkeypatch):
    s = MagicMock()
    s.send_cta_url_message.return_value = {"success": True, "message_id": "wamid.CTA"}
    s.send_text_message.return_value = {"success": True, "message_id": "wamid.TEXT"}
    s.send_button_message.return_value = {"success": True, "message_id": "wamid.BTN"}
    for name in ("send_cta_url_message", "send_text_message", "send_button_message",
                 "send_registration_flow_message", "send_image_message", "send_document_message"):
        monkeypatch.setattr(routes.whatsapp_client, name, getattr(s, name))
    return s


FOLLOW_UP_BUTTONS = [{"id": "btn_pay_status", "title": "Check status"}, {"id": "btn_pay_cancel", "title": "Cancel"}]


def _agent_res(**link_extra):
    link = {"url": URL, "display_text": "Pay ₹800",
            "follow_up": {"text": "Not paid yet? Check status or cancel.", "buttons": FOLLOW_UP_BUTTONS}}
    link.update(link_extra)
    return {"response": "Your slot is not confirmed until payment is received.",
            "intent": "BOOK_APPOINTMENT", "payment_link": link}


def test_send_agent_response_cta_then_follow_up(senders):
    res = routes._send_agent_response(TO, _agent_res())

    assert res["message_id"] == "wamid.CTA"
    senders.send_cta_url_message.assert_called_once_with(
        TO, "Your slot is not confirmed until payment is received.", "Pay ₹800", URL)
    senders.send_button_message.assert_called_once_with(TO, "Not paid yet? Check status or cancel.", FOLLOW_UP_BUTTONS)
    senders.send_text_message.assert_not_called()


def test_send_agent_response_falls_back_to_text_link(senders):
    senders.send_cta_url_message.return_value = {"success": False, "error": "meta error"}

    res = routes._send_agent_response(TO, _agent_res())

    assert res["message_id"] == "wamid.TEXT"
    text = senders.send_text_message.call_args.args[1]
    assert URL in text and "Your slot is not confirmed" in text
    senders.send_button_message.assert_called_once()  # follow-up still sent


def test_follow_up_text_only_and_custom_body(senders):
    res = routes._send_agent_response(TO, _agent_res(body="Custom body", follow_up={"text": "We'll message you."}))
    assert res["message_id"] == "wamid.CTA"
    assert senders.send_cta_url_message.call_args.args[1] == "Custom body"
    senders.send_text_message.assert_called_once_with(TO, "We'll message you.")
    senders.send_button_message.assert_not_called()


def test_no_follow_up(senders):
    agent_res = _agent_res()
    del agent_res["payment_link"]["follow_up"]
    routes._send_agent_response(TO, agent_res)
    senders.send_button_message.assert_not_called()
    senders.send_text_message.assert_not_called()


def test_invalid_payment_link_falls_back_to_normal_reply(senders):
    agent_res = _agent_res(url="http://not-secure.example")
    agent_res["interactive_buttons"] = [{"id": "btn_main_menu", "title": "Main Menu"}]
    routes._send_agent_response(TO, agent_res)
    senders.send_cta_url_message.assert_not_called()
    senders.send_button_message.assert_called_once()
    assert senders.send_button_message.call_args.args[1] == agent_res["response"]


def test_send_agent_response_without_payment_link_unchanged(senders):
    routes._send_agent_response(TO, {"response": "Hello"})
    senders.send_text_message.assert_called_once_with(TO, "Hello")
    senders.send_cta_url_message.assert_not_called()


@pytest.fixture
def reply_env(monkeypatch, senders):
    """process_and_send_reply with the agent and bookkeeping stubbed out."""
    outbound = []
    monkeypatch.setattr(routes, "record_outbound_wamid", lambda s, w: outbound.append(w))
    monkeypatch.setattr(routes, "record_whatsapp_message_id", lambda s, m: None)
    flow = MagicMock()
    monkeypatch.setattr(routes.registration_flow_service, "send_registration_flow", flow)
    agent = MagicMock()
    monkeypatch.setattr(routes.agent_service, "process_agent_message", agent)
    return {"agent": agent, "outbound": outbound, "flow": flow, "senders": senders}


def test_process_and_send_reply_payment_link(reply_env):
    reply_env["agent"].return_value = _agent_res()

    out = routes.process_and_send_reply("WA_TEST", TO, None, "pay", button_id="btn_pay_exec")

    s = reply_env["senders"]
    assert out["payment_link"]["url"] == URL
    s.send_cta_url_message.assert_called_once()
    s.send_button_message.assert_called_once()  # the follow-up only
    s.send_text_message.assert_not_called()
    assert reply_env["outbound"] == ["wamid.CTA"]


def test_process_and_send_reply_payment_link_text_fallback(reply_env):
    reply_env["agent"].return_value = _agent_res()
    reply_env["senders"].send_cta_url_message.return_value = {"success": False, "error": "x"}

    routes.process_and_send_reply("WA_TEST", TO, None, "pay", button_id="btn_pay_exec")

    s = reply_env["senders"]
    assert URL in s.send_text_message.call_args.args[1]
    assert reply_env["outbound"] == ["wamid.TEXT"]


def test_process_and_send_reply_payment_link_skips_registration_flow(reply_env):
    agent_res = _agent_res()
    agent_res["registration_flow"] = True
    reply_env["agent"].return_value = agent_res
    routes.process_and_send_reply("WA_TEST", TO, None, "pay")
    reply_env["flow"].assert_not_called()


def test_process_and_send_reply_buttons_unchanged(reply_env):
    reply_env["agent"].return_value = {
        "response": "Choose", "intent": "BOOK_APPOINTMENT",
        "interactive_buttons": [{"id": "btn_a", "title": "A"}, {"id": "btn_b", "title": "B"}],
    }
    routes.process_and_send_reply("WA_TEST", TO, None, "menu")
    s = reply_env["senders"]
    s.send_cta_url_message.assert_not_called()
    s.send_button_message.assert_called_once()
    assert reply_env["outbound"] == ["wamid.BTN"]


def test_process_and_send_reply_text_unchanged(reply_env):
    reply_env["agent"].return_value = {"response": "Plain answer", "intent": "GENERAL"}
    routes.process_and_send_reply("WA_TEST", TO, None, "hi there")
    s = reply_env["senders"]
    s.send_text_message.assert_called_once_with(TO, "Plain answer")
    s.send_cta_url_message.assert_not_called()
