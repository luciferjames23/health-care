"""
Tests for the appointment "Reason for Visit" (agent/reason_for_visit.py and
agent_service.resolve_reason_for_visit): the stored/displayed reason must be a concise
complaint, never the patient's raw sentence.

Offline (no DB / network):  cd backend && python -m pytest tests -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.reason_for_visit import clean_reason_for_visit, MAX_REASON_WORDS  # noqa: E402
import agent.agent_service as agent_service  # noqa: E402
import agent.message_normalizer as message_normalizer  # noqa: E402


# ---------------------------------------------------------------------------
# Cleaner: valid structured values (as returned by the LLM's medical_reason field)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("value,expected", [
    ("fever", "Fever"),
    ("headache", "Headache"),
    ("stomach pain, vomiting", "Stomach pain, vomiting"),
    ("diabetes follow-up", "Diabetes follow-up"),
    ("ECG review", "ECG review"),                 # acronyms are not lower-cased
    (["fever", "cough"], "Fever, cough"),         # symptom lists
    ("Symptoms: fever, cough", "Fever, cough"),   # legacy rule-based label
    ("  knee pain.  ", "Knee pain"),
    ("🤒 fever!!", "Fever"),                       # emoji / punctuation stripped
    ("**Fever**", "Fever"),                       # WhatsApp markup stripped
    ("காய்ச்சல்", "காய்ச்சல்"),                     # Indic scripts kept intact (combining marks)
])
def test_clean_valid_reasons(value, expected):
    assert clean_reason_for_visit(value) == expected


# ---------------------------------------------------------------------------
# Cleaner: unusable values fall back (None -> caller keeps its existing default)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("value", [
    None, "", "   ", "null", "None", "N/A", 12345, "🙂🙂", "...",
    "book appointment", "tomorrow", "today",
    "I have fever. I want to book an appointment tomorrow.",
    "So basically I have been feeling unwell for many days and cannot sleep at night",
    "x" * 80,
])
def test_clean_rejects_unusable_values(value):
    assert clean_reason_for_visit(value) is None


def test_word_cap_boundary():
    assert clean_reason_for_visit(" ".join(["pain"] * MAX_REASON_WORDS)) is not None
    assert clean_reason_for_visit(" ".join(["pain"] * (MAX_REASON_WORDS + 1))) is None


# ---------------------------------------------------------------------------
# resolve_reason_for_visit: router-extracted reason first, raw words only when concise
# ---------------------------------------------------------------------------
def test_resolve_prefers_llm_structured_reason():
    route = {"medical_reason": "stomach pain, vomiting", "symptoms": ["vomiting"]}
    msg = "My stomach hurts and I'm vomiting, need a doctor tomorrow"
    assert agent_service.resolve_reason_for_visit(route, msg) == "Stomach pain, vomiting"


def test_resolve_falls_back_to_symptoms_when_reason_missing():
    route = {"medical_reason": None, "symptoms": ["fever", "cough"]}
    assert agent_service.resolve_reason_for_visit(route, "I have fever and cough, book for tomorrow please") == "Fever, cough"


def test_resolve_never_returns_raw_sentence():
    msg = "I have fever. I want to book an appointment tomorrow."
    assert agent_service.resolve_reason_for_visit({}, msg) is None
    assert agent_service.resolve_reason_for_visit(None, msg) is None


def test_resolve_accepts_short_direct_answer():
    assert agent_service.resolve_reason_for_visit({}, "knee pain") == "Knee pain"


def test_resolve_handles_malformed_llm_output():
    route = {"medical_reason": {"unexpected": "object"}, "symptoms": 42}
    # Must not raise, and malformed structures are never stored as a reason.
    assert agent_service.resolve_reason_for_visit(route, "I have fever. I want to book an appointment tomorrow.") is None
    assert agent_service.resolve_reason_for_visit(route, "knee pain") == "Knee pain"


# ---------------------------------------------------------------------------
# Rule-based path (used when the LLM is unavailable): normaliser symptoms -> clean reason
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("message,expected", [
    ("I have fever. I want to book an appointment tomorrow.", "Fever"),
    ("I have a severe headache since two days, book me an appointment", "Headache"),
    ("எனக்கு காய்ச்சல் உள்ளது", "Fever"),
    ("मुझे बुखार है, कल डॉक्टर से मिलना है", "Fever"),
])
def test_rule_based_reason_from_normalizer(message, expected):
    interp = message_normalizer.normalize_patient_message(message)
    assert (clean_reason_for_visit(interp.symptoms) or clean_reason_for_visit(interp.medical_reason)) == expected
