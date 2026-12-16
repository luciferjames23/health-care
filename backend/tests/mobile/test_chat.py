"""Contract #20-21 with a fake process_agent_message and a fake state store.

The agent's offline helpers (intent rules, safety rules, spelling normaliser) are the real ones.
"""
import copy
import itertools
import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import get_args

import pytest
from pydantic import TypeAdapter

from fakes import connect_appointment_service
from mobile_api.schemas import ChatCardOut
from mobile_api.services import chat_adapter, chat_booking, chat_files, chat_routing, chat_texts, token_service
from mobile_api.services.chat_flow import Answer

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


def seeded_terms(departments):
    """The words of migration 057, for the departments that exist."""
    sql = (Path(__file__).parents[2] / "migrations" / "057_symptom_department_map.sql").read_text(encoding="utf-8")
    rows = re.findall(r"\((NULL|'[^']+'), '(\w\w)', '([^']+)', (\d+)\)", sql)
    assert len(rows) > 300
    return [{"term": term, "priority": int(priority), "is_emergency": name == "NULL", "department": name.strip("'"),
             "department_id": departments.get(name.strip("'"))}
            for name, _, term, priority in rows if name == "NULL" or name.strip("'") in departments]


@pytest.fixture
def agent(fake_db, states, monkeypatch):
    fake_db.add_patient(1, PHONE, first_name="Ravi")
    fake_db.add_patient(2, PHONE, first_name="Kavya", is_dependent=True, guardian_patient_id=1)
    fake_db.add_patient(3, "+919800000003", first_name="Arun", is_dependent=True, guardian_patient_id=1)
    fake_db.add_patient(50, STRANGER, first_name="Stranger")
    fake_db.add_department(1, "General Medicine")
    fake_db.add_department(2, "Cardiology")
    fake_db.add_doctor(10, "Dr. Asha Rao", 1)
    fake_db.add_doctor(11, "Dr. K Moorthy", 1)
    fake_db.add_doctor(12, "Dr. Sanjay Rao", 2)
    fake_db.add_doctor(13, "Dr. Gone Away", 2, status="INACTIVE")
    fake_db.add_department(3, "Pediatrics")
    fake_db.add_doctor(14, "Dr. Small", 3)
    fake_db.add_department(4, "Neurology")
    fake_db.add_department(5, "Oncology", status="Active")  # not bookable, like on the server
    fake_db.add_doctor(15, "Dr. Onco", 5)
    for doctor_id in range(10, 16):
        for day in ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"):
            fake_db.add_shift(doctor_id, day, "00:00", "23:30")
    fake_db.terms = seeded_terms({d["name"]: d["id"] for d in fake_db.departments})
    chat_booking.doctor_service.cache_service.invalidate_cache("mobile_dates_")
    monkeypatch.setattr(chat_routing, "_call_llm", lambda *a: None)
    fake = FakeAgent(fake_db, states)
    monkeypatch.setattr(chat_adapter, "_agent", lambda: fake)
    return fake


@pytest.fixture
def chat(client, agent):
    headers = {"Authorization": f"Bearer {token_service.make_access_token(PHONE, 1)}"}

    def send(text=None, **body):
        return client.post(f"{BASE}/messages", headers=headers,
                           json={"patient_id": 1, **({"text": text} if text is not None else {}), **body})
    send.headers = headers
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
    assert r.json() == {"reply": {"text": "Choose one", "attachments": [], "cards": [],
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
                                  {"quick_reply_id": "a b"}, {"action": {"type": "Select"}},
                                  {"text": "hi", "action": {"type": "select_doctor"}},
                                  {"action": {"type": "select_doctor", "payload": {"doctor_id": 0}}},
                                  {"action": {"type": "select_doctor", "payload": {"patient_id": 50}}}])
def test_bad_input(chat, agent, body):
    assert_error(chat(**body), 422, "VALIDATION_ERROR")
    assert agent.calls == []


# ── quick replies ──

