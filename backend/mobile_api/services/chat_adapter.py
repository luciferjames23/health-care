"""AI chat for the mobile app (contract #20-21): a thin layer over the WhatsApp agent.

The agent (agent/agent_service.py) is called unchanged. This module adds what the app needs:
  - one conversation per (account phone, patient), channel MOBILE_APP, closed after 24 h idle;
  - the patient chosen in the app is pinned before every turn, so the agent never asks for or
    switches to another family member;
  - booking, paying and editing people are handed over to the app's own screens. The agent's
    payments are simulated and would be stored as SUCCESS although nobody paid;
  - booking ids typed by the user must belong to the account (the agent does not check this).
"""
import logging
import re
import threading
import time
import weakref
from typing import Any, Dict, List, Optional, Tuple

import utils.cache_service as cache_service
from mobile_api.errors import CHAT_FAILED, FORBIDDEN_PATIENT, MobileError
from mobile_api.services import db, patient_scope, repo
from utils.phone_utils import to_meta_digits

logger = logging.getLogger("mobile_api")

LANGUAGES = {"en": "ENGLISH", "ta": "TAMIL", "hi": "HINDI", "te": "TELUGU",
             "ml": "MALAYALAM", "kn": "KANNADA", "ur": "URDU"}
TURN_WAIT_SECONDS = 30

FAILED_MESSAGE = ("Sorry, the assistant is not available right now. Please try again. "
                  "In an emergency, call 108 or 112.")
FILES_NOTE = ("Files cannot be opened in the app yet. Please ask the hospital reception "
              "for a copy.")

EMERGENCY_INTENTS = {"EMERGENCY", "EMERGENCY_GUIDANCE"}
BOOKING_INTENTS = {"BOOK_APPOINTMENT", "DEPENDENT_PATIENT", "APPOINTMENT_CONFIRMATION"}
PEOPLE_INTENTS = {"PATIENT_IDENTIFICATION", "REGISTER_PATIENT", "PATIENT_REGISTRATION"}
PAYMENT_STATES = {"PAYMENT_METHOD_REQUIRED", "MOCK_PAYMENT_PROMPT"}

# kind -> (intent returned to the app, message)
HANDOFF = {
    "book": ("BOOK_APPOINTMENT",
             "To book an appointment, please open the Appointments section of the app. "
             "You can choose the doctor, date and time there."),
    "pay": ("BILLING_AND_PAYMENTS",
            "Payments cannot be made in this chat. Please pay at the hospital billing desk."),
    "people": ("PATIENT_PROFILE",
               "To change patient details, switch patient or add a family member, please use the "
               "Family section of the app."),
}

_BOOK_BUTTONS = ("btn_book_appt", "btn_book_another", "btn_confirm_appt", "btn_confirm_booking", "btn_self")
_PEOPLE_BUTTONS = (
    "patient_profile_select:", "btn_select_pat", "btn_switch_patient", "btn_new_patient", "btn_first_time",
    "btn_existing", "btn_retry_patient_id", "btn_pre_reg", "btn_confirm_reg", "btn_edit_reg", "btn_back_reg",
    "btn_g_", "btn_gender_", "btn_change_profile", "btn_update_", "btn_change_name", "btn_change_phone",
    "btn_change_gender", "btn_change_dob",
)
_LANGUAGE_BUTTONS = ("btn_lang_", "btn_change_language", "btn_cat_voice_lang")  # the app sets the language

_PAY_TEXT = re.compile(
    r"^\s*((make|confirm)\s+payment|pay(ment)?(\s+(now|fee|fees|rs|my|the|bill|billing|at|by|with|via|₹|\d).*)?"
    r"|g(oogle)?\s*pay(ment)?|phone\s*pe|paytm|upi|net\s*banking)\s*[.!]?\s*$", re.I)
_BOOK_TEXT = re.compile(
    r"\b(book|schedule|fix|reserve)\b.*\b(appointments?|appt|consultation|slot|doctor|dr|visit|for my)\b"
    r"|\b(make|take|need|want)\s+(an?\s+)?(appointment|appt)\b|^\s*(book|booking|appointment)\s*$", re.I)
