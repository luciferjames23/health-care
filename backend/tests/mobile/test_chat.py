"""Contract #20-21 with a fake process_agent_message and a fake state store.

The agent's offline helpers (intent rules, safety rules, spelling normaliser) are the real ones.
"""
import copy
import itertools
import re
from datetime import date
from pathlib import Path

import pytest

from mobile_api.services import chat_adapter, token_service

PHONE, STRANGER = "+919810009201", "+919810009999"
BASE = "/api/mobile/v1/chat"


class FakeAgent:
    """Logs messages like the real agent: typed text is logged, button taps are not."""

    def __init__(self, fake_db, states):
        self.db, self.states = fake_db, states
        self.calls = []
        self.answers = []
        self.on_call = None

    def process_agent_message(self, conversation_code, patient_code, message_text, language_override=None,
                              interactive_id=None, metadata=None):
        self.calls.append({"code": conversation_code, "patient_code": patient_code, "text": message_text,
                           "language": language_override, "button": interactive_id,
                           "state": copy.deepcopy(self.states.saved[conversation_code])})
        answer = self.answers.pop(0) if self.answers else {"response": "Hello!", "intent": "GREETING"}
        if isinstance(answer, Exception):
            raise answer
        if self.on_call:
            self.on_call(self.states.saved[conversation_code])
        if not interactive_id:
            self.db.log_message(conversation_code, "PATIENT", message_text)
        if isinstance(answer, dict) and answer.get("response"):
            self.db.log_message(conversation_code, "AI_AGENT", answer["response"])
            self.states.saved[conversation_code]["interactive_buttons"] = answer.get("interactive_buttons") or []
        return answer


class FakeStates:
    def __init__(self):
        self.saved = {}

    def get_default_state(self):
        return {"patient_id": None, "entities": {"patient_id": None, "booking_id": None}, "interactive_buttons": []}

    def get_conversation_state(self, code):
        return copy.deepcopy(self.saved.get(code) or self.get_default_state())

    def save_conversation_state(self, code, state):
        self.saved[code] = copy.deepcopy(state)


@pytest.fixture
def states(monkeypatch):
    fake = FakeStates()
    monkeypatch.setattr(chat_adapter, "_states", lambda: fake)
    return fake


@pytest.fixture
def agent(fake_db, states, monkeypatch):
    fake_db.add_patient(1, PHONE, first_name="Ravi")
    fake_db.add_patient(2, PHONE, first_name="Kavya", is_dependent=True, guardian_patient_id=1)
    fake_db.add_patient(3, "+919800000003", first_name="Arun", is_dependent=True, guardian_patient_id=1)
    fake_db.add_patient(50, STRANGER, first_name="Stranger")
    fake = FakeAgent(fake_db, states)
    monkeypatch.setattr(chat_adapter, "_agent", lambda: fake)
    return fake


@pytest.fixture
def chat(client, agent):
    headers = {"Authorization": f"Bearer {token_service.make_access_token(PHONE, 1)}"}

    def send(text=None, **body):
        return client.post(f"{BASE}/messages", headers=headers,
                           json={"patient_id": 1, **({"text": text} if text is not None else {}), **body})
    send.history = lambda **params: client.get(f"{BASE}/history", headers=headers, params={"patient_id": 1, **params})
    return send


def assert_error(response, status, code):
    assert (response.status_code, response.json()["error_code"]) == (status, code), response.text
    assert set(response.json()) == {"error_code", "message"}


def seen(chat, **params):
    return [(m["role"], m["text"]) for m in chat.history(**params).json()]


# ── conversation ──

def test_login_required(client, agent):
    assert_error(client.post(f"{BASE}/messages", json={"patient_id": 1, "text": "hi"}), 401, "UNAUTHORIZED")
    assert_error(client.get(f"{BASE}/history?patient_id=1"), 401, "UNAUTHORIZED")


def test_message_reaches_the_agent_and_is_converted(chat, agent, fake_db):
    agent.answers = [{"response": "Choose one", "intent": "HOSPITAL_INFORMATION", "interactive_type": "list",
                      "interactive_buttons": [{"id": "btn_map", "title": "Map", "description": "x"},
                                              {"id": "btn_visiting_hours", "title": "Visiting hours"}]}]
    r = chat("visiting hours", language="ta")
    assert r.status_code == 200, r.text
    assert r.json() == {"reply": {"text": "Choose one", "attachments": [],
                                  "quick_replies": [{"id": "btn_map", "title": "Map"},
                                                    {"id": "btn_visiting_hours", "title": "Visiting hours"}]},
                        "intent": "HOSPITAL_INFORMATION"}
    call, conversation = agent.calls[0], fake_db.conversations[0]
    assert re.fullmatch(r"APP_919810009201_1_\d+", call["code"]) and len(call["code"]) <= 50
    assert (call["patient_code"], call["language"], call["button"]) == ("PT00001", "TAMIL", None)
    assert (conversation["whatsapp_number"], conversation["patient_id"]) == (PHONE, 1)


