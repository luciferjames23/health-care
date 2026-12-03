"""
Tests for WhatsApp Flow (native form) patient registration.
Offline: DB, Meta API and the agent are replaced with fakes.
    cd backend && python -m pytest tests -q
"""
import json
import os
import sys

import pytest
from fastapi import BackgroundTasks

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import services.registration_flow_service as rfs  # noqa: E402
import whatsapp_flows.registration_flow as flow_def  # noqa: E402
from whatsapp_flows.manage_flows import generated_path  # noqa: E402
import api.whatsapp_routes as routes  # noqa: E402

SENDER = "919000012345"
VALID = {"full_name": "Jacky Kumar", "date_of_birth": "1990-05-17", "gender": "Male",
         "phone": "+91 90000 12345", "email": "Jacky@Example.com", "consent": True}


# ---------------------------------------------------------------------------
# Flow definition
# ---------------------------------------------------------------------------
def test_translations_complete_and_within_limits():
    flow_def.validate_translations()


@pytest.mark.parametrize("language", list(flow_def.LANGUAGE_CODES))
def test_flow_json_structure(language):
    flow = flow_def.build_registration_flow(language)
    screen = flow["screens"][0]
    assert screen["id"] == "REGISTRATION" and screen["terminal"] is True
    names = {c.get("name") for c in screen["layout"]["children"]}
    assert {"full_name", "date_of_birth", "gender", "phone", "email", "consent"} <= names
    footer = screen["layout"]["children"][-1]
    assert footer["type"] == "Footer" and footer["on-click-action"]["name"] == "complete"
    assert set(footer["on-click-action"]["payload"]) == {"full_name", "date_of_birth", "gender", "phone", "email", "consent"}


@pytest.mark.parametrize("language", list(flow_def.LANGUAGE_CODES))
def test_generated_files_match_template(language):
    """The committed Flow JSON must be regenerated after template/translation changes."""
    with open(generated_path(language), encoding="utf-8") as f:
        assert json.load(f) == flow_def.build_registration_flow(language), \
            "run: python whatsapp_flows/manage_flows.py generate"


# ---------------------------------------------------------------------------
# nfm_reply parsing
# ---------------------------------------------------------------------------
def test_parse_flow_reply_json_string():
    interactive = {"type": "nfm_reply", "nfm_reply": {"name": "flow", "response_json": json.dumps({"flow_token": "t", "a": 1})}}
    assert rfs.parse_flow_reply(interactive) == {"flow_token": "t", "a": 1}


@pytest.mark.parametrize("interactive", [
    {"type": "nfm_reply", "nfm_reply": {"response_json": "{not json"}},
    {"type": "nfm_reply", "nfm_reply": {"response_json": "[1, 2]"}},
    {"type": "button_reply", "button_reply": {"id": "x"}},
    None,
])
def test_parse_flow_reply_rejects_bad_input(interactive):
    assert rfs.parse_flow_reply(interactive) is None


# ---------------------------------------------------------------------------
# Server-side validation
# ---------------------------------------------------------------------------
def test_valid_submission():
    clean, errors = rfs.validate_registration_submission(VALID, SENDER)
    assert errors == []
    assert clean == {"first_name": "Jacky", "last_name": "Kumar", "full_name": "Jacky Kumar",
                     "date_of_birth": "1990-05-17", "gender": "Male", "phone": "+919000012345",
                     "email": "jacky@example.com"}


@pytest.mark.parametrize("field,value,error", [
    ("full_name", "J", "REG_FLOW_ERR_NAME"),
    ("full_name", "J4cky 123", "REG_FLOW_ERR_NAME"),
    ("full_name", "Jacky 😀", "REG_FLOW_ERR_NAME"),
    ("date_of_birth", "2099-01-01", "REG_FLOW_ERR_DOB_FUTURE"),
    ("date_of_birth", "1850-01-01", "REG_FLOW_ERR_DOB_INVALID"),
    ("date_of_birth", "", "REG_FLOW_ERR_DOB_INVALID"),
    ("gender", "Unknown", "REG_FLOW_ERR_GENDER"),
    ("phone", "12ab", "REG_FLOW_ERR_PHONE"),
    ("email", "not-an-email", "REG_FLOW_ERR_EMAIL"),
    ("consent", False, "REG_FLOW_ERR_CONSENT"),
    ("consent", None, "REG_FLOW_ERR_CONSENT"),
])
def test_invalid_fields(field, value, error):
    _, errors = rfs.validate_registration_submission({**VALID, field: value}, SENDER)
    assert errors == [error]