def test_tap_keeps_the_button_id_and_is_saved_with_its_title(chat, agent):
    agent.answers = [{"response": "Menu", "intent": "GREETING",
                      "interactive_buttons": [{"id": "btn_my_bill", "title": "My Bill"}]},
                     {"response": "None yet", "intent": "BILLING"}]
    chat("hi")
    chat(quick_reply_id="btn_my_bill")
    assert (agent.calls[1]["button"], agent.calls[1]["text"]) == ("btn_my_bill", "My Bill")
    assert seen(chat) == [("user", "hi"), ("assistant", "Menu"), ("user", "My Bill"),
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


@pytest.mark.parametrize("text", ["show my payment history", "what should I bring to my appointment",
                                  "lab report status", "cancellation fee", "visiting hours", "show my bill",
                                  "what is the doctor schedule"])
def test_normal_questions_reach_the_agent(chat, agent, text):
    assert chat(text).status_code == 200
    assert len(agent.calls) == 1


def test_payment_request_from_the_agent_is_replaced_and_forgotten(chat, agent, states):
    agent.answers = [{"response": "Pay ₹650 to confirm", "intent": "BOOK_APPOINTMENT",
                      "interactive_buttons": [{"id": "btn_pay_gpay", "title": "GPay"}]}]
    agent.on_call = lambda state: state.update(payment_id=9, confirmation_pending=True,
                                               conversation_state="PAYMENT_METHOD_REQUIRED")
    body = chat("dr asha tomorrow 10am").json()
    assert body["intent"] == "BOOK_APPOINTMENT" and "btn_pay" not in str(body)
    assert "Pay ₹650" not in str(body)
    state = states.saved[agent.calls[0]["code"]]
    assert "payment_id" not in state and "confirmation_pending" not in state
    assert state["selected_patient_id"] == 1
    assert seen(chat) == [("user", "dr asha tomorrow 10am"), ("assistant", body["reply"]["text"])]


def test_reschedule_that_needs_a_payment_is_replaced(chat, agent):
    agent.answers = [{"response": "Pay the balance of ₹200", "intent": "RESCHEDULE_APPOINTMENT",
                      "interactive_buttons": [{"id": "btn_pay_upi", "title": "UPI"}]}]
    body = chat("can I come later").json()
    assert len(agent.calls) == 1
    assert body["intent"] == "RESCHEDULE_APPOINTMENT" and "₹200" not in body["reply"]["text"]


def test_doctors_offered_by_the_agent_become_a_card(chat, agent):
    agent.answers = [{"response": "Please see General Medicine.", "intent": "BOOK_APPOINTMENT",
                      "interactive_buttons": [{"id": "btn_doc_10", "title": "Dr. Asha"}]}]
    body = chat("something odd since 2 days").json()
    assert body["reply"]["text"] == "Please see General Medicine." and body["reply"]["quick_replies"] == []
    [card] = body["reply"]["cards"]
    assert (card["type"], [d["id"] for d in card["doctors"]]) == ("doctor_list", [10])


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


def is_call_card(cards):
    """Nothing to choose, only the emergency number."""
    return [(c["type"], c.get("emergency"), [link["kind"] for link in c["links"]]) for c in cards] == [
        ("contact", True, ["call"])]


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
    assert agent.calls == []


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
    assert chat_texts.FILES in r.json()["reply"]["text"] and "C:/secret" not in r.text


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


# ── choosing a doctor ──

DOCTORS = {"response": "For *fever*, see *General Medicine*.\nWhich doctor would you like to consult?",
           "intent": "BOOK_APPOINTMENT", "interactive_buttons": [{"id": "btn_doc_10", "title": "Dr. Asha Rao"}]}


def titles(response):
    return [q["title"] for q in response.json()["reply"]["quick_replies"]]


def picker(response):
    [card] = cards(response)
    assert card["type"] == "slot_picker", card
    return card


def cards(response):
    return response.json()["reply"]["cards"]


def doctor_ids(response):
    return [d["id"] for card in cards(response) for d in card["doctors"]]


def departments(response):
    return [q["title"] for q in response.json()["reply"]["quick_replies"] if q["id"].startswith("btn_dept_")]


@pytest.mark.parametrize("body", [{"text": "Moorthy"}, {"text": "dr moorthy please"}, {"text": "K. Moorthy"},
                                  {"quick_reply_id": "btn_doc_11"}])
def test_doctor_chosen_after_symptoms_shows_the_free_dates(chat, agent, body):
    agent.answers = [DOCTORS]
    chat("I have fever")
    r = chat(**body)
    assert picker(r)["doctor_id"] == 11
    assert "Dr. K Moorthy" in r.json()["reply"]["text"]
    assert agent.calls == []
    assert "Book tab" not in r.text


def test_another_doctor_can_be_chosen_afterwards(chat, agent):
    agent.answers = [DOCTORS]
    chat("I have fever")
    chat("Moorthy")
    assert picker(chat("Asha"))["doctor_id"] == 10


def test_doctor_name_after_the_booking_handover(chat, agent, fake_db):
    chat("book appointment")
    assert "Fever" in titles(chat("Moorthy"))  # no reason was given yet, so it is asked
    assert fake_db.flows[1]["data"]["doctor_id"] == 11
    assert agent.calls == []


def select(response, doctor_id):
    card = cards(response)[0]
    return {"type": "select_doctor", "flow_id": card["flow_id"], "version": card["version"],
            "payload": {"doctor_id": doctor_id}}


def test_two_doctors_with_the_same_name(chat, agent):
    chat("book appointment")
    r = chat("Rao")
    assert doctor_ids(r) == [10, 12]
    assert "Fever" in titles(chat(action=select(r, 12)))
    assert seen(chat)[-2] == ("user", "Dr. Sanjay Rao")


def test_booking_text_with_a_doctor(chat, agent, service):
    assert "Fever" in titles(chat("book dr moorthy tomorrow 10am"))
    r = chat(quick_reply_id="bk_reason_3")  # date and time are known, so insurance is next
    assert titles(r) == ["Insured", "Self-pay", "Not sure"]


@pytest.mark.parametrize("text", ["Dr. Moorthy timings", "not Moorthy", "yes", "Gone", "hospital timings"])
def test_other_answers_go_to_the_agent_with_its_state(chat, agent, text):
    agent.answers = [DOCTORS]
    agent.answers = [{"response": "Hello", "intent": "GREETING"}]
    agent.on_call = lambda state: state.update(conversation_state="DOCTOR_SELECTION_REQUIRED")
    chat("something odd")
    chat(text)
    assert agent.calls[1]["text"] == text
    assert agent.calls[1]["state"]["conversation_state"] == "DOCTOR_SELECTION_REQUIRED"


def test_a_bare_name_is_a_doctor_only_after_the_question(chat, agent):
    chat("Moorthy")
    assert len(agent.calls) == 1
    chat("I have fever")
    chat("hospital timings")  # a question in between does not end the booking
    assert picker(chat("Moorthy"))["doctor_id"] == 11
    assert len(agent.calls) == 2


def test_a_booking_waiting_for_confirmation_is_forgotten(chat, agent, states):
    agent.answers = [DOCTORS]
    agent.on_call = lambda state: state.update(confirmation_pending=True)
    chat("something odd")
    assert "confirmation_pending" not in states.saved[agent.calls[0]["code"]]


def test_inactive_doctor(chat, agent):
    r = chat(quick_reply_id="btn_doc_13")
    assert "General Medicine" in departments(r)


# ── my appointments, rescheduling and cancelling ──

LATER = date.today() + timedelta(days=20)


@pytest.fixture
def mine(fake_db, agent, service):
    """Ravi: two upcoming appointments, a completed and a cancelled one. Kavya: one. And one of somebody else."""
    fake_db.book(12, LATER + timedelta(days=2), "12:00", patient_id=1, booking_id="APT12222", status="BOOKED")
    fake_db.book(11, LATER, "09:00", patient_id=1, booking_id="APT11111", reason="Fever").update(
        id=77, insurance_status="SELF_PAY")
    fake_db.book(12, LATER + timedelta(days=1), "11:00", patient_id=2, booking_id="APT22222")
    fake_db.book(10, date(2020, 1, 1), "09:00", patient_id=1, booking_id="APT33333", status="COMPLETED")
    fake_db.book(10, LATER, "15:00", patient_id=1, booking_id="APT44444", status="CANCELLED")
    fake_db.book(10, LATER, "09:30", patient_id=50, booking_id="APT55555")["id"] = 4321
    return fake_db


def text_of(response):
    return response.json()["reply"]["text"]


def table(response):
    [card] = cards(response)
    assert card["type"] == "appointment_table", card
    return card


def ids(response):
    return [a["booking_id"] for a in table(response)["appointments"]]


def actions(response):
    """(the appointment on the card, its buttons)"""
    [card] = cards(response)
    assert card["type"] == "appointment_actions", card
    return card["appointment"]["booking_id"], [b["type"] for b in card["buttons"]]


def asks_to_cancel(response):
    booking_id, buttons = actions(response)
    return booking_id if buttons == ["confirm_cancel", "keep"] else None


OPTIONS = ["change_time", "change_doctor", "cancel"]


def open_statuses(db, patient_id=1):
    return sorted(a["booking_id"] for a in db.appointments
                  if a["patient_id"] == patient_id and a["status"] in ("CONFIRMED", "BOOKED"))


def ask_time(chat, booking_id="APT11111"):
    r = chat(f"reschedule {booking_id}")
    assert actions(r) == (booking_id, OPTIONS)
    return chat(action=tap(r, "change_time"))


def to_new_time(chat, at="10:00"):
    day, r = choose_slot(chat, ask_time(chat), position=4, at=at)
    assert (cards(r)[0]["type"], cards(r)[0]["mode"]) == ("confirm_booking", "reschedule")
    return day, r


def to_new_doctor(chat, other_department=False):
    """Dr. K Moorthy (General Medicine) -> Dr. Asha Rao there, or Dr. Sanjay Rao in Cardiology."""
    r = chat(action=tap(chat("reschedule APT11111"), "change_doctor"))
    assert titles(r) == ["Same department", "Different department"]
    r = chat(quick_reply_id="ma_other" if other_department else "ma_same")
    if other_department:
        assert "General Medicine" not in titles(r) and "Cardiology" in titles(r)
        r = chat("cardiology")
    assert doctor_ids(r) == ([12] if other_department else [10])  # not the doctor the patient has now
    return choose_slot(chat, chat(action=select(r, 12 if other_department else 10)), position=4)


@pytest.mark.parametrize("body", [
    {"text": "show my appointments"}, {"text": "my booking"}, {"text": "when is my next appointment"}, {"text": "मेरी अपॉइंटमेंट दिखाओ"},
    {"quick_reply_id": "btn_my_appts"}, {"quick_reply_id": "btn_appt_details"}])
def test_the_default_list_shows_only_upcoming_appointments(chat, agent, mine, body):
    r = chat(**body)
    assert text_of(r) == "For whom?" and cards(r) == []
    assert titles(r) == ["Ravi Patient (Self)", "Kavya Patient (Family member)", "Arun Patient (Family member)"]
    r = chat(quick_reply_id="ma_patient_1")
    card = table(r)
    assert ids(r) == ["APT11111", "APT12222"]  # the soonest first
    assert (card["patient_name"], card["title"]) == ("Ravi Patient", "Upcoming appointments")
    assert list(card["columns"].values()) == ["Date and time", "Doctor", "Department", "Status", "Booking ID"]
    assert [a["status_label"] for a in card["appointments"]] == ["Confirmed", "Pending"]
    assert [[b["title"] for b in a["buttons"]] for a in card["appointments"]] == [["Reschedule", "Cancel"]] * 2
    assert titles(r) == ["Past visits", "Cancelled", "Another patient", "Main Menu"]
    assert agent.calls == [] and "APT55555" not in r.text


def test_past_and_cancelled_only_on_request(chat, agent, mine):
    chat("my appointments")
    chat(quick_reply_id="ma_patient_1")
    for body, booking_id, title, label in (
            ({"quick_reply_id": "ma_past"}, "APT33333", "Past visits", "Completed"),
            ({"quick_reply_id": "ma_cancelled"}, "APT44444", "Cancelled", "Cancelled"),
            ({"text": "show my past appointments"}, "APT33333", "Past visits", "Completed"),
            ({"text": "my cancelled appointments"}, "APT44444", "Cancelled", "Cancelled")):
        r = chat(**body)
        [row] = table(r)["appointments"]
        assert (row["booking_id"], table(r)["title"], row["status_label"], row["buttons"]) == (booking_id, title, label, [])
    assert agent.calls == []


def test_for_whom_is_asked_once_for_the_list(chat, agent, mine, family):
    chat("my appointments")
    assert ids(chat("Kavya")) == ["APT22222"]
    assert "no past visits" in text_of(chat(quick_reply_id="ma_past"))
    r = chat(quick_reply_id="btn_my_appts")
    assert (ids(r), table(r)["patient_name"]) == (["APT22222"], "Kavya Patient")
    assert ids(chat("show my daughter's appointments")) == ["APT22222"]
    assert text_of(chat(quick_reply_id="ma_whom")) == "For whom?"
    assert "APT22222" not in ids(chat(quick_reply_id="ma_patient_1"))
    assert_error(chat(quick_reply_id="ma_patient_50"), 403, "FORBIDDEN_PATIENT")


def test_one_patient_is_not_asked_for_whom(chat, agent, mine):
    for patient in mine.patients[1:3]:
        patient["status"] = "INACTIVE"
    r = chat("my appointments")
    assert table(r)["patient_name"] == "Ravi Patient" and titles(r) == ["Past visits", "Cancelled", "Main Menu"]


def test_no_appointments(chat, agent, fake_db):
    chat("my appointments")
    r = chat(quick_reply_id="ma_patient_1")
    assert "no upcoming" in text_of(r) and cards(r) == [] and titles(r)[0] == "Book an appointment"
    for text in ("cancel my appointment", "reschedule my appointment"):
        r = chat(text)
        assert "cannot be changed" in text_of(r) and cards(r) == [] and titles(r)[0] == "Book an appointment"
    assert agent.calls == []


# ── the cards reach the app, also from the history ──

# One example of every card type, shared with the app's tests, which draw each of them.
APP_CARDS = json.loads((Path(__file__).parents[3] / "mobile" / "src" / "testUtils" / "chatCards.json")
                       .read_text(encoding="utf-8"))


def test_the_app_can_draw_every_card_type():
    """Fails when a type is added here only. Then add an example, and the app's tests ask for the drawing."""
    types = {model.model_fields["type"].annotation.__args__[0] for model in get_args(get_args(ChatCardOut)[0])}
    assert types == set(APP_CARDS)


@pytest.mark.parametrize("card_type", APP_CARDS)
def test_the_examples_have_the_fields_of_the_api(card_type):
    example = {"type": card_type, **APP_CARDS[card_type]}
    assert TypeAdapter(ChatCardOut).validate_python(example).model_dump(exclude_unset=True) == example


@pytest.mark.parametrize("chip, rows", [("ma_patient_1", 2), ("ma_past", 1), ("ma_cancelled", 1)])
def test_the_table_is_in_the_answer_and_in_the_history(chat, agent, mine, chip, rows):
    chat("my appointments")
    chat(quick_reply_id="ma_patient_1")
    r = chat(quick_reply_id=chip)
    assert len(table(r)["appointments"]) == rows
    last = chat.history().json()[-1]
    assert last["cards"] == cards(r) and last["text"] == text_of(r)
    if chip == "ma_patient_1":  # it can still be used
        assert actions(chat(action=tap(r, "reschedule", booking_id="APT11111")))[1] == OPTIONS


def test_medical_results_are_not_copied_into_the_chat_history(chat, agent, records):
    assert cards(chat("show my lab results"))[0]["type"] == "record_summary"
    assert chat.history().json()[-1]["cards"] == [] and records.cards == {}


def test_the_chat_works_without_saved_cards(chat, agent, mine, monkeypatch):
    """Before migration 059, and with a card saved by another version."""
    chat("cancel APT11111")
    for saved in mine.cards.values():
        saved[0]["type"] = "from_before"
    assert chat.history().json()[-1]["cards"] == []

    def missing(*args):
        raise RuntimeError("no such table")
    monkeypatch.setattr(chat_adapter.repo, "chat_save_cards", missing)
    monkeypatch.setattr(chat_adapter.repo, "chat_cards", missing)
    assert asks_to_cancel(chat("cancel APT11111")) == "APT11111"
    assert chat.history().json()[-1]["text"]


# ── which appointment ──

@pytest.mark.parametrize("text", ["reschedule my appointment", "reschedule"])
def test_the_reschedule_list_leaves_out_what_cannot_be_changed(chat, agent, mine, text):
    mine.book(10, date.today() - timedelta(days=1), "09:00", patient_id=1, booking_id="APT66666")
    chat(text)
    r = chat(quick_reply_id="ma_patient_1")
    assert ids(r) == ["APT11111", "APT12222"] and "Which appointment" in text_of(r)
    r = chat(action=tap(r, "reschedule", booking_id="APT12222"))
    assert actions(r) == ("APT12222", OPTIONS)
    assert [b["title"] for b in cards(r)[0]["buttons"]] == ["Change date or time", "Change doctor", "Cancel instead"]


def test_a_single_eligible_appointment_skips_the_list(chat, agent, mine):
    chat("reschedule my appointment")
    assert actions(chat(quick_reply_id="ma_patient_2")) == ("APT22222", OPTIONS)
    mine.appointment("APT11111")["status"] = mine.appointment("APT22222")["status"] = "CANCELLED"
    chat("stop")
    chat(quick_reply_id="ma_whom")
    chat(quick_reply_id="ma_patient_1")
    assert actions(chat("reschedule my appointment")) == ("APT12222", OPTIONS)


@pytest.mark.parametrize("text, booking_id", [
    ("cancel my appointment with dr moorthy", "APT11111"), ("cancel my daughter's appointment", "APT22222"),
    ("cancel Kavya appointment", "APT22222")])
def test_the_appointment_is_found_by_its_details(chat, agent, mine, family, text, booking_id):
    assert asks_to_cancel(chat(text)) == booking_id


def test_choosing_an_appointment_by_typing(chat, agent, mine):
    chat("cancel my appointment")
    assert len(ids(chat("me"))) == 2
    assert asks_to_cancel(chat("Moorthy")) == "APT11111"


def test_unknown_number_lists_the_appointments(chat, agent, mine):
    assert "could not find" in text_of(chat("cancel APT00000"))
    assert len(ids(chat(quick_reply_id="ma_patient_1"))) == 2


def test_appointments_offered_by_the_agent_become_cards(chat, agent, mine):
    agent.answers = [{"response": "Your list", "intent": "POST_BOOKING",
                      "interactive_buttons": [{"id": "btn_cancel_existing_77", "title": "x"}]}]
    assert text_of(chat("something else")) == "For whom?"


# ── cancelling ──

def test_full_cancellation_inside_the_chat(chat, agent, mine):
    chat("my appointments")
    r = chat(quick_reply_id="ma_patient_1")
    r = chat(action=tap(r, "cancel", booking_id="APT11111"))
    assert asks_to_cancel(r) == "APT11111" and mine.appointment("APT11111")["status"] == "CONFIRMED"
    assert [b["title"] for b in cards(r)[0]["buttons"]] == ["Yes, cancel", "Keep it"]
    first, second = chat(action=tap(r, "confirm_cancel")), chat(action=tap(r, "confirm_cancel"))
    assert cards(first) == cards(second) and "is cancelled" in text_of(first)
    assert (cards(first)[0]["appointment"]["status"], actions(first)[1]) == ("CANCELLED", [])
    assert open_statuses(mine) == ["APT12222"] and agent.calls == []
    assert titles(first) == ["Book again", "My appointments", "Main Menu"]
    r = chat(quick_reply_id="ma_again")  # the doctor and the reason are known
    assert (picker(r)["mode"], picker(r)["doctor_id"]) == ("book", 11)


@pytest.mark.parametrize("text, cancelled", [("yes", True), ("yes cancel it", True), ("Yes, cancel", True), ("no", False),
                                             ("keep it", False), ("stop", False), ("cancel", False),
                                             ("cancel my appointment", False)])
def test_typed_answer_to_the_cancel_question(chat, agent, mine, text, cancelled):
    chat("cancel APT-11111")
    chat(text)
    assert (mine.appointment("APT11111")["status"] == "CANCELLED") == cancelled and agent.calls == []


@pytest.mark.parametrize("body", [{"quick_reply_id": f"btn_{b}_APT11111"} for b in ("exec_cancel", "confirm_cancel")]
                         + [{"quick_reply_id": "btn_cancel_existing_77"}, {"text": "cancel APT 11111"}])
def test_nothing_is_cancelled_without_the_question(chat, agent, mine, body):
    assert asks_to_cancel(chat(**body)) == "APT11111"
    assert mine.appointment("APT11111")["status"] == "CONFIRMED" and agent.calls == []


@pytest.mark.parametrize("number", ["+910000000000", ""])
@pytest.mark.parametrize("what", ["cancel", "reschedule"])
def test_what_the_policy_no_longer_allows_is_refused_with_the_front_desk(chat, agent, mine, monkeypatch, what, number):
    monkeypatch.setenv("HOSPITAL_SUPPORT_PHONE", number)
    r = chat("cancel APT11111") if what == "cancel" else to_new_time(chat)[1]
    mine.appointment("APT11111").update(date=date.today() - timedelta(days=1))  # it starts while the card is open
    r = chat(action=tap(r, "confirm_cancel" if what == "cancel" else "confirm"))
    assert "can no longer" in text_of(r) and "front desk" in text_of(r) and number in text_of(r)
    assert actions(r) == ("APT11111", []) and mine.appointment("APT11111")["status"] == "CONFIRMED"


@pytest.mark.parametrize("text", ["reschedule APT33333", "cancel APT33333", "cancel APT44444"])
def test_past_and_cancelled_appointments_cannot_be_changed(chat, agent, mine, text):
    r = chat(text)
    assert "can no longer" in text_of(r) and actions(r)[1] == []


# ── another date or time ──

def test_changing_the_date_inside_the_chat(chat, agent, mine):
    day, r = to_new_time(chat)
    [card] = cards(r)
    assert (card["old_label"], card["old_date"], card["old_time"], card["old_doctor_name"]) == (
        "Old", LATER.isoformat(), "09:00", "Dr. K Moorthy")
    assert (card["new_label"], card["date"], card["time"], card["doctor_name"]) == ("New", day, "10:00", "Dr. K Moorthy")
    assert [b["type"] for b in card["buttons"]] == ["confirm", "change", "keep"]
    first, second = chat(action=tap(r, "confirm", reason="Travelling")), chat(action=tap(r, "confirm"))
    assert cards(first) == cards(second) and titles(first) == ["My appointments", "Main Menu"]
    [card] = cards(first)
    assert (card["type"], card["title"], card["booking_id"]) == ("booking_confirmed", "Booking updated", "APT11111")
    row = mine.appointment("APT11111")
    assert (row["date"].isoformat(), row["time"].strftime("%H:%M"), row["reason"]) == (day, "10:00", "Fever")
    assert len(mine.appointments) == 6 and len(mine.idempotency) == 1 and agent.calls == []


def test_rescheduling_by_typing(chat, agent, mine):
    r = chat("reschedule APT11111 to tomorrow 10 am")
    tomorrow = chat_booking.hospital_time.today() + timedelta(days=1)
    assert (cards(r)[0]["date"], cards(r)[0]["time"]) == (tomorrow.isoformat(), "10:00")
    assert cards(chat("11 am"))[0]["time"] == "11:00"
    assert actions(chat("change")) == ("APT11111", OPTIONS)
    assert picker(chat("date"))["mode"] == "reschedule"
    chat("tomorrow 11 am")
    assert cards(chat("yes"))[0]["type"] == "booking_confirmed"
    assert mine.appointment("APT11111")["date"] == tomorrow


# ── another doctor ──

@pytest.mark.parametrize("other_department", [False, True])
def test_changing_the_doctor_swaps_the_bookings(chat, agent, mine, other_department):
    day, r = to_new_doctor(chat, other_department)
    name, department = ("Dr. Sanjay Rao", "Cardiology") if other_department else ("Dr. Asha Rao", "General Medicine")
    [card] = cards(r)
    assert (card["old_doctor_name"], card["old_department"]) == ("Dr. K Moorthy", "General Medicine")
    assert (card["doctor_name"], card["department"], card["date"], card["reason"]) == (name, department, day, "Fever")
    assert open_statuses(mine) == ["APT11111", "APT12222"]

    first, second = chat(action=tap(r, "confirm")), chat(action=tap(r, "confirm"))
    assert cards(first) == cards(second) and name in text_of(first)
    new = mine.appointment(cards(first)[0]["booking_id"])
    assert open_statuses(mine) == sorted(["APT12222", new["booking_id"]])
    assert mine.appointment("APT11111")["status"] == "CANCELLED"
    assert (new["patient_id"], new["doctor_id"], new["reason"], new["insurance_status"], new["booking_source"]) == (
        1, 12 if other_department else 10, "Fever", "SELF_PAY", "MOBILE_APP")
    assert agent.calls == []


@pytest.mark.parametrize("text", ["change my doctor", "I want to switch my doctor", "मेरा डॉक्टर बदलें"])
def test_changing_the_doctor_by_typing(chat, agent, mine, text):
    chat(text)
    r = chat(quick_reply_id="ma_patient_1")
    r = chat(action=tap(r, "reschedule", booking_id="APT11111"))
    assert titles(r) == ["Same department", "Different department"]
    chat("different department")
    assert "not sure which department" in text_of(chat("chest burning"))
    r = chat("I have palpitations")  # a symptom: the same routing as for a new booking
    assert doctor_ids(r) and 11 not in doctor_ids(r) and "not a diagnosis" in text_of(r)
    assert picker(chat("Sanjay"))["doctor_id"] == 12
    assert open_statuses(mine) == ["APT11111", "APT12222"] and agent.calls == []


def test_no_other_doctor_in_the_department(chat, agent, mine):
    chat(action=tap(chat("reschedule APT22222"), "change_doctor"))
    r = chat(quick_reply_id="ma_same")
    assert "no other doctor" in text_of(r) and titles(r) == ["General Medicine", "Pediatrics"]
    assert doctor_ids(chat(quick_reply_id="ma_dept_3")) == [14]


# ── the time is gone, repeats, changes by others ──

@pytest.mark.parametrize("race", [False, True])
@pytest.mark.parametrize("new_doctor", [False, True])
def test_slot_taken_leaves_the_old_booking_untouched(chat, agent, mine, new_doctor, race):
    """`race`: the other booking is only noticed by the database's unique index, after the old one was cancelled."""
    day, r = to_new_doctor(chat) if new_doctor else to_new_time(chat)
    mine.book(10 if new_doctor else 11, date.fromisoformat(day), "10:00", patient_id=50)
    mine.slot_race = race
    before = copy.deepcopy(mine.appointments)
    r = chat(action=tap(r, "confirm"))
    assert "was not changed" in text_of(r) and mine.appointments == before
    assert picker(r)["selected_date"] == day and "10:00" not in picker(r)["slots"]
    mine.slot_race = False
    r = chat(action=tap(r, "select_slot", date=day, time="10:30"))
    assert cards(chat(action=tap(r, "confirm")))[0]["type"] == "booking_confirmed"
    assert len(open_statuses(mine)) == 2


def test_a_retry_after_a_lost_answer_changes_nothing_more(chat, agent, mine):
    """As if the server had stopped right after saving the change."""
    for prepare in (to_new_time, to_new_doctor):
        _, r = prepare(chat)
        flows = copy.deepcopy(mine.flows)
        first = chat(action=tap(r, "confirm"))
        after, mine.flows = copy.deepcopy(mine.appointments), flows
        assert cards(chat(action=tap(r, "confirm"))) == cards(first) and mine.appointments == after
    assert len(open_statuses(mine)) == 2

    r = chat("cancel APT12222")
    flows = copy.deepcopy(mine.flows)
    chat(action=tap(r, "confirm_cancel"))
    mine.flows = flows
    assert "is cancelled" in text_of(chat(action=tap(r, "confirm_cancel")))


def test_appointment_that_was_changed_elsewhere_is_shown_again(chat, agent, mine):
    r = chat("cancel APT11111")
    mine.appointment("APT11111")["date"] = LATER + timedelta(days=3)
    r = chat(action=tap(r, "confirm_cancel"))
    assert "has changed" in text_of(r) and asks_to_cancel(r) == "APT11111"
    assert mine.appointment("APT11111")["status"] == "CONFIRMED"
    chat(action=tap(r, "confirm_cancel"))
    assert mine.appointment("APT11111")["status"] == "CANCELLED"


def test_appointment_that_was_cancelled_elsewhere_is_not_replaced(chat, agent, mine):
    _, r = to_new_doctor(chat)
    mine.appointment("APT11111")["status"] = "CANCELLED"
    assert "can no longer" in text_of(chat(action=tap(r, "confirm"))) and open_statuses(mine) == ["APT12222"]


# ── access ──

@pytest.mark.parametrize("text", ["reschedule APT55555", "cancel APT55555", "change doctor for APT55555", "APT55555"])
def test_booking_of_another_account_is_refused(chat, agent, mine, text):
    assert_error(chat(text), 403, "FORBIDDEN_PATIENT")


def test_old_cards_and_foreign_ids_change_nothing(chat, agent, mine):
    old = chat("cancel APT11111")
    assert "stays as it is" in text_of(chat(action=tap(old, "keep")))
    assert chat(action=tap(old, "confirm_cancel")).json()["intent"] == "CARD_OUTDATED"
    for kind in ("cancel", "reschedule"):
        r = chat(quick_reply_id="btn_my_appts")
        assert len(ids(chat(action=tap(r, kind, booking_id="APT55555")))) == 2
    chat("book appointment")  # another step is running now
    assert departments(chat(action=tap(old, "confirm_cancel")))
    assert open_statuses(mine, 50) == ["APT55555"] and len(open_statuses(mine)) == 2


@pytest.mark.parametrize("prepare, kind", [(lambda chat: chat("cancel APT11111"), "confirm_cancel"),
                                           (lambda chat: to_new_time(chat)[1], "confirm"),
                                           (lambda chat: to_new_doctor(chat)[1], "confirm")])
def test_access_is_checked_again_when_confirming(chat, agent, mine, prepare, kind):
    r = prepare(chat)
    mine.appointment("APT11111")["patient_id"] = 50
    before = copy.deepcopy(mine.appointments)
    assert_error(chat(action=tap(r, kind)), 403, "FORBIDDEN_PATIENT")
    assert mine.appointments == before


def test_family_member_with_another_phone(chat, agent, mine):
    mine.book(11, LATER, "14:00", patient_id=3, booking_id="APT77777")
    assert ids(chat("my appointments", patient_id=3)) == ["APT77777"]  # this chat is about one patient already
    r = chat("cancel APT77777", patient_id=3)
    chat(action=tap(r, "confirm_cancel"), patient_id=3)
    assert mine.appointment("APT77777")["status"] == "CANCELLED" and agent.calls == []


# ── mixed ──

@pytest.mark.parametrize("step", ["patient", "choose", "cancel", "options", "where", "department", "doctor", "slot", "confirm"])
def test_emergency_word_at_every_step(chat, agent, mine, step):
    if step in ("patient", "choose"):
        chat("reschedule my appointment")
        if step == "choose":
            chat(quick_reply_id="ma_patient_1")
    elif step == "cancel":
        chat("cancel APT11111")
    elif step == "slot":
        ask_time(chat)
    elif step == "confirm":
        to_new_doctor(chat)
    else:
        r = chat("reschedule APT11111")
        if step != "options":
            chat(action=tap(r, "change_doctor"))
        if step in ("department", "doctor"):
            chat(quick_reply_id="ma_other" if step == "department" else "ma_same")
    assert mine.flows[1]["step"] == step
    agent.answers = [EMERGENCY]
    before = copy.deepcopy(mine.appointments)
    body = chat("yes, he is unconscious").json()["reply"]
    assert body["text"] == EMERGENCY["response"] and is_call_card(body["cards"]) and mine.appointments == before


@pytest.mark.parametrize("language", ["en", "ta", "hi", "te", "ml", "kn", "ur"])
def test_the_texts_are_plain_in_every_language(chat, agent, mine, language):
    def send(**body):
        r = chat(language=language, **body)
        assert r.status_code == 200 and not re.search(r"[*_~#`]", text_of(r)) and " tab" not in text_of(r)
        return r
    send(quick_reply_id="btn_my_appts")
    r = send(quick_reply_id="ma_patient_1")
    assert (table(r)["columns"]["status"] == "Status") == (language == "en")
    send(quick_reply_id="ma_past")
    send(quick_reply_id="ma_cancelled")
    r = send(quick_reply_id="btn_my_appts")
    r = send(action=tap(r, "reschedule", booking_id="APT11111"))
    send(action=tap(r, "change_doctor"))
    r = send(quick_reply_id="ma_same")
    r = send(action=select(r, 10))
    _, r = choose_slot(chat, r, language=language)
    assert cards(send(action=tap(r, "confirm")))[0]["type"] == "booking_confirmed"


def test_appointments_and_booking_do_not_mix(chat, agent, mine):
    _, r = to_confirm(chat)
    assert "Nothing was booked" in text_of(chat("cancel"))  # that booking, not an appointment
    _, r = to_confirm(chat)
    assert titles(chat("change time"))[:2] == ["Doctor", "Date and time"]
    assert titles(chat("change doctor"))[:2] == ["Doctor", "Date and time"]
    chat("my appointments")
    chat(quick_reply_id="ma_patient_1")
    r = chat(action=tap(r, "confirm"))  # the booking was left
    assert len(ids(r)) == 2 and len(mine.appointments) == 6
    assert departments(chat("book appointment"))


def test_main_menu_button_has_its_name_in_the_history(chat, agent, mine):
    chat("my appointments")
    chat(quick_reply_id="btn_main_menu")
    assert seen(chat)[-2] == ("user", "Main Menu")


# ── escalation, formatting, languages ──

def test_conversation_continues_after_escalation(chat, agent, fake_db):
    agent.answers = [{"response": "Staff will call", "intent": "HUMAN_ESCALATION"}]
    chat("I want to complain to a person")
    fake_db.conversations[0]["status"] = "ESCALATED"
    chat("thanks")
    assert agent.calls[0]["code"] == agent.calls[1]["code"] and len(fake_db.conversations) == 1


def test_whatsapp_formatting_is_removed_from_answers_only(chat, agent, fake_db):
    agent.answers = [{"response": "*Bill* (`P1`) _due_ 2 * 3 for this WhatsApp number", "intent": "BILLING"}]
    assert chat("is *this* ok").json()["reply"]["text"] == "Bill (P1) due 2 * 3 for this phone number"
    assert seen(chat) == [("user", "is *this* ok"), ("assistant", "Bill (P1) due 2 * 3 for this phone number")]
    assert "*Bill*" in str(fake_db.messages)  # staff see what the agent wrote


def test_chips(chat, agent):
    agent.answers = [{"response": "Menu", "intent": "GREETING", "interactive_buttons": [
        {"id": "btn_hosp_info", "title": "Main Menu"}, {"id": "btn_talk_ai", "title": "Talk to AI"},
        {"id": "btn_voice_feedback", "title": "Voice Feedback"}, {"id": "btn_my_appts", "title": "My Appointments"}]}]
    replies = chat("hi", language="ta").json()["reply"]["quick_replies"]
    assert [q["id"] for q in replies] == ["btn_main_menu", "btn_my_appts"]
    assert not any(q["title"].isascii() for q in replies)


def test_fixed_texts_are_translated_and_saved_as_seen(chat, agent):
    agent.answers = [{"response": "🏥 *Find a Doctor*\n\nPlease select a department:\nDate: 1 Jan", "intent": "FIND_DOCTOR"}]
    text = chat("find", language="hi").json()["reply"]["text"]
    assert "कृपया एक विभाग चुनें:" in text and "तारीख: 1 Jan" in text
    assert seen(chat)[-1] == ("assistant", text)


def test_emergency_keeps_the_english_text_and_numbers(chat, agent):
    agent.answers = [EMERGENCY]
    text = chat("I can't breathe", language="ta").json()["reply"]["text"]
    assert text.endswith(EMERGENCY["response"]) and len(text) > len(EMERGENCY["response"]) + 20


@pytest.mark.parametrize("language", chat_texts._CODES)
def test_every_app_text_is_complete_in_every_language(language):
    for english in chat_texts._APP:
        text = chat_texts.app_text(english, language, name="NAME")
        assert text != english and ("NAME" in text) == ("{name}" in english)


# ── files ──

class FakeFiles:
    def __init__(self, folder):
        self.folder, self.approved, self.asked = folder, True, []

    def get_xray_image_bytes(self, scan_id, patient_id):
        self.asked.append((scan_id, patient_id))
        return b"png" if patient_id == 1 else None

    def get_discharge_summary_details(self, summary_id, patient_id):
        self.asked.append((summary_id, patient_id))
        return {"is_approved": self.approved} if patient_id == 1 else None

    def generate_discharge_summary_pdf(self, summary_id, patient_id):
        (self.folder / "x.pdf").write_bytes(b"pdf")
        return str(self.folder / "x.pdf")


@pytest.fixture
def files(tmp_path, monkeypatch):
    fake = FakeFiles(tmp_path)
    monkeypatch.setattr(chat_files, "_patient_files", lambda: fake)
    return fake


def ask_file(chat, agent, field, path):
    agent.answers = [{"response": "Here", "intent": "PATIENT_DOCUMENTS", field: {"path": path}}]
    return chat("my file").json()["reply"]["attachments"]


@pytest.mark.parametrize("field,path,media_type,content", [
    ("media_document", "C:\\scratch\\discharge_summary_DS-0007.pdf", "application/pdf", b"pdf"),
    ("media_image", "/srv/scratch/xray_scan_7.png", "image/png", b"png"),
])
def test_file_link(chat, agent, client, files, field, path, media_type, content):
    [attachment] = ask_file(chat, agent, field, path)
    assert attachment["type"] == media_type and "scratch" not in str(attachment)
    url = "/api/mobile/v1" + attachment["url"]
    r = client.get(url, headers=chat.headers)
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, content, media_type)
    assert r.headers["cache-control"] == "no-store" and files.asked == [(7, 1)]

    assert_error(client.get(url), 401, "UNAUTHORIZED")
    other = {"Authorization": f"Bearer {token_service.make_access_token(STRANGER, 50)}"}
    assert_error(client.get(url, headers=other), 404, "NOT_FOUND")
    assert_error(client.get(url[:-1] + ("0" if url[-1] != "0" else "1"), headers=chat.headers), 404, "NOT_FOUND")