_PEOPLE_TEXT = re.compile(
    r"\b(switch|change|select)\s+(the\s+)?(patient|profile)\b|\bregister\b.*\bpatient\b|^\s*new patient\s*$"
    r"|\b(change|update|edit|correct)\s+(my\s+)?(profile|name|phone|mobile|number|gender|dob|date of birth)\b", re.I)

_BOOKING_REF = re.compile(r"\b(?:APT[\s-]*\d+|BK\d+|TEST_BK_\w+)\b", re.I)
_BARE_NUMBER = re.compile(r"(?<![\w/-])\d{4,8}(?![\w/-])")


# ─── Agent access (imported on first use: it is large, and a broken import must only break chat) ───

def _agent():
    import agent.agent_service as agent_service
    return agent_service


def _states():
    import agent.state_manager as state_manager
    return state_manager


def _is_emergency(text: str) -> bool:
    import agent.intent_detector as intent_detector
    return intent_detector.detect_intent(text, "GREETING") in EMERGENCY_INTENTS


def _is_medical_advice(text: str, language: str) -> bool:
    import agent.safety_service as safety_service
    return bool(safety_service.check_medical_safety(text, language))


def _normalized(text: str) -> str:
    """The agent also reads this spelling-corrected form, so the checks here must as well."""
    import agent.message_normalizer as message_normalizer
    return message_normalizer.normalize_patient_message(text, {}).normalized_message


# ─── One turn at a time per conversation ─────────────────────────────────────

class _Lock:
    def __init__(self):
        self.lock = threading.Lock()


_locks: "weakref.WeakValueDictionary[str, _Lock]" = weakref.WeakValueDictionary()
_locks_guard = threading.Lock()


def _lock_for(key: str) -> _Lock:
    with _locks_guard:
        holder = _locks.get(key)
        if holder is None:
            holder = _locks[key] = _Lock()
        return holder


# ─── Conversation and state ──────────────────────────────────────────────────

def _code_prefix(phone: str, patient_id: int) -> str:
    # The digits must come first: the agent reads the phone from the first long number in the code.
    return f"APP_{to_meta_digits(phone)}_{patient_id}_"


def _open_conversation(phone: str, patient_id: int, language: str) -> Tuple[int, str]:
    prefix = _code_prefix(phone, patient_id)
    with db.transaction() as cur:
        repo.lock_phone(cur, phone)
        current = repo.chat_active(cur, prefix)
        if current is not None:
            if not current["idle"]:
                return current["id"], current["conversation_code"]
            repo.chat_close(cur, current["id"])
        code = f"{prefix}{int(time.time())}"
        return repo.chat_create(cur, code, patient_id, phone, language), code


def _pin(state: Dict[str, Any], patient_id: int, language: str) -> Dict[str, Any]:
    state["patient_id"] = state["selected_patient_id"] = state["primary_patient_id"] = patient_id
    state.setdefault("entities", {})["patient_id"] = patient_id
    state["dependent_patient_id"] = None
    state["patient_identification_stage"] = "COMPLETED"
    state["language"] = language
    return state


def _reset_state(code: str, patient_id: int, language: str) -> None:
    """Forget a half-finished booking or payment so that a later "yes" cannot complete it."""
    states = _states()
    state = states.get_default_state()
    state["conversation_id"] = code
    states.save_conversation_state(code, _pin(state, patient_id, language))


# ─── What must not reach the agent ───────────────────────────────────────────

def _handoff_for(button: Optional[str], text: str) -> Optional[str]:
    if button:
        button = button.lower()
        if button.startswith("btn_pay_"):
            return "pay"
        if button.startswith(_BOOK_BUTTONS):
            return "book"
        return "people" if button.startswith(_PEOPLE_BUTTONS) else None
    for candidate in (text, _normalized(text)):
        for kind, pattern in (("pay", _PAY_TEXT), ("people", _PEOPLE_TEXT), ("book", _BOOK_TEXT)):
            if pattern.search(candidate):
                return kind
    return None