def test_optional_email_and_whatsapp_phone_fallback():
    clean, errors = rfs.validate_registration_submission({**VALID, "email": "", "phone": ""}, SENDER)
    assert errors == [] and clean["email"] is None and clean["phone"] == "+919000012345"


def test_indic_name_and_epoch_dob_and_string_consent():
    clean, errors = rfs.validate_registration_submission(
        {**VALID, "full_name": "ஜாக்கி குமார்", "date_of_birth": "642902400000", "consent": "true"}, SENDER)
    assert errors == [] and clean["first_name"] == "ஜாக்கி" and clean["date_of_birth"] == "1990-05-17"


# ---------------------------------------------------------------------------
# Token classification
# ---------------------------------------------------------------------------
def _row(**kw):
    base = {"whatsapp_number": rfs.normalize_phone(SENDER), "status": "PENDING", "is_expired": False, "language": "ENGLISH"}
    base.update(kw)
    return base


@pytest.mark.parametrize("row,expected", [
    (_row(), "OK"),
    (_row(status="CONSUMED"), "ALREADY_SUBMITTED"),
    (_row(is_expired=True), "EXPIRED"),
    (_row(status="REJECTED"), "EXPIRED"),
    (_row(whatsapp_number="919999999999"), "INVALID"),
    (None, "INVALID"),
])
def test_classify_token(row, expected):
    assert rfs.classify_token(row, SENDER) == expected


# ---------------------------------------------------------------------------
# Reply processing (orchestration) with fakes
# ---------------------------------------------------------------------------
@pytest.fixture
def env(monkeypatch):
    calls = {"sent_text": [], "flows": [], "registered": [], "delivered": [], "rejected": [], "chat_fallback": []}
    token_row = {"value": _row()}
    consume_ok = {"value": True}
    flow_ok = {"value": True}

    import agent.agent_service as agent_service
    import agent.state_manager as state_manager
    import voice.whatsapp_client as wc

    monkeypatch.setattr(rfs, "get_flow_token", lambda token: token_row["value"])
    monkeypatch.setattr(rfs, "consume_flow_token", lambda token, wamid: consume_ok["value"])
    monkeypatch.setattr(rfs, "reject_flow_token", lambda token, wamid: calls["rejected"].append(token) or True)
    monkeypatch.setattr(rfs, "_set_token_status", lambda *a, **k: None)
    monkeypatch.setattr(rfs, "send_registration_flow",
                        lambda to, conv, lang, **kw: calls["flows"].append((lang, kw)) or {"success": flow_ok["value"]})
    monkeypatch.setattr(state_manager, "get_conversation_state", lambda code: {"language": "ENGLISH", "entities": {}})
    monkeypatch.setattr(agent_service, "log_message_to_db", lambda *a, **k: None)

    def fake_confirm(code, state, lang):
        calls["registered"].append(dict(state["registration_fields"]))
        state["patient_id"] = 777
        return {"response": "Registered", "interactive_buttons": [{"id": "btn_main_menu", "title": "Menu"}]}
    monkeypatch.setattr(agent_service, "handle_registration_confirmation", fake_confirm)
    monkeypatch.setattr(agent_service, "start_new_patient_registration",
                        lambda code, state, lang, **kw: calls["chat_fallback"].append(kw) or {"response": "chat prompt"})
    monkeypatch.setattr(wc, "send_text_message", lambda to, text: calls["sent_text"].append(text) or {"success": True})
    deliver = lambda to, res: calls["delivered"].append(res)  # noqa: E731
    return calls, token_row, consume_ok, flow_ok, deliver