def test_file_link_expires(chat, agent, client, files, monkeypatch):
    [attachment] = ask_file(chat, agent, "media_image", "xray_scan_7.png")
    later = chat_files.time.time() + chat_files.LINK_SECONDS + 1
    token = attachment["url"].rsplit("/", 1)[1]
    monkeypatch.setattr(chat_files, "time", type("Clock", (), {"time": staticmethod(lambda: later)}))
    with pytest.raises(chat_files.MobileError):
        chat_files.read(PHONE, token)
    assert files.asked == []


def test_unapproved_summary_is_not_served(chat, agent, client, files):
    [attachment] = ask_file(chat, agent, "media_document", "discharge_summary_DS-0007.pdf")
    files.approved = False
    assert_error(client.get("/api/mobile/v1" + attachment["url"], headers=chat.headers), 404, "NOT_FOUND")


def test_file_link_is_not_a_login_token(chat, agent):
    from api.auth_helper import decode_token
    [attachment] = ask_file(chat, agent, "media_image", "xray_scan_7.png")
    assert decode_token(attachment["url"].rsplit("/", 1)[1]) is None


# ── cards ──

CARDS = [
    {"type": "doctor_list", "flow_id": 5, "version": 1, "department_id": 2, "department": "Cardiology",
     "doctors": [{"id": 12, "name": "Dr. Sanjay Rao", "consultation_fee": 500.0, "next_date": "2026-12-18"}]},
    {"type": "slot_picker", "flow_id": 5, "version": 2, "mode": "book", "doctor_id": 12,
     "doctor_name": "Dr. Sanjay Rao", "dates": ["2026-12-18"], "selected_date": "2026-12-18", "slots": ["09:00"]},
    {"type": "confirm_booking", "flow_id": 5, "version": 3, "mode": "book", "patient_name": "Ravi",
     "doctor_name": "Dr. Sanjay Rao", "date": "2026-12-18", "time": "09:00",
     "buttons": [{"type": "confirm", "title": "Confirm"}]},
    {"type": "appointment_table", "title": "Upcoming", "columns": {
        "when": "Date", "doctor": "Doctor", "department": "Department", "status": "Status", "booking_id": "ID"},
     "appointments": [{"booking_id": "APT1", "status": "CONFIRMED", "buttons": [{"type": "cancel", "title": "Cancel"}]}]},
    {"type": "appointment_actions", "appointment": {"booking_id": "APT1"},
     "buttons": [{"type": "cancel", "title": "Cancel"}]},
    {"type": "file", "kind": "xray", "name": "XRay.png", "media_type": "image/png", "url": "/chat/files/x"},
    {"type": "record_summary", "section": "diagnoses", "title": "Diagnoses", "items": [{"label": "Fever"}]},
]


