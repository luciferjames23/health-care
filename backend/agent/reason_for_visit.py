"""
reason_for_visit.py
===================
Validation and normalisation for the appointment "Reason for Visit".

The reason itself is extracted upstream (the LLM router's structured `medical_reason`
field, or the rule-based symptom extractor when the LLM is unavailable). This module
only validates and normalises a candidate value so that what gets stored and shown is
always a short complaint ("Fever", "Stomach pain, vomiting") and never a raw sentence.

A candidate that is not usable returns None, so callers keep their existing default
("General Consultation" / "General Checkup").
"""

import re
import unicodedata
from typing import Optional

# A concise complaint is at most a few words; anything longer is a sentence, not a reason.
MAX_REASON_WORDS = 6
MAX_REASON_CHARS = 60

# Zero-width joiners are required to render Indic scripts correctly; keep them.
_KEEP_FORMAT_CHARS = {"‌", "‍"}
# WhatsApp formatting markers and quotes that must never be stored.
_MARKUP_CHARS = set("*_~`\"“”‘’<>[]{}|\\#@$%^=+")
_NULL_VALUES = {"null", "none", "n/a", "na", "nil", "unknown", "-"}
# Legacy rule-based label prefix ("Symptoms: fever").
_LABEL_PREFIX = re.compile(r"^\s*(symptoms?|reason(\s+for\s+visit)?|complaint)\s*:\s*", re.IGNORECASE)


def _strip_symbols(text: str) -> str:
    out = []
    for ch in text:
        if ch in _KEEP_FORMAT_CHARS:
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        # S* = symbols (emoji, arrows, math, currency); C* = control/format/unassigned.
        if cat.startswith("S") or cat.startswith("C") or ch in _MARKUP_CHARS:
            out.append(" ")
            continue
        out.append(ch)
    return "".join(out)


def clean_reason_for_visit(value) -> Optional[str]:
    """
    Returns a normalised reason (trimmed, symbols removed, first letter capitalised),
    or None when the value is empty, too long to be a concise reason, a menu command,
    or a date/time expression.
    """
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = ", ".join(v.strip() for v in value if isinstance(v, str) and v.strip())
    if not isinstance(value, str):
        return None  # malformed structured output (dict, number, ...)
    text = value

    text = _LABEL_PREFIX.sub("", text)
    text = _strip_symbols(text)
    text = re.sub(r"\s+", " ", text).strip(" .,;:!?-'‌‍")
    text = re.sub(r"\s+([,;])", r"\1", text)

    if not text or text.lower() in _NULL_VALUES:
        return None
    if not any(ch.isalpha() for ch in text):
        return None
    if len(text) > MAX_REASON_CHARS or len(text.split()) > MAX_REASON_WORDS:
        return None

    import agent.entity_extractor as entity_extractor
    if entity_extractor.is_command_phrase(text) or entity_extractor.is_date_or_time_expression(text):
        return None

    return text[0].upper() + text[1:]