def _process(deliver, form):
    return rfs.process_registration_flow_reply("SESS", SENDER, "wamid.1", {**form, "flow_token": "reg_x"}, deliver)


def test_valid_reply_uses_existing_registration_completion(env):
    calls, _, _, _, deliver = env
    res = _process(deliver, VALID)
    assert res == {"status": "registered", "patient_id": 777}
    assert calls["registered"] == [{"first_name": "Jacky", "last_name": "Kumar", "date_of_birth": "1990-05-17",
                                    "gender": "Male", "phone": "+919000012345", "email": "jacky@example.com"}]
    assert calls["delivered"][0]["response"] == "Registered"


def test_double_submit_registers_once(env):
    calls, _, consume_ok, _, deliver = env
    consume_ok["value"] = False  # token already consumed by the first submission
    res = _process(deliver, VALID)
    assert res["status"] == "already_submitted" and calls["registered"] == []
    assert calls["sent_text"] == [rfs_text("REG_FLOW_ALREADY_SUBMITTED")]


def test_consumed_token_reports_already_submitted(env):
    calls, token_row, _, _, deliver = env
    token_row["value"] = _row(status="CONSUMED")
    assert _process(deliver, VALID)["status"] == "already_submitted"
    assert calls["registered"] == []


def test_invalid_reply_resends_form_with_errors(env):
    calls, _, _, _, deliver = env
    res = _process(deliver, {**VALID, "email": "bad", "consent": False})
    assert res["status"] == "invalid" and res["errors"] == ["REG_FLOW_ERR_EMAIL", "REG_FLOW_ERR_CONSENT"]
    assert calls["rejected"] == ["reg_x"] and calls["registered"] == []
    lang, kw = calls["flows"][0]
    assert kw["body_key"] == "REG_FLOW_INVALID" and rfs_text("REG_FLOW_ERR_EMAIL") in kw["body_kwargs"]["errors"]
    assert kw["prefill"]["full_name"] == "Jacky Kumar"


def test_expired_token_sends_fresh_form(env):
    calls, token_row, _, _, deliver = env
    token_row["value"] = _row(is_expired=True, language="TAMIL")
    assert _process(deliver, VALID)["status"] == "expired"
    assert calls["flows"] == [("TAMIL", {"body_key": "REG_FLOW_EXPIRED"})] and calls["registered"] == []


def test_form_unavailable_falls_back_to_chat(env):
    calls, token_row, _, flow_ok, deliver = env
    token_row["value"] = _row(is_expired=True)
    flow_ok["value"] = False
    _process(deliver, VALID)
    assert calls["chat_fallback"] == [{"offer_form": False}]
    assert calls["delivered"] == [{"response": "chat prompt"}]


def rfs_text(key, lang="ENGLISH"):
    import agent.language_service as language_service
    return language_service.translate_response(key, lang)


# ---------------------------------------------------------------------------
# Sending decisions & webhook routing
# ---------------------------------------------------------------------------
def test_flow_disabled_in_chat_mode(monkeypatch):
    monkeypatch.setenv("REGISTRATION_MODE", "chat")
    monkeypatch.setenv("WHATSAPP_FLOW_ID_REGISTRATION_EN", "123")
    assert rfs.send_registration_flow(SENDER, "SESS", "ENGLISH") == {"success": False, "reason": "FLOW_DISABLED"}


def test_flow_disabled_without_language_flow_id(monkeypatch):
    monkeypatch.setenv("REGISTRATION_MODE", "flow")
    monkeypatch.delenv("WHATSAPP_FLOW_ID_REGISTRATION_TA", raising=False)
    assert rfs.is_flow_registration_enabled("TAMIL") is False