def test_the_agent_reads_the_account_phone_from_the_code():
    from utils.phone_utils import extract_whatsapp_number
    assert extract_whatsapp_number(chat_adapter._code_prefix(PHONE, 12345678) + "1765790000") == "919810009201"


def test_conversation_is_reused_per_patient_and_closed_when_idle(chat, fake_db, monkeypatch):
    clock = itertools.count(1765790000)
    monkeypatch.setattr(chat_adapter.time, "time", lambda: next(clock))
    chat("hi")
    chat("hello")
    chat("hi", patient_id=2)
    assert [c["patient_id"] for c in fake_db.conversations] == [1, 2]
    fake_db.conversations[0]["idle"] = True
    chat("hi")
    assert [c["status"] for c in fake_db.conversations] == ["COMPLETED", "ACTIVE", "ACTIVE"]
    assert seen(chat)[0] == ("user", "hi") and len(seen(chat)) == 6  # history spans both conversations


def test_patient_is_pinned_on_every_turn(chat, agent, states):
    chat("hi", patient_id=2)
    code = agent.calls[0]["code"]
    states.saved[code].update(selected_patient_id=1, patient_id=1, dependent_patient_id=1)
    chat("hello", patient_id=2)
    state = agent.calls[1]["state"]
    assert (state["selected_patient_id"], state["patient_id"], state["entities"]["patient_id"],
            state["dependent_patient_id"], state["patient_identification_stage"]) == (2, 2, 2, None, "COMPLETED")


@pytest.mark.parametrize("patient_id", [50, 999])
def test_other_patients(chat, agent, patient_id):
    assert_error(chat("hi", patient_id=patient_id), 403, "FORBIDDEN_PATIENT")
    assert_error(chat.history(patient_id=patient_id), 403, "FORBIDDEN_PATIENT")
    assert agent.calls == []


def test_family_member_with_another_phone_is_refused(chat, agent):
    r = chat("hi", patient_id=3)
    assert_error(r, 409, "CHAT_FAILED")
    assert agent.calls == []


@pytest.mark.parametrize("body", [{}, {"text": "  "}, {"text": "x" * 1001}, {"text": "hi", "language": "fr"},
                                  {"quick_reply_id": "a b"}])
def test_bad_input(chat, agent, body):
    assert_error(chat(**body), 422, "VALIDATION_ERROR")
    assert agent.calls == []


# ── quick replies ──

def test_tap_keeps_the_button_id_and_is_saved_with_its_title(chat, agent):
    agent.answers = [{"response": "Menu", "intent": "GREETING",
                      "interactive_buttons": [{"id": "btn_my_appts", "title": "My Appointments"}]},
                     {"response": "None yet", "intent": "APPOINTMENT_STATUS"}]
    chat("hi")
    chat(quick_reply_id="btn_my_appts")
    assert (agent.calls[1]["button"], agent.calls[1]["text"]) == ("btn_my_appts", "My Appointments")
    assert seen(chat) == [("user", "hi"), ("assistant", "Menu"), ("user", "My Appointments"),
                          ("assistant", "None yet")]


def test_buttons_the_app_handles_itself_are_not_offered(chat, agent):
    ids = ["btn_my_bill", "btn_pay_bill", "btn_switch_patient", "btn_new_patient", "btn_change_profile",
           "btn_lang_ta", "btn_my_bill"]
    agent.answers = [{"response": "Menu", "intent": "GREETING",
                      "interactive_buttons": [{"id": i, "title": i} for i in ids] + [{"id": "x"}, "junk"]}]
    assert [q["id"] for q in chat("hi").json()["reply"]["quick_replies"]] == ["btn_my_bill"]


# ── booking, paying and people are handed to the app ──