@pytest.fixture
def card_handler(monkeypatch):
    taps = []

    def handler(turn, action):
        taps.append((turn, action))
        return "Dr. Sanjay Rao", Answer("*Pick* a date", "BOOK_APPOINTMENT", cards=CARDS)
    monkeypatch.setitem(chat_adapter.TAP_HANDLERS, "select_doctor", handler)
    return taps


SELECT = {"type": "select_doctor", "flow_id": 5, "version": 1, "payload": {"doctor_id": 12}}


def test_tap_on_a_card_is_answered_without_the_agent(chat, agent, card_handler):
    r = chat(action=SELECT, language="ta")
    assert r.status_code == 200, r.text
    assert (r.json()["reply"]["text"], r.json()["reply"]["cards"]) == ("Pick a date", CARDS)
    [(turn, tap)] = card_handler
    assert (turn.phone, turn.patient["id"], turn.language) == (PHONE, 1, "TAMIL")
    assert (tap.flow_id, tap.version, tap.payload.doctor_id) == (5, 1, 12)
    assert agent.calls == []
    assert seen(chat) == [("user", "Dr. Sanjay Rao"), ("assistant", "Pick a date")]


def test_tap_works_for_a_family_member_with_another_phone(chat, card_handler):
    assert chat(action=SELECT, patient_id=3).status_code == 200
    assert card_handler[0][0].patient["id"] == 3