def _references(text: str, button: Optional[str], awaiting_booking_id: bool) -> List[str]:
    """Booking ids and appointment numbers the agent could pick up from this message."""
    found = [re.sub(r"[\s-]", "", m) for m in _BOOKING_REF.findall(text)]
    found += [n for n in _BARE_NUMBER.findall(text) if awaiting_booking_id or not re.match(r"(19|20)\d\d$", n)]
    match = re.match(r"btn_(?:appt|cancel_existing|reschedule_existing|exec_cancel|confirm_cancel)_(.+)$",
                     button or "", re.I)
    if match:
        found.append(match.group(1).replace("-", ""))
    return [f.upper() for f in found]


def _check_references(references: List[str], account_ids) -> None:
    if not references:
        return
    with db.transaction() as cur:
        owners = repo.appointment_owners(cur, references)
    if owners - set(account_ids):
        raise MobileError(403, FORBIDDEN_PATIENT, "You cannot access this appointment")


# ─── Converting the agent's answer ───────────────────────────────────────────

def _quick_replies(buttons: Any) -> List[Dict[str, str]]:
    replies, seen = [], set()
    for b in buttons if isinstance(buttons, list) else []:
        if not isinstance(b, dict) or not b.get("id") or not b.get("title"):
            continue
        button_id = str(b["id"])
        if button_id in seen or button_id.lower().startswith(("btn_pay_",) + _PEOPLE_BUTTONS + _LANGUAGE_BUTTONS):
            continue
        seen.add(button_id)
        replies.append({"id": button_id, "title": str(b["title"])})
    return replies


def _convert(result: Dict[str, Any], state: Dict[str, Any], patient: Dict[str, Any]) -> Tuple[str, str, List[Dict[str, str]], bool]:
    """Returns (text, intent, quick_replies, reset_state)."""
    text = result["response"]
    intent = str(result.get("intent") or "UNKNOWN")
    buttons = result.get("interactive_buttons")
    if intent in EMERGENCY_INTENTS:
        return text, intent, _quick_replies(buttons), False

    if state.get("selected_patient_id") not in (None, patient["id"]):
        # The agent switches patient when a message contains another family member's first name,
        # even in "Dr. Ravi timings". This answer is then about the wrong person.
        name = patient.get("first_name") or "the selected patient"
        return (f"This chat is about {name}. To ask about another family member, please choose them in the app. "
                f"If you did not mean a family member, please ask again without the name.",
                HANDOFF["people"][0], [], True)

    ids = [str(b.get("id", "")).lower() for b in buttons or [] if isinstance(b, dict)]
    paying = (any(i.startswith("btn_pay_") and i != "btn_pay_bill" for i in ids)
              or state.get("conversation_state") in PAYMENT_STATES)
    if paying or intent in BOOKING_INTENTS:
        kind = "book" if intent in BOOKING_INTENTS else "pay"
        handoff_intent, message = HANDOFF[kind]
        # Keep useful advice (e.g. which department to see), but never a payment request.
        return (message if paying else f"{text}\n\n{message}"), handoff_intent, [], True
    if (intent in PEOPLE_INTENTS or state.get("profile_update_field")
            or any(i.startswith("btn_select_pat") for i in ids)):
        handoff_intent, message = HANDOFF["people"]
        return message, handoff_intent, [], True
    if result.get("media_document") or result.get("media_image"):
        text = f"{text}\n\n{FILES_NOTE}"
    return text, intent, _quick_replies(buttons), False


def _record_turn(conversation_id: int, after_id: int, patient_text: str, reply: str, language: str,
                 intent: str) -> None:
    """Make the stored messages match what the user wrote and saw. The agent does not log button
    taps, and logs its own text even when the app showed a handover instead."""
    with db.transaction() as cur:
        rows = repo.chat_messages_after(cur, conversation_id, after_id)
        wanted = {"PATIENT": patient_text, "AI_AGENT": reply}
        kept: Dict[str, int] = {}
        for row in rows:
            if row["message_text"] == wanted.get(row["sender_type"]):
                kept[row["sender_type"]] = row["id"]
        repo.chat_hide(cur, [r["id"] for r in rows if r["sender_type"] in wanted and r["id"] not in kept.values()])
        if "PATIENT" not in kept:
            repo.chat_add(cur, conversation_id, "PATIENT", patient_text, language, intent, before=rows)
        if "AI_AGENT" not in kept:
            repo.chat_add(cur, conversation_id, "AI_AGENT", reply, language, intent)