@pytest.mark.parametrize("body,intent", [
    ({"text": "I want to book an appointment"}, "BOOK_APPOINTMENT"),
    ({"text": "book dr asha tomorrow 10am"}, "BOOK_APPOINTMENT"),
    ({"text": "book for my son"}, "BOOK_APPOINTMENT"),
    ({"quick_reply_id": "btn_book_appt"}, "BOOK_APPOINTMENT"),
    ({"quick_reply_id": "btn_confirm_booking"}, "BOOK_APPOINTMENT"),
    ({"text": "btn_pay_exec"}, "BILLING_AND_PAYMENTS"),
    ({"text": "pay now"}, "BILLING_AND_PAYMENTS"),
    ({"text": "Pay ₹800"}, "BILLING_AND_PAYMENTS"),
    ({"text": "google pay"}, "BILLING_AND_PAYMENTS"),
    ({"quick_reply_id": "btn_pay_desk"}, "BILLING_AND_PAYMENTS"),
    ({"quick_reply_id": "BTN_PAY_EXEC"}, "BILLING_AND_PAYMENTS"),
    ({"quick_reply_id": "PATIENT_PROFILE_SELECT:50"}, "PATIENT_PROFILE"),
    ({"quick_reply_id": "btn_select_pat_50"}, "PATIENT_PROFILE"),
    ({"text": "switch patient"}, "PATIENT_PROFILE"),
    ({"text": "change my phone number"}, "PATIENT_PROFILE"),
])
def test_handover_without_calling_the_agent(chat, agent, body, intent):
    r = chat(**body)
    assert (r.status_code, r.json()["intent"]) == (200, intent), r.text
    assert agent.calls == []
    assert [role for role, _ in seen(chat)] == ["user", "assistant"]


@pytest.mark.parametrize("text", ["show my payment history", "show my appointments", "cancel my appointment",
                                  "reschedule my appointment", "visiting hours", "show my bill",
                                  "what is the doctor schedule", "my appointment booking status"])
def test_normal_questions_reach_the_agent(chat, agent, text):
    assert chat(text).status_code == 200
    assert len(agent.calls) == 1


def test_payment_request_from_the_agent_is_replaced_and_forgotten(chat, agent, states):
    agent.answers = [{"response": "Pay ₹650 to confirm", "intent": "BOOK_APPOINTMENT",
                      "interactive_buttons": [{"id": "btn_pay_gpay", "title": "GPay"}]}]
    agent.on_call = lambda state: state.update(payment_id=9, confirmation_pending=True,
                                               conversation_state="PAYMENT_METHOD_REQUIRED")
    body = chat("dr asha tomorrow 10am").json()
    assert body["intent"] == "BOOK_APPOINTMENT" and body["reply"]["quick_replies"] == []
    assert "Pay ₹650" not in str(body)
    state = states.saved[agent.calls[0]["code"]]
    assert "payment_id" not in state and "confirmation_pending" not in state
    assert state["selected_patient_id"] == 1
    assert seen(chat) == [("user", "dr asha tomorrow 10am"), ("assistant", body["reply"]["text"])]


def test_reschedule_that_needs_a_payment_is_replaced(chat, agent):
    agent.answers = [{"response": "Pay the balance of ₹200", "intent": "RESCHEDULE_APPOINTMENT",
                      "interactive_buttons": [{"id": "btn_pay_upi", "title": "UPI"}]}]
    body = chat("reschedule my appointment").json()
    assert body["intent"] == "BILLING_AND_PAYMENTS" and "₹200" not in body["reply"]["text"]


def test_symptom_advice_is_kept_with_a_pointer_to_the_booking_screen(chat, agent):
    agent.answers = [{"response": "Please see General Medicine.", "intent": "BOOK_APPOINTMENT",
                      "interactive_buttons": [{"id": "btn_doc_10", "title": "Dr. Asha"}]}]
    body = chat("I have fever since 2 days").json()
    assert body["reply"]["text"].startswith("Please see General Medicine.\n\nTo book an appointment")
    assert body["reply"]["quick_replies"] == []


def test_answer_about_another_family_member_is_dropped(chat, agent, states):
    agent.answers = [{"response": "Patient profile: Ravi", "intent": "PATIENT_PROFILE"}]
    agent.on_call = lambda state: state.update(selected_patient_id=1, patient_id=1)
    body = chat("Dr. Ravi timings", patient_id=2).json()
    assert body["reply"]["text"].startswith("This chat is about Kavya.")
    assert states.saved[agent.calls[0]["code"]]["selected_patient_id"] == 2
    assert "Patient profile" not in str(seen(chat, patient_id=2))


def test_emergency_naming_a_family_member_still_gets_emergency_help(chat, agent):
    agent.answers = [{"response": "Patient profile: Ravi", "intent": "PATIENT_PROFILE"}, EMERGENCY]
    agent.on_call = lambda state: state.update(selected_patient_id=1)
    assert chat("Ravi can't breathe", patient_id=2).json()["reply"]["text"] == EMERGENCY["response"]