@pytest.mark.parametrize("patient_id", [50, 999])
def test_tap_for_another_patient_is_refused(chat, card_handler, fake_db, patient_id):
    assert_error(chat(action=SELECT, patient_id=patient_id), 403, "FORBIDDEN_PATIENT")
    assert card_handler == [] and fake_db.conversations == []


def test_tap_needs_a_login(client, agent):
    assert_error(client.post(f"{BASE}/messages", json={"patient_id": 1, "action": SELECT}), 401, "UNAUTHORIZED")


def test_unknown_tap_says_the_card_is_outdated(chat, agent):
    r = chat(action={"type": "not_known"}).json()
    assert r["intent"] == "CARD_OUTDATED" and "no longer available" in r["reply"]["text"]
    assert r["reply"]["cards"] == [] and agent.calls == []


def test_failing_tap_does_not_leak_details(chat, monkeypatch, caplog):
    def broken(turn, action):
        raise RuntimeError("secret detail")
    monkeypatch.setitem(chat_adapter.TAP_HANDLERS, "select_doctor", broken)
    r = chat(action=SELECT)
    assert_error(r, 502, "CHAT_FAILED")
    assert "secret" not in r.text
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


@pytest.mark.parametrize("text,expected", [
    ("## Timings\n**OPD**: *9* to _5_", "Timings\nOPD: 9 to 5"),
    ("* One\n- Two", "• One\n• Two"),
    ("See [map](https://example.com/a_b)", "See map: https://example.com/a_b"),
    ("2 * 3 * 4, TEST_BK_1, 9 - 5, #12", "2 * 3 * 4, TEST_BK_1, 9 - 5, #12"),
])
def test_replies_are_plain_text(text, expected):
    assert chat_texts.plain(text) == expected