# ─── Public API ──────────────────────────────────────────────────────────────

def send_message(phone: str, patient_id: int, text: Optional[str], quick_reply_id: Optional[str],
                 language: str) -> Dict[str, Any]:
    account = patient_scope.assert_patient_access(phone, patient_id)
    patient = next(r for r in account.rows if r["id"] == patient_id)
    if not patient["direct_match"]:
        # The agent finds patients by phone number, so it would answer with the guardian's record.
        raise MobileError(409, CHAT_FAILED, "Chat is not available for this family member, because they are "
                                            "registered with a different phone number.")
    lock = _lock_for(_code_prefix(phone, patient_id))
    if not lock.lock.acquire(timeout=TURN_WAIT_SECONDS):
        raise MobileError(409, CHAT_FAILED, "Please wait for the previous answer.")
    try:
        return _turn(phone, patient, account.ids, text, quick_reply_id, LANGUAGES[language])
    except MobileError:
        raise
    except Exception:
        logger.exception("Mobile chat failed")
        raise MobileError(502, CHAT_FAILED, FAILED_MESSAGE) from None
    finally:
        lock.lock.release()


def _turn(phone: str, patient: Dict[str, Any], account_ids, text: Optional[str], button: Optional[str],
          language: str) -> Dict[str, Any]:
    patient_id = patient["id"]
    if not button and text and re.match(r"\s*(btn_|PATIENT_PROFILE_SELECT:)", text, re.I):
        button = text.strip()  # the agent treats such text as a button tap
    conversation_id, code = _open_conversation(phone, patient_id, language)
    states = _states()
    state = states.get_conversation_state(code)
    if not text or text.strip() == button:
        text = next((str(b["title"]) for b in state.get("interactive_buttons") or []
                     if isinstance(b, dict) and b.get("id") == button and b.get("title")), "Selected an option")

    awaiting = "AWAITING_BOOKING_ID" in (state.get("pending_stage"), state.get("previous_question"))
    remembered = str((state.get("entities") or {}).get("booking_id") or "").replace("-", "").upper()
    _check_references(_references(text, button, awaiting) + ([remembered] if remembered else []), account_ids)

    emergency = not button and _is_emergency(text)
    handoff = None
    if not emergency and (button or not _is_medical_advice(text, language)):
        handoff = _handoff_for(button, text)

    with db.transaction() as cur:
        after_id = repo.chat_last_message_id(cur, conversation_id)

    if handoff:
        intent, reply = HANDOFF[handoff]
        quick_replies, reset = [], True
    else:
        states.save_conversation_state(code, _pin(state, patient_id, language))

        def ask(interactive_id):
            answer = _agent().process_agent_message(
                conversation_code=code, patient_code=patient["patient_code"], message_text=text,
                language_override=language, interactive_id=interactive_id)
            if not isinstance(answer, dict) or not str(answer.get("response") or "").strip():
                raise RuntimeError("the agent returned no response")
            return answer

        result = ask(button)
        if emergency and result.get("intent") not in EMERGENCY_INTENTS:
            # e.g. "severe chest pain, book appointment" opens the booking menu in the agent.
            result = ask("btn_emergency")
        reply, intent, quick_replies, reset = _convert(result, states.get_conversation_state(code), patient)

    if reset:
        _reset_state(code, patient_id, language)
    _record_turn(conversation_id, after_id, text, reply, language, intent)
    if intent in ("CANCEL_APPOINTMENT", "RESCHEDULE_APPOINTMENT"):
        cache_service.invalidate_cache("mobile_dates_")
    return {"reply": {"text": reply, "quick_replies": quick_replies, "attachments": []}, "intent": intent}


_ROLES = {"PATIENT": "user", "AI_AGENT": "assistant"}


def history(phone: str, patient_id: int, limit: int) -> List[Dict[str, Any]]:
    patient_scope.assert_patient_access(phone, patient_id)
    with db.transaction() as cur:
        rows = repo.chat_history(cur, _code_prefix(phone, patient_id), limit)
    return [{"id": r["id"], "role": _ROLES.get(r["sender_type"], "staff"), "text": r["message_text"],
             "created_at": r["created_at"].isoformat() if r["created_at"] else None} for r in rows]