def test_webhook_routes_nfm_reply_to_background_task(monkeypatch, tmp_path):
    monkeypatch.setattr(routes, "claim_inbound_wamid", lambda m: True)
    monkeypatch.setattr(routes, "get_or_create_whatsapp_session", lambda n: "SESS")
    monkeypatch.setattr(routes, "backend_dir", str(tmp_path))
    payload = {"entry": [{"changes": [{"value": {"messages": [{
        "from": SENDER, "id": "wamid.flow1", "type": "interactive",
        "interactive": {"type": "nfm_reply", "nfm_reply": {"name": "flow", "response_json": json.dumps({"flow_token": "reg_x"})}}}]}}]}]}
    tasks = BackgroundTasks()
    res = routes.handle_whatsapp_webhook(payload, tasks)
    assert res["detail"] == "Flow response queued"
    assert tasks.tasks[1].func is routes.process_registration_flow_reply
    assert tasks.tasks[1].args == ("SESS", SENDER, "wamid.flow1", {"flow_token": "reg_x"})


@pytest.mark.parametrize("flow_success", [True, False])
def test_reply_sender_sends_form_or_logged_chat_fallback(monkeypatch, flow_success):
    sent, fallbacks, flow_calls = [], [], []
    import voice.whatsapp_client as wc
    monkeypatch.setattr(routes.agent_service, "process_agent_message",
                        lambda **kw: {"response": "Welcome! Please register using the form.", "intent": "PATIENT_REGISTRATION",
                                      "language": "TAMIL", "interactive_buttons": [],
                                      "registration_flow": {"body_key": "REG_FLOW_WELCOME_BODY", "body_prefix": None}})
    monkeypatch.setattr(routes.registration_flow_service, "send_registration_flow",
                        lambda *a, **k: flow_calls.append((a, k)) or {"success": flow_success, "message_id": "wamid.f",
                                                                     "reason": None if flow_success else "SEND_ERROR"})
    monkeypatch.setattr(routes.registration_flow_service, "fallback_to_chat_registration",
                        lambda session, lang, reason: fallbacks.append((session, lang, reason)) or
                        {"response": "May I have your full name?", "language": lang, "interactive_buttons": [], "registration_flow": False})
    monkeypatch.setattr(wc, "send_text_message", lambda to, text: sent.append(text) or {"success": True, "message_id": "m"})
    monkeypatch.setattr(routes, "record_whatsapp_message_id", lambda *a: None)
    monkeypatch.setattr(routes, "record_outbound_wamid", lambda *a: None)
    routes.process_and_send_reply("SESS", SENDER, "wamid.in", "First-time Patient", "btn_first_time")
    assert flow_calls[0][1]["body_key"] == "REG_FLOW_WELCOME_BODY" and flow_calls[0][0][2] == "TAMIL"
    if flow_success:
        assert sent == [] and fallbacks == []
    else:
        assert fallbacks and fallbacks[0][:2] == ("SESS", "TAMIL") and "SEND_ERROR" in fallbacks[0][2]
        assert sent == ["May I have your full name?"]  # chat prompt, never the form text


# ---------------------------------------------------------------------------
# Entry routing: every registration entry goes through start_new_patient_registration
# ---------------------------------------------------------------------------
@pytest.fixture
def router(monkeypatch):
    import agent.agent_service as agent_service
    started, already = [], []
    monkeypatch.setenv("REGISTRATION_MODE", "flow")
    monkeypatch.setattr(agent_service.registration_flow_service, "flow_available", lambda conv, lang: True)
    monkeypatch.setattr(agent_service, "start_new_patient_registration",
                        lambda conv, state, lang, **kw: started.append(kw.get("body_key")) or {"registration_flow": kw})
    monkeypatch.setattr(agent_service, "already_registered_response",
                        lambda conv, state, lang: already.append(lang) or {"response": "already"})

    def route(text, btn=None, interactive=None, registered=False, state=None, conv="WA_919000012345_1"):
        return agent_service.route_registration_entry(conv, state or {}, text, btn, interactive, "ENGLISH", registered)
    return route, started, already


@pytest.mark.parametrize("text", [
    "Hi", "New patient", "I am a first time visitor", "I want to register", "new here",
    "I have not visited before", "நான் புதிய நோயாளி", "मैं नया मरीज़ हूँ, रजिस्टर करना है", "hello there",
])
def test_unknown_number_gets_welcome_form(router, text):
    route, started, _ = router
    assert isinstance(route(text), dict) and started == ["REG_FLOW_WELCOME_BODY"]


