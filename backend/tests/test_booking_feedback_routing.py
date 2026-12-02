"""
Regression tests for booking-confirmation and feedback routing:
- explicit feedback requests are not swallowed by an active booking workflow
- symptom keywords only match at word starts ("back" must not fire on "feedback")
- confirmation prompts have real translations (no "I didn't quite catch that" fallback)
- Cancel on the confirmation card releases the conversation from the confirmation stage

Pure-logic tests; no DB or network:  cd backend && python -m pytest tests -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent.intent_detector as intent_detector  # noqa: E402
import agent.intent_router as intent_router  # noqa: E402
import agent.language_service as language_service  # noqa: E402
import agent.agent_service as agent_service  # noqa: E402


# ---------------------------------------------------------------------------
# Intent detection inside an active booking workflow
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "I want to give feedback.",
    "i want to give feedback",
    "feedback",
    "I would like to share feed back",
    "btn_cat_feedback",
    "நான் கருத்து சொல்ல வேண்டும்",
    "मुझे प्रतिक्रिया देनी है",
])
def test_explicit_feedback_leaves_active_booking(text):
    assert intent_detector.detect_intent(text, "BOOK_APPOINTMENT") == "FEEDBACK"


@pytest.mark.parametrize("text", [
    "what is the rate for consultation",
    "my complaint is fever",
    "I have back pain",
    "tomorrow",
    "10 am",
])
def test_booking_replies_stay_in_booking(text):
    assert intent_detector.detect_intent(text, "BOOK_APPOINTMENT") == "BOOK_APPOINTMENT"


def test_cancel_still_switches_from_booking():
    assert intent_detector.detect_intent("cancel my appointment", "BOOK_APPOINTMENT") == "CANCEL_APPOINTMENT"


def test_fresh_feedback_intent_unchanged():
    assert intent_detector.detect_intent("I want to give feedback", None) == "FEEDBACK"


# ---------------------------------------------------------------------------
# Symptom -> department mapping
# ---------------------------------------------------------------------------
def _dept(text):
    return intent_router.map_symptom_to_department(text)[0]


@pytest.mark.parametrize("text", [
    "I want to give feedback",
    "I was asking about timings",
    "book the earliest appointment",
    "this year",
    "near the hospital",
    "go ahead",
    "legal documents",
    "kidney stone",
    "relationship",
])
def test_no_symptom_inside_unrelated_words(text):
    assert _dept(text) is None


@pytest.mark.parametrize("text,dept", [
    ("I have back pain", "Orthopedics"),
    ("backache", "Orthopedics"),
    ("my legs hurt", "Orthopedics"),
    ("both ears pain", "ENT"),
    ("earache", "ENT"),
    ("breathless at night", "Cardiology"),
    ("coughing", "General Medicine"),
    ("influenza", "General Medicine"),
    ("i have fever", "General Medicine"),
    ("skin rash", "Dermatology"),
])
def test_real_symptoms_still_map(text, dept):
    assert _dept(text) == dept


def test_child_booking_routes_to_pediatrics():
    assert intent_router.map_symptom_to_department("my son has fever", is_child=True)[0] == "Pediatrics"


# ---------------------------------------------------------------------------
# Confirmation prompts
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("key", ["CONFIRM_APPOINTMENT_PROMPT", "CHANGE_DETAILS_PROMPT"])
@pytest.mark.parametrize("lang", ["ENGLISH", "TAMIL", "HINDI", "TELUGU", "MALAYALAM", "KANNADA", "URDU"])
def test_confirmation_prompts_are_translated(key, lang):
    text = language_service.translate_response(key, lang)
    assert text and text != "I didn't quite catch that."
    assert text == language_service.BOOKING_CONFIRMATION_PROMPTS[key][lang]


# ---------------------------------------------------------------------------
# Discarding a booking awaiting confirmation
# ---------------------------------------------------------------------------
def test_discard_pending_booking_releases_confirmation_stage():
    state = {
        "intent": "BOOK_APPOINTMENT",
        "confirmation_pending": True,
        "confirmation_details": {"doctor": "Dr. X"},
        "conversation_state": "CONFIRMATION_PENDING",
        "booking_stage": agent_service.conversation_stages.Stage.AWAITING_CONFIRMATION.value,
        "entities": {"doctor_id": 1015, "appointment_date": "2026-12-03"},
    }
    resp, buttons = agent_service.discard_pending_booking(state)

    assert resp == "Appointment booking cancelled. How else can I help you today?"
    assert [b["id"] for b in buttons] == ["btn_book_appt", "btn_hosp_info"]
    assert state["confirmation_pending"] is False
    assert state["confirmation_details"] == {}
    assert state["intent"] == "GREETING"
    assert state["conversation_state"] == "ACTIVE"
    assert state["booking_stage"] is None
    assert state["interactive_buttons"] == buttons


def test_discard_pending_booking_leaves_unrelated_stage_alone():
    state = {"confirmation_pending": True, "conversation_state": "PAYMENT_METHOD_REQUIRED", "booking_stage": "PAYMENT_PENDING"}
    agent_service.discard_pending_booking(state)
    assert state["conversation_state"] == "PAYMENT_METHOD_REQUIRED"
    assert state["booking_stage"] == "PAYMENT_PENDING"