# ── from a symptom to a department and its doctors ──

@pytest.mark.parametrize("text,language,expected", [
    ("I have fever since 2 days", "en", "General Medicine"), ("diabetes", "en", "General Medicine"),
    ("my head hurts", "en", "General Medicine"), ("chest pain", "en", "Cardiology"),
    ("pain in my chest, book appointment", "en", "Cardiology"), ("cardiology", "en", "Cardiology"),
    ("which doctor is available in cardiology", "en", "Cardiology"), ("child fever", "en", "Pediatrics"),
    ("காய்ச்சலுக்கு மருத்துவர்", "ta", "General Medicine"), ("मुझे बुखार है", "hi", "General Medicine"),
    ("గుండె సమస్య", "te", "Cardiology"), ("പനി", "ml", "General Medicine"), ("ಜ್ವರ", "kn", "General Medicine"),
    ("مجھے بخار ہے", "ur", "General Medicine"),
])
def test_symptom_shows_the_doctors_of_the_department(chat, agent, text, language, expected):
    r = chat(text, language=language)
    assert r.status_code == 200, r.text
    [card] = cards(r)
    assert (card["type"], card["department"], agent.calls) == ("doctor_list", expected, [])
    assert card["doctors"][0]["next_date"] and expected in r.json()["reply"]["text"]


def test_doctor_card_tap_continues_and_an_old_card_shows_the_doctors_again(chat, agent, fake_db):
    old = chat("fever")
    new = chat("fever")
    r = chat(action=select(old, 11))
    assert doctor_ids(r) == [10, 11]
    assert doctor_ids(chat(action=select(new, 11)))  # also old by now
    r = chat(action=select(chat("fever"), 11))
    assert picker(r)["doctor_id"] == 11
    assert seen(chat)[-2] == ("user", "Dr. K Moorthy")
    data = fake_db.flows[1]["data"]
    assert (data["visit_reason"], data["doctor_id"], data["department_id"]) == ("Fever", 11, 1)


def test_a_doctor_that_is_not_on_the_card_is_refused(chat, agent):
    r = chat("fever")
    assert doctor_ids(chat(action=select(r, 12))) == [10, 11]


def test_expired_flow(chat, agent, fake_db):
    r = chat("fever")
    fake_db.flows[1]["expires_at"] -= chat_adapter.chat_booking.chat_flow.KEEP_FOR
    assert chat(action=select(r, 11)).json()["intent"] == "CARD_OUTDATED"


def test_department_button(chat, agent):
    assert departments(chat("book appointment")) == ["Cardiology", "General Medicine", "Pediatrics"]
    r = chat(quick_reply_id="btn_dept_2")
    assert doctor_ids(r) == [12] and seen(chat)[-2] == ("user", "Cardiology")
    assert departments(chat(quick_reply_id="btn_dept_5"))  # not bookable


def test_doctors_without_a_free_time_are_left_out(chat, agent, fake_db):
    fake_db.shifts = [s for s in fake_db.shifts if s["doctor_id"] != 10]
    assert doctor_ids(chat("fever")) == [11]


@pytest.mark.parametrize("text,name", [("numbness in my hand", "Neurology"), ("cancer", "Oncology")])
def test_department_that_cannot_be_booked(chat, agent, text, name):
    r = chat(text)
    assert name in r.json()["reply"]["text"] and cards(r) == []
    assert departments(r) == ["Cardiology", "General Medicine", "Pediatrics"]


def test_a_child_with_fever_sees_pediatrics(chat, agent, fake_db):
    fake_db.patients[1]["date_of_birth"] = date(2020, 1, 1)
    assert cards(chat("fever", patient_id=2))[0]["department"] == "Pediatrics"
    assert cards(chat("chest pain", patient_id=2))[0]["department"] == "Cardiology"


@pytest.mark.parametrize("text,language", [("snake bite", "en"), ("I want to die", "en"), ("stroke", "en"),
                                           ("took poison tablets", "en"), ("பாம்பு கடி", "ta"), ("दिल का दौरा", "hi")])
def test_emergency_words_also_during_a_booking(chat, agent, text, language):
    chat("fever")
    agent.answers = [{"response": "Hello", "intent": "GREETING"}, EMERGENCY]
    body = chat(text, language=language).json()
    assert EMERGENCY["response"] in body["reply"]["text"] and is_call_card(body["reply"]["cards"])


@pytest.mark.parametrize("text", ["how long does a chest x-ray take", "cardiology timings", "what is the fee for a skin doctor",
                                  "show my fever prescription", "thanks", "does 10 am fit you"])
def test_other_topics_go_to_the_agent(chat, agent, text):
    chat(text)
    assert len(agent.calls) == 1


# ── the language model, only when no word matches ──

class Model:
    def __init__(self):
        self.asked, self.answer = [], '{"department": "Cardiology"}'

    def __call__(self, prompt, system_prompt):
        self.asked.append(prompt)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def llm(agent, monkeypatch):
    fake = Model()
    monkeypatch.setattr(chat_routing, "_call_llm", fake)
    return fake


def test_model_chooses_only_when_no_word_matches(chat, agent, llm):
    chat("fever")
    assert llm.asked == []
    assert cards(chat("I have a fluttering feeling"))[0]["department"] == "Cardiology"
    assert len(llm.asked) == 1 and "Ravi" not in llm.asked[0] and PHONE not in llm.asked[0]


@pytest.mark.parametrize("answer", ['{"department": "Surgery"}', '{"department": "NONE"}', "not json", "[]", None,
                                    '{"department": ["x"]}', RuntimeError("down")])
def test_model_without_a_usable_answer_shows_the_departments(chat, agent, llm, answer):
    llm.answer = answer
    chat("book appointment")
    r = chat("I feel strange")
    assert departments(r) and "not sure" in r.json()["reply"]["text"]


def test_model_can_report_an_emergency(chat, agent, llm):
    llm.answer = '{"department": "EMERGENCY"}'
    agent.answers = [{"response": "Hello", "intent": "GREETING"}, EMERGENCY]
    assert chat("I have swallowed a battery").json()["reply"]["text"] == EMERGENCY["response"]


# ── a family member with another phone number: without the agent ──

def test_family_member_with_another_phone_can_book(chat, agent):
    r = chat("chest pain", patient_id=3)
    assert doctor_ids(r) == [12]
    assert picker(chat(action=select(r, 12), patient_id=3))["doctor_id"] == 12
    body = chat("snake bite", patient_id=3).json()
    assert body["intent"] == "EMERGENCY_GUIDANCE" and "108" in body["reply"]["text"]
    assert agent.calls == []


# ── the whole booking inside the chat ──

@pytest.fixture
def service(agent, fake_db, monkeypatch):
    """The real appointment_service, on the fake database."""
    connect_appointment_service(monkeypatch, fake_db)


def tap(response, kind, **payload):
    card = cards(response)[0]
    return {"type": kind, "flow_id": card["flow_id"], "version": card["version"], "payload": payload}


def choose_slot(chat, response, position=2, at="10:00", **body):
    """Chooses a later day, so that the time is never in the past."""
    day = picker(response)["dates"][position]
    response = chat(action=tap(response, "select_date", date=day), **body)
    assert picker(response)["selected_date"] == day and at in picker(response)["slots"]
    return day, chat(action=tap(response, "select_slot", date=day, time=at), **body)


def to_confirm(chat, text="I have fever", **body):
    r = chat(text, **body)
    r = chat(action=select(r, 11), **body)
    day, r = choose_slot(chat, r, **body)
    return day, chat(quick_reply_id="bk_ins_SELF_PAY", **body)


def test_full_booking_inside_the_chat(chat, agent, fake_db, service):
    replies = [chat("I have fever")]
    replies.append(chat(action=select(replies[-1], 11)))
    day, r = choose_slot(chat, replies[-1])
    assert titles(r) == ["Insured", "Self-pay", "Not sure"]
    replies += [r, chat(quick_reply_id="bk_ins_SELF_PAY")]
    [card] = cards(replies[-1])
    assert (card["type"], card["patient_name"], card["patient_relationship"]) == ("confirm_booking", "Ravi Patient", "Self")
    assert (card["doctor_name"], card["department"], card["date"], card["time"], card["reason"], card["insurance"]) == (
        "Dr. K Moorthy", "General Medicine", day, "10:00", "Fever", "Self-pay")
    assert [b["title"] for b in card["buttons"]] == ["Confirm", "Change"] and fake_db.appointments == []

    r = chat(action=tap(replies[-1], "confirm"))
    [booked], [row] = cards(r), fake_db.appointments
    assert (booked["type"], booked["booking_id"]) == ("booking_confirmed", row["booking_id"])
    assert r.json()["reply"]["quick_replies"] == [{"id": "btn_my_appts", "title": "My appointments"},
                                                  {"id": "btn_main_menu", "title": "Main Menu"}]
    assert (row["patient_id"], row["doctor_id"], row["date"].isoformat(), row["reason"], row["insurance_status"],
            row["booking_source"]) == (1, 11, day, "Fever", "SELF_PAY", "MOBILE_APP")
    assert agent.calls == []
    assert all("Book tab" not in x.text and "action" not in x.json()["reply"] for x in replies + [r])