@pytest.mark.parametrize("text,btn", [("I want to book an appointment", None), ("I have fever", None),
                                      ("Book Appointment", "btn_book_appt")])
def test_unknown_number_record_features_gated_with_form(router, text, btn):
    route, started, _ = router
    route(text, btn=btn, interactive=btn)
    assert started == ["REG_FLOW_GATE_BODY"]


@pytest.mark.parametrize("text,btn", [("What are the hospital timings?", None), ("which departments do you have", None),
                                      ("talk to staff", None), ("Hospital Information", "btn_hosp_info")])
def test_unknown_number_general_questions_pass_through(router, text, btn):
    route, started, _ = router
    assert route(text, btn=btn, interactive=btn) == "PASSTHROUGH" and started == []


@pytest.mark.parametrize("text,btn", [("Existing patient", None), ("I am already registered", None),
                                      ("Existing Patient", "btn_existing_patient"), ("தமிழ்", "btn_lang_ta")])
def test_unknown_number_identification_and_language_keep_existing_routing(router, text, btn):
    route, started, _ = router
    assert route(text, btn=btn, interactive=btn) is None and started == []


def test_chat_fallback_in_progress_is_not_interrupted(router):
    route, started, _ = router
    state = {"registration_chat_fallback": True, "patient_identification_stage": "REGISTRATION"}
    assert route("Jacky Kumar", state=state) is None and started == []


@pytest.mark.parametrize("text,btn,interactive", [("New patient", "btn_new_patient", None),
                                                  ("I want to register", None, None),
                                                  ("First-time Patient", "btn_first_time", "btn_first_time")])
def test_registered_number_is_told_already_registered(router, text, btn, interactive):
    route, started, already = router
    assert route(text, btn=btn, interactive=interactive, registered=True) == {"response": "already"}
    assert started == [] and already == ["ENGLISH"]


def test_registered_family_member_button_keeps_existing_path(router):
    route, started, already = router
    assert route("New Patient", btn="btn_new_patient", interactive="btn_new_patient", registered=True) is None
    assert started == [] and already == []


def test_router_inactive_in_chat_mode_and_web_channel(router, monkeypatch):
    route, started, _ = router
    assert route("Hi", conv="WEB_123") is None
    monkeypatch.setenv("REGISTRATION_MODE", "chat")
    assert route("Hi") is None and started == []


# ---------------------------------------------------------------------------
# Stale registration state (profile list repeating for a registered number)
# ---------------------------------------------------------------------------
def test_clear_stale_registration_state_releases_conversation():
    import agent.agent_service as agent_service
    state = {"patient_identification_stage": "AWAITING_PATIENT_TYPE", "intent": "PATIENT_REGISTRATION",
             "registration_stage": "REGISTRATION", "active_workflow": "REGISTRATION",
             "conversation_state": "REGISTER_NEW_PATIENT", "reg_confirmation_pending": True,
             "registration_chat_fallback": True, "selected_patient_id": 7}
    agent_service.clear_stale_registration_state(state)
    assert state["patient_identification_stage"] is None and state["intent"] == "GREETING"
    assert state["registration_stage"] is None and state["active_workflow"] is None
    assert state["conversation_state"] == "ACTIVE" and state["reg_confirmation_pending"] is False
    assert state["selected_patient_id"] == 7  # unrelated context is kept


def test_clear_stale_registration_state_keeps_unrelated_intent():
    import agent.agent_service as agent_service
    state = {"intent": "BOOK_APPOINTMENT", "active_workflow": "FEEDBACK", "conversation_state": "DOCTOR_SELECTION_REQUIRED"}
    agent_service.clear_stale_registration_state(state)
    assert state["intent"] == "BOOK_APPOINTMENT" and state["active_workflow"] == "FEEDBACK"
    assert state["conversation_state"] == "DOCTOR_SELECTION_REQUIRED"