def test_identification_prompt_is_replaced(chat, agent):
    agent.answers = [{"response": "Are you a new patient?", "intent": "PATIENT_IDENTIFICATION"}]
    assert chat("hi").json()["intent"] == "PATIENT_PROFILE"


# ── safety ──

EMERGENCY = {"response": "🚨 Call 044 6666 9999 or 108 now.", "intent": "EMERGENCY_GUIDANCE",
             "interactive_buttons": [{"id": "btn_hosp_info", "title": "Info"}]}


def test_emergency_text_is_unchanged(chat, agent):
    agent.answers = [EMERGENCY]
    body = chat("I can't breathe").json()
    assert (body["reply"]["text"], body["intent"]) == (EMERGENCY["response"], "EMERGENCY_GUIDANCE")


def test_emergency_wins_over_booking(chat, agent):
    agent.answers = [{"response": "Which doctor?", "intent": "BOOK_APPOINTMENT"}, EMERGENCY]
    body = chat("severe chest pain, book appointment").json()
    assert body["reply"]["text"] == EMERGENCY["response"]
    assert agent.calls[1]["button"] == "btn_emergency"
    assert seen(chat) == [("user", "severe chest pain, book appointment"), ("assistant", EMERGENCY["response"])]


def test_medical_advice_warning_reaches_the_user(chat, agent):
    agent.answers = [{"response": "I cannot prescribe medicine.", "intent": "SYMPTOM_GUIDANCE"}]
    assert chat("book appointment, what medicine for fever").json()["reply"]["text"] == "I cannot prescribe medicine."


# ── typed booking ids ──

@pytest.mark.parametrize("body", [
    {"text": "cancel APT55555"}, {"text": "status of apt-55555"}, {"text": "cancel APT 55555"},
    {"text": "cancel 4321 please"}, {"quick_reply_id": "btn_exec_cancel_APT55555"},
    {"quick_reply_id": "btn_cancel_existing_4321"}, {"quick_reply_id": "btn_reschedule_existing_4321"},
])
def test_other_familys_booking_never_reaches_the_agent(chat, agent, fake_db, body):
    fake_db.book(10, date(2026, 12, 22), "09:00", patient_id=50, booking_id="APT55555")["id"] = 4321
    assert_error(chat(**body), 403, "FORBIDDEN_PATIENT")
    assert agent.calls == []


def test_own_booking_and_dates_are_allowed(chat, agent, fake_db):
    fake_db.book(10, date(2026, 12, 22), "09:00", patient_id=2, booking_id="APT11111")
    fake_db.book(10, date(2026, 12, 22), "09:30", patient_id=50, booking_id="APT2026")["id"] = 2026
    assert chat("reschedule APT11111 to 2026-12-29").status_code == 200
    assert chat("cancel APT00000").status_code == 200
    assert chat("my appointments in 2026").status_code == 200
    assert len(agent.calls) == 3


# ── errors, files, history ──

@pytest.mark.parametrize("answer", [RuntimeError("password=secret host=db"), None, {"response": ""}, {"intent": "X"}])
def test_agent_failure(chat, agent, answer):
    agent.answers = [answer if answer is not None else "not a dict"]
    r = chat("hi")
    assert_error(r, 502, "CHAT_FAILED")
    assert "secret" not in r.text and "108" in r.json()["message"]
    assert chat("hi").status_code == 200  # the conversation is not stuck


def test_files_are_not_attached(chat, agent):
    agent.answers = [{"response": "Document dispatched below", "intent": "PATIENT_DOCUMENTS",
                      "media_document": {"path": "C:/secret/summary.pdf", "filename": "summary.pdf"}}]
    r = chat("DS-12")
    assert r.json()["reply"]["attachments"] == []
    assert chat_adapter.FILES_NOTE in r.json()["reply"]["text"] and "C:/secret" not in r.text


def test_history_order_limit_and_scope(chat, fake_db):
    for text in ("one", "two", "three"):
        chat(text)
    chat("other patient", patient_id=2)
    fake_db.log_message(1, "SYSTEM", "State checkpoint")
    assert [t for role, t in seen(chat) if role == "user"] == ["one", "two", "three"]
    assert seen(chat, limit=2) == [("user", "three"), ("assistant", "Hello!")]
    assert_error(chat.history(limit=0), 422, "VALIDATION_ERROR")


def test_whatsapp_does_not_pick_up_app_conversations():
    source = (Path(__file__).parents[2] / "api" / "whatsapp_routes.py").read_text(encoding="utf-8")
    body = source.split("def get_or_create_whatsapp_session")[1].split("\ndef ")[0]
    assert "COALESCE(channel, '') <> 'MOBILE_APP'" in body