def test_booking_by_typing(chat, agent, fake_db, service):
    chat("I have fever since 2 days")
    assert picker(chat("Moorthy"))
    assert picker(chat("tomorrow"))["selected_date"]
    assert titles(chat("11 am")) == ["Insured", "Self-pay", "Not sure"]
    assert cards(chat("no insurance"))[0]["time"] == "11:00"
    assert cards(chat("yes"))[0]["type"] == "booking_confirmed"
    assert fake_db.appointments[0]["reason"] == "Fever since 2 days" and agent.calls == []


# ── reason ──

REASON_QUESTION = "reason for the visit"


def test_a_given_reason_is_carried_and_not_asked_again(chat, agent, fake_db, service):
    day, r = to_confirm(chat, "I have diabetes")
    assert cards(r)[0]["reason"] == "Diabetes"
    chat("book appointment")
    chat("Asha")  # another doctor: the reason stays
    assert fake_db.flows[1]["data"]["visit_reason"] == "Diabetes"
    assert not any(REASON_QUESTION in text for role, text in seen(chat) if role == "assistant")


def test_without_a_reason_it_is_asked_once(chat, agent, fake_db):
    chat("cardiology")
    r = chat("Sanjay")
    assert REASON_QUESTION in r.json()["reply"]["text"]
    assert titles(r) == ["General checkup", "Follow-up visit", "Fever", "Pain", "Other"]
    assert "type the reason" in chat(quick_reply_id="bk_reason_other").json()["reply"]["text"]
    r = chat("my stent was placed last year")
    assert picker(r) and fake_db.flows[1]["data"]["visit_reason"] == "My stent was placed last year"
    assert sum(REASON_QUESTION in text for _, text in seen(chat)) == 1


def test_reason_chip_is_saved_in_english(chat, agent, fake_db):
    chat("cardiology", language="ta")
    chat("Sanjay", language="ta")
    r = chat(quick_reply_id="bk_reason_1", language="ta")
    assert picker(r) and fake_db.flows[1]["data"]["visit_reason"] == "General checkup"
    assert seen(chat)[-2][1] == "பொது பரிசோதனை"


# ── insurance ──

INSURANCE_QUESTION = "health insurance for this visit"


def test_insurance_is_asked_once_and_saved(chat, agent, fake_db, service):
    day, r = to_confirm(chat)
    chat(action=tap(r, "change"))
    _, r = choose_slot(chat, chat(quick_reply_id="bk_change_time"), position=3, at="11:00")
    assert cards(r)[0]["insurance"] == "Self-pay"  # not asked for the new time
    chat(action=tap(r, "confirm"))
    assert sum(INSURANCE_QUESTION in text for _, text in seen(chat)) == 1
    assert fake_db.appointments[0]["insurance_status"] == "SELF_PAY"


def test_valid_insurance_on_record_is_shown_and_not_asked(chat, agent, fake_db, service):
    fake_db.policies = [(1, "Star Health", date(2099, 1, 1))]
    _, r = choose_slot(chat, chat(action=select(chat("fever"), 11)))
    assert cards(r)[0]["insurance"] == "Insured (Star Health)"
    chat(action=tap(r, "confirm"))
    assert fake_db.appointments[0]["insurance_status"] == "INSURED"


def test_expired_insurance_is_asked(chat, agent, fake_db, service):
    fake_db.policies = [(1, "Star Health", date(2020, 1, 1))]
    _, r = choose_slot(chat, chat(action=select(chat("fever"), 11)))
    assert INSURANCE_QUESTION in r.json()["reply"]["text"]


def test_insurance_that_cannot_be_saved_does_not_undo_the_booking(chat, agent, fake_db, service, monkeypatch):
    from mobile_api.services import repo

    def fail(*args):
        raise RuntimeError("no such column")
    monkeypatch.setattr(repo, "appointment_set_insurance", fail)
    _, r = to_confirm(chat)
    assert cards(chat(action=tap(r, "confirm")))[0]["type"] == "booking_confirmed"


# ── the time is gone, repeated taps ──

def test_slot_taken_shows_fresh_times(chat, agent, fake_db, service):
    day, r = to_confirm(chat)
    fake_db.book(11, date.fromisoformat(day), "10:00", patient_id=50)
    r = chat(action=tap(r, "confirm"))
    assert "no longer available" in r.json()["reply"]["text"]
    card = picker(r)
    assert card["selected_date"] == day and "10:00" not in card["slots"] and "10:30" in card["slots"]
    r = chat(action=tap(r, "select_slot", date=day, time="10:30"))
    assert (cards(r)[0]["reason"], cards(r)[0]["insurance"]) == ("Fever", "Self-pay")  # nothing is asked again
    assert cards(chat(action=tap(r, "confirm")))[0]["type"] == "booking_confirmed"


def test_repeated_confirm_creates_one_booking(chat, agent, fake_db, service):
    _, r = to_confirm(chat)
    first, second = chat(action=tap(r, "confirm")), chat(action=tap(r, "confirm"))
    assert cards(first) == cards(second) and len(fake_db.appointments) == 1


def test_same_idempotency_key_creates_one_booking(chat, agent, fake_db, service):
    _, r = to_confirm(chat)
    before = copy.deepcopy(fake_db.flows)
    first = chat(action=tap(r, "confirm"))
    fake_db.flows = before  # as if the server had stopped right after saving the booking
    second = chat(action=tap(r, "confirm"))
    assert cards(first)[0]["booking_id"] == cards(second)[0]["booking_id"]
    assert len(fake_db.appointments) == len(fake_db.idempotency) == 1


# ── emergency in the middle ──

@pytest.mark.parametrize("step", ["doctor", "slot", "insurance", "confirm"])
def test_emergency_word_in_the_middle_of_a_booking(chat, agent, fake_db, service, step):
    r = chat("fever")
    if step != "doctor":
        r = chat(action=select(r, 11))
    if step in ("insurance", "confirm"):
        _, r = choose_slot(chat, r)
    if step == "confirm":
        chat(quick_reply_id="bk_ins_NOT_SURE")
    assert fake_db.flows[1]["step"] == step
    agent.answers = [{"response": "Hello", "intent": "GREETING"}, EMERGENCY]
    body = chat("he is unconscious, yes").json()
    assert body["reply"]["text"] == EMERGENCY["response"] and is_call_card(body["reply"]["cards"])
    assert fake_db.appointments == []


@pytest.mark.parametrize("other", [False, True])
def test_emergency_word_as_the_reason(chat, agent, fake_db, other):
    chat("cardiology")
    chat("Sanjay")
    if other:
        chat(quick_reply_id="bk_reason_other")
    agent.answers = [EMERGENCY]
    assert chat("he is unconscious").json()["reply"]["text"] == EMERGENCY["response"]
    assert "visit_reason" not in fake_db.flows[1]["data"]


@pytest.mark.parametrize("text, reason", [
    ("I want to book an appointment for knee pain tomorrow", "Knee pain"),
    ("book Dr. K Moorthy for fever at 10 am", "Fever"),
    ("I have fever since today", "Fever since today"),
    ("chest burning", "Chest burning"),
])
def test_reason_without_the_request_around_it(text, reason):
    assert chat_booking._reason(text) == reason


# ── for whom ──

@pytest.fixture
def family(fake_db, agent):
    fake_db.patients[1]["relationship_to_contact"] = "DAUGHTER"
    fake_db.patients[2]["relationship_to_contact"] = "SON"
    return fake_db


def test_known_family_member_is_not_asked_for(chat, family, service):
    _, r = to_confirm(chat, "my daughter has fever")
    assert (cards(r)[0]["patient_name"], cards(r)[0]["patient_relationship"]) == ("Kavya Patient", "Daughter")
    chat(action=tap(r, "confirm"))
    assert family.appointments[0]["patient_id"] == 2
    assert not any("For whom" in text for _, text in seen(chat))


def test_for_whom_is_asked_once(chat, family, service):
    r = chat("book for a family member, fever")
    assert "For whom" in r.json()["reply"]["text"]
    assert titles(r) == ["Ravi Patient (Self)", "Kavya Patient (Daughter)", "Arun Patient (Son)"]
    r = chat(quick_reply_id="bk_patient_3")
    assert doctor_ids(r) == [10, 11]
    r = chat(action=select(r, 11))
    _, r = choose_slot(chat, r)
    r = chat(quick_reply_id="bk_ins_INSURED")
    chat(action=tap(r, "confirm"))
    assert family.appointments[0]["patient_id"] == 3
    assert sum("For whom" in text for _, text in seen(chat)) == 1


def test_stranger_cannot_be_chosen(chat, family):
    chat("book for a family member")
    assert_error(chat(quick_reply_id="bk_patient_50"), 403, "FORBIDDEN_PATIENT")


def test_family_member_who_is_not_registered(chat, family):
    r = chat("book for my mother")
    assert "not registered" in r.json()["reply"]["text"] and len(titles(r)) == 3


def test_insurance_of_one_person_is_not_used_for_another(chat, family, service):
    family.policies = [(1, "Star Health", date(2099, 1, 1))]
    r = chat(action=select(chat("fever"), 11))
    _, r = choose_slot(chat, r)
    chat(action=tap(r, "change"))
    chat(quick_reply_id="bk_change_patient")
    assert INSURANCE_QUESTION in chat(quick_reply_id="bk_patient_2").json()["reply"]["text"]


# ── other ──

def test_change_menu_and_stop(chat, agent, fake_db, service):
    _, r = to_confirm(chat)
    assert titles(chat("change")) == ["Doctor", "Date and time", "Reason", "Insurance", "Patient"]
    assert "Other" in titles(chat(quick_reply_id="bk_change_reason"))
    assert cards(chat("back pain"))[0]["reason"] == "Back pain"
    assert "Nothing was booked" in chat("cancel").json()["reply"]["text"]
    assert chat(action=tap(r, "confirm")).json()["intent"] == "CARD_OUTDATED" and fake_db.appointments == []


def test_old_confirm_card_does_not_book(chat, agent, fake_db, service):
    _, old = to_confirm(chat)
    new = chat("book appointment")
    r = chat(action=tap(old, "confirm"))
    assert cards(new)[0]["type"] == cards(r)[0]["type"] == "confirm_booking" and fake_db.appointments == []


@pytest.mark.parametrize("text", ["visiting hours", "show my bill", "do you accept insurance"])
def test_questions_in_between_keep_the_booking(chat, agent, fake_db, service, text):
    _, r = to_confirm(chat)
    chat(text)
    assert len(agent.calls) == 1
    assert cards(chat(action=tap(r, "confirm")))[0]["type"] == "booking_confirmed"


def test_next_booking_starts_empty(chat, agent, fake_db, service):
    _, r = to_confirm(chat)
    chat(action=tap(r, "confirm"))
    assert departments(chat("book appointment"))
    assert fake_db.flows[1]["data"] == {}


def test_cancer_is_not_read_as_cancel(chat, agent, mine):
    """The agent's spelling correction turns the one into the other."""
    r = chat("I have cancer")
    assert "For whom" not in text_of(r) and all(c["type"] == "doctor_list" for c in cards(r))


# ── health records, discharge summaries and X-rays ──

def lab(value="13.5", **extra):
    return {"test_name": "Complete Blood Count", "test_parameter": "Hemoglobin", "result_value": value, "unit": "g/dL",
            "reference_range": "12-16", "result_date": date(2026, 12, 1), **extra}


@pytest.fixture
def records(fake_db, agent, family):
    fake_db.records = {
        ("lab", 1): [lab()], ("lab", 2): [lab("11.1")], ("lab", 50): [lab("99.9")],
        ("prescriptions", 1): [{"medication": "Paracetamol", "dosage": "500mg", "frequency": "BD", "duration": "3 Days",
                                "instructions": None, "prescription_date": date(2026, 12, 1)}],
        ("diagnoses", 1): [{"diagnosis_name": "Viral fever", "diagnosis_date": date(2026, 12, 1)}],
        ("admissions", 1): [{"admission_number": "A1", "reason_for_admission": "Dengue",
                             "admission_date": date(2026, 11, 1), "discharge_date": date(2026, 11, 5)}],
        ("discharge_summaries", 1): [{"summary_id": 7, "discharge_date": date(2026, 11, 5)}],
        ("xrays", 1): [
            {"scan_id": 7, "scan_type": "Chest X-Ray", "review_status": "Confirmed", "radiologist_finding": "Clear lungs",
             "scan_date": date(2026, 12, 2), "has_image": True},
            {"scan_id": 8, "scan_type": "Chest X-Ray", "review_status": "Pending Review",
             "radiologist_finding": "Draft opinion", "scan_date": date(2026, 12, 3), "has_image": True},
            {"scan_id": 9, "scan_type": None, "review_status": None, "radiologist_finding": None, "scan_date": None,
             "has_image": False}],
    }
    return fake_db


@pytest.mark.parametrize("text, value", [
    ("show my lab results", "13.5 g/dL (reference range 12-16)"), ("my prescriptions", "500mg, BD, 3 Days"),
    ("my diagnosis", None), ("my hospital stays", "until 05-11-2026")])
def test_record_sections(chat, agent, records, text, value):
    r = chat(text)
    [card] = cards(r)
    [item] = card["items"]
    assert (card["type"], item.get("value")) == ("record_summary", value) and item["date"].startswith("2026-1")
    assert r.json()["reply"]["text"].endswith(": Ravi Patient") and agent.calls == []
    # What is on the card is not kept in the chat history.
    assert item["label"] not in str(seen(chat)) and str(value) not in str(seen(chat))


@pytest.mark.parametrize("body", [{"text": "my health records"}, {"text": "reports"}, {"text": "मेरी रिपोर्ट दिखाओ"},
                                  {"quick_reply_id": "btn_my_reports"}])
def test_record_menu(chat, agent, records, body):
    r = chat(**body)
    assert titles(r) == ["Lab results", "Prescriptions", "Diagnoses", "Hospital stays", "Discharge summaries", "X-rays"]
    r = chat(quick_reply_id=r.json()["reply"]["quick_replies"][0]["id"])
    assert cards(r)[0]["section"] == "lab" and agent.calls == []
    assert seen(chat)[-2] == ("user", "Lab results")


def test_discharge_summary_is_a_file_card(chat, agent, client, records, files):
    r = chat("discharge summary")
    [card] = cards(r)
    assert (card["type"], card["media_type"], card["date"]) == ("file", "application/pdf", "2026-11-05")
    assert card["expires_at"] and "waiting" not in r.json()["reply"]["text"]
    url = "/api/mobile/v1" + card["url"]
    assert client.get(url, headers=chat.headers).content == b"pdf"
    other = {"Authorization": f"Bearer {token_service.make_access_token(STRANGER, 50)}"}
    assert_error(client.get(url, headers=other), 404, "NOT_FOUND")


def test_summary_that_waits_for_approval(chat, agent, records):
    records.records = {("discharge_waiting", 1): True}
    r = chat("my discharge summary")
    assert "nothing on file" in r.json()["reply"]["text"] and "approval" in r.json()["reply"]["text"] and not cards(r)


def test_xrays_show_only_what_a_radiologist_confirmed(chat, agent, client, records, files):
    r = chat("show my x-ray")
    confirmed, waiting, old = cards(r)
    assert (confirmed["kind"], confirmed["note"]) == ("xray", "Clear lungs")
    assert waiting["note"] == "Not yet confirmed by a radiologist." and "Draft opinion" not in r.text
    assert old["items"] == [{"label": "X-Ray (no image on file)", "value": "Not yet confirmed by a radiologist."}]
    assert client.get("/api/mobile/v1" + confirmed["url"], headers=chat.headers).content == b"png"


def test_older_records_are_mentioned(chat, agent, records):
    records.records["lab", 1] = [lab(str(i)) for i in range(11)]
    r = chat("my lab results")
    assert len(cards(r)[0]["items"]) == 10 and "latest" in r.json()["reply"]["text"]


@pytest.mark.parametrize("text", ["my daughter's lab results", "show Kavya lab results"])
def test_records_of_a_family_member(chat, agent, records, text):
    r = chat(text)
    assert "Kavya Patient" in r.json()["reply"]["text"] and cards(r)[0]["items"][0]["value"].startswith("11.1")


def test_records_of_an_unclear_family_member_are_not_guessed(chat, agent, records):
    r = chat("lab results of a family member")
    assert cards(r) == [] and titles(r) == ["Kavya Patient", "Arun Patient"]
    r = chat("show lab results of my mother")
    assert cards(r) == [] and "not registered" in r.json()["reply"]["text"]


@pytest.mark.parametrize("section", ["menu", "lab", "rx", "dx", "stay", "ds", "xray"])
def test_records_of_a_stranger_are_refused(chat, agent, records, section):
    assert_error(chat(quick_reply_id=f"rec_{section}_50"), 403, "FORBIDDEN_PATIENT")
    assert_error(chat("my records", patient_id=50), 403, "FORBIDDEN_PATIENT")


def test_records_of_a_family_member_with_another_phone(chat, agent, records):
    records.records["lab", 3] = [lab("10.0")]
    r = chat("my lab results", patient_id=3)
    assert cards(r)[0]["items"][0]["value"].startswith("10.0") and agent.calls == []


@pytest.mark.parametrize("button", ["btn_xray_50", "btn_send_xray_image_50", "btn_view_rad_report_50",
                                    "btn_send_discharge_pdf_50", "btn_report_50"])
def test_agent_buttons_for_one_record_stay_with_the_patient(chat, agent, records, button):
    r = chat(quick_reply_id=button)
    assert r.json()["intent"] == "HEALTH_RECORDS" and agent.calls == []


def test_records_listed_by_the_agent_become_cards(chat, agent, records):
    agent.answers = [{"response": "AI finding: opacity", "intent": "MY_REPORTS",
                      "interactive_buttons": [{"id": "btn_view_rad_report_8", "title": "x"}]}]
    r = chat("something else")
    assert "opacity" not in r.text and cards(r)[0]["kind"] == "xray"


@pytest.mark.parametrize("text", ["how much is an x-ray", "lab timings", "what should I prepare for a blood test",
                                  "my medicine gives me trouble"])
def test_questions_about_tests_are_not_requests_for_records(chat, agent, records, text):
    assert chat(text).json()["intent"] != "HEALTH_RECORDS"


def test_emergency_wins_over_records(chat, agent, records):
    agent.answers = [EMERGENCY]
    assert chat("show my x-ray, he is unconscious").json()["reply"]["text"] == EMERGENCY["response"]


def test_records_do_not_disturb_a_booking(chat, agent, records, service):
    chat("cardiology")
    chat("Sanjay")
    assert cards(chat("show my lab results"))[0]["section"] == "lab"
    r = chat("x-ray checkup")  # the reason that was asked for
    assert picker(r) and records.flows[1]["data"]["visit_reason"] == "X-ray checkup"
