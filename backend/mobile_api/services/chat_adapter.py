"""AI chat for the mobile app (contract #20-21): a thin layer over the WhatsApp agent.

The agent (agent/agent_service.py) is called unchanged. This module adds what the app needs:
  - one conversation per (account phone, patient), channel MOBILE_APP, closed after 24 h idle;
  - the patient chosen in the app is pinned before every turn, so the agent never asks for or
    switches to another family member;
  - booking (chat_booking) and the patient's appointments (chat_appointments) are done here with cards,
    without the agent;
  - health records, discharge summaries and X-rays (chat_records) too, and hospital information, the front
    desk and call-back requests (chat_help);
  - bills, payments and insurance (chat_billing) as well. Nothing can be paid in the chat: the agent's payments
    are simulated and would be stored as SUCCESS although nobody paid;
  - editing people is not possible in the chat;
  - booking ids typed by the user must belong to the account (the agent does not check this).
"""
import logging
import re
import threading
import time
import traceback
import weakref
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from pydantic import TypeAdapter, ValidationError

import utils.cache_service as cache_service
from mobile_api.errors import CHAT_FAILED, FORBIDDEN_PATIENT, MobileError
from mobile_api.schemas import ChatCardOut
from mobile_api.services import (
    chat_appointments, chat_billing, chat_booking, chat_files, chat_help, chat_records, chat_routing, chat_texts, db,
    patient_scope, repo,
)
from mobile_api.services.chat_flow import Answer, Turn
from utils.phone_utils import to_meta_digits

logger = logging.getLogger("mobile_api")

LANGUAGES = {"en": "ENGLISH", "ta": "TAMIL", "hi": "HINDI", "te": "TELUGU",
             "ml": "MALAYALAM", "kn": "KANNADA", "ur": "URDU"}
TURN_WAIT_SECONDS = 30

FAILED_MESSAGE = ("Sorry, the assistant is not available right now. Please try again. "
                  "In an emergency, call 108 or 112.")

EMERGENCY_INTENTS = {"EMERGENCY", "EMERGENCY_GUIDANCE"}
BOOKING_INTENTS = {"BOOK_APPOINTMENT", "DEPENDENT_PATIENT", "APPOINTMENT_CONFIRMATION"}
PEOPLE_INTENTS = {"PATIENT_IDENTIFICATION", "REGISTER_PATIENT", "PATIENT_REGISTRATION"}
PAYMENT_STATES = {"PAYMENT_METHOD_REQUIRED", "MOCK_PAYMENT_PROMPT"}

PEOPLE_INTENT = "PATIENT_PROFILE"

_BOOK_BUTTONS = ("btn_book_appt", "btn_book_another", "btn_confirm_appt", "btn_confirm_booking", "btn_self")
_PEOPLE_BUTTONS = (
    "patient_profile_select:", "btn_select_pat", "btn_switch_patient", "btn_new_patient", "btn_first_time",
    "btn_existing", "btn_retry_patient_id", "btn_pre_reg", "btn_confirm_reg", "btn_edit_reg", "btn_back_reg",
    "btn_g_", "btn_gender_", "btn_change_profile", "btn_update_", "btn_change_name", "btn_change_phone",
    "btn_change_gender", "btn_change_dob",
)
_LANGUAGE_BUTTONS = ("btn_lang_", "btn_change_language", "btn_cat_voice_lang")  # the app sets the language
_VOICE_BUTTONS = ("btn_talk_ai", "btn_voice_feedback")  # the app sends no voice messages

_PAY_TEXT = re.compile(
    r"^\s*((make|confirm)\s+payment|pay(ment)?(\s+(now|fee|fees|rs|my|the|bill|billing|at|by|with|via|₹|\d).*)?"
    r"|g(oogle)?\s*pay(ment)?|phone\s*pe|paytm|upi|net\s*banking)\s*[.!]?\s*$", re.I)
_BOOK_TEXT = re.compile(
    r"\b(book|schedule|fix|reserve)\b.*\b(appointments?|appt|consultation|slot|doctor|dr|visit|for (?:my|our|an?|someone))\b"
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


def _languages():
    import agent.language_service as language_service
    return language_service


def _is_emergency(text: str) -> bool:
    import agent.intent_detector as intent_detector
    return intent_detector.detect_intent(text, "GREETING") in EMERGENCY_INTENTS or chat_routing.names_emergency(text)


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


def conversation_id(phone: str, patient_id: int) -> int:
    """For call-back requests from outside the chat. The caller has checked the access to the patient."""
    return _open_conversation(phone, patient_id, LANGUAGES["en"])[0]


def _pin(state: Dict[str, Any], patient_id: int, language: str) -> Dict[str, Any]:
    state["patient_id"] = state["selected_patient_id"] = state["primary_patient_id"] = patient_id
    state.setdefault("entities", {})["patient_id"] = patient_id
    state["dependent_patient_id"] = None
    state["patient_identification_stage"] = "COMPLETED"
    state["language"] = language
    return state


def _default_state(code: str, patient_id: int, language: str) -> Dict[str, Any]:
    """Forgets a half-finished booking or payment so that a later "yes" cannot complete it."""
    state = _states().get_default_state()
    state["conversation_id"] = code
    return _pin(state, patient_id, language)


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


# ─── Booking and appointments ────────────────────────────────────────────────

def _booking(turn: Turn, button: Optional[str], text: str, handoff: Optional[str]) -> Optional[Tuple[str, Answer]]:
    """(what the user chose or wrote, answer) for everything that belongs to booking an appointment."""
    if button and button.startswith("bk_"):
        return chat_booking.tapped_chip(turn, button)
    tapped = re.fullmatch(r"btn_(doc|dept)_(\d{1,9})", button or "", re.I)
    if tapped:
        choose = chat_booking.tapped_doctor if tapped.group(1).lower() == "doc" else chat_booking.tapped_department
        return choose(turn, int(tapped.group(2)))
    if button or handoff not in (None, "book"):
        return None
    answer = chat_booking.typed(turn, text, _normalized(text), handoff == "book")
    return (text, answer) if answer else None


def _appointments(turn: Turn, button: Optional[str], text: str, references: List[str],
                  handoff: Optional[str]) -> Optional[Tuple[str, Answer]]:
    """Like _booking, for the appointments the patient already has."""
    if handoff not in (None, "book") or (button and handoff):
        return None
    booking_ids: List[str] = []
    if references:
        with db.transaction() as cur:
            booking_ids = repo.appointment_booking_ids(cur, references)
    return chat_appointments.message(turn, button, text, "" if button else _normalized(text), references, booking_ids,
                                     to_book=handoff == "book")


# ─── Converting the agent's answer ───────────────────────────────────────────

def _quick_replies(buttons: Any, language: str) -> List[Dict[str, str]]:
    titles = _languages().MENU_BUTTON_TRANSLATIONS.get(language, {}) if language != "ENGLISH" else {}
    replies, seen = [], set()
    for b in buttons if isinstance(buttons, list) else []:
        if not isinstance(b, dict) or not b.get("id") or not b.get("title"):
            continue
        button_id, title = str(b["id"]), str(b["title"])
        if button_id == "btn_hosp_info" and title == "Main Menu":
            button_id = "btn_main_menu"  # the agent gives some of these the wrong id
        if button_id in seen or button_id.lower().startswith(
                ("btn_pay_",) + _PEOPLE_BUTTONS + _LANGUAGE_BUTTONS + _VOICE_BUTTONS):
            continue
        seen.add(button_id)
        if title.isascii():  # some titles are always English
            title = titles.get(button_id, title)
        replies.append({"id": button_id, "title": title})
    return replies


def _menu_title(button: str, language: str) -> str:
    """For the patient's own message, when the button was not one of the agent's last answer."""
    titles = _languages().MENU_BUTTON_TRANSLATIONS
    return titles.get(language, {}).get(button) or titles["ENGLISH"].get(button) or chat_booking.TAPPED


def _handoff_answer(kind: str, turn: Turn) -> Answer:
    if kind == "book":
        return chat_booking.start(turn)
    if kind == "pay":
        return chat_billing.pay(turn)
    return Answer(chat_texts.app_text(chat_texts.PEOPLE, turn.language), PEOPLE_INTENT, reset=True)


def _convert(result: Dict[str, Any], state: Dict[str, Any], turn: Turn, question: str) -> Answer:
    phone, patient, language = turn.phone, turn.patient, turn.language
    text = result["response"]
    intent = str(result.get("intent") or "UNKNOWN")
    buttons = result.get("interactive_buttons")
    if intent in EMERGENCY_INTENTS:
        # The agent's text stays complete: it has the phone numbers. Often it is only in English.
        if language != "ENGLISH" and not re.search(r"[^\W\d_a-zA-Z]", text):
            text = f"{_languages().translate_response('EMERGENCY_GUIDANCE', language)}\n\n{text}"
        return Answer(text, intent, _quick_replies(buttons, language))

    if state.get("selected_patient_id") not in (None, patient["id"]):
        # The agent switches patient when a message contains another family member's first name,
        # even in "Dr. Ravi timings". This answer is then about the wrong person.
        name = patient.get("first_name") or "the selected patient"
        return Answer(f"This chat is about {name}. To ask about another family member, please choose them in the "
                       f"app. If you did not mean a family member, please ask again without the name.",
                       PEOPLE_INTENT, reset=True)

    ids = [str(b.get("id", "")).lower() for b in buttons or [] if isinstance(b, dict)]
    mode = chat_appointments.offers_appointments(ids) or (
        {i: m for m, i in chat_appointments.INTENTS.items()}.get(intent) if any(i.startswith("btn_pay_") for i in ids)
        else None)
    if mode:  # the agent did not understand the question in the same way as chat_appointments
        return chat_appointments.start(turn, mode)
    section = chat_records.offers_records(ids)
    if section:
        return chat_records.show(turn, section, question)
    paying = (any(i.startswith("btn_pay_") and i != "btn_pay_bill" for i in ids)
              or state.get("conversation_state") in PAYMENT_STATES)
    if paying or intent in BOOKING_INTENTS:
        if paying:  # never show a payment request
            return _handoff_answer("book" if intent in BOOKING_INTENTS else "pay", turn)
        doctor_ids = [int(m.group(1)) for m in (re.fullmatch(r"btn_doc_(\d{1,9})", i) for i in ids) if m]
        if doctor_ids:
            return chat_booking.agent_doctors(turn, doctor_ids, text, question)
        # Without the agent's text: it can ask for something the patient has already told.
        return chat_booking.start(turn)
    if (intent in PEOPLE_INTENTS or state.get("profile_update_field")
            or any(i.startswith("btn_select_pat") for i in ids)):
        return _handoff_answer("people", turn)
    billing = chat_billing.instead_of(turn, intent, text, question)
    if billing:
        return billing
    text = chat_billing.with_counter(turn, chat_texts.translate(text, language))
    files = chat_files.attachments(phone, patient["id"], result)
    if files:
        text = f"{text}\n\n{chat_texts.app_text(chat_texts.FILE_READY, language)}"
    elif result.get("media_document") or result.get("media_image"):
        text = f"{text}\n\n{chat_texts.app_text(chat_texts.FILES, language)}"
    return Answer(text, intent, _quick_replies(buttons, language), attachments=files)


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
        # The agent's own text about bills has the amounts.
        repo.chat_hide(cur, [r["id"] for r in rows if r["sender_type"] in wanted and r["id"] not in kept.values()],
                       "Billing information, not kept" if intent == chat_billing.INTENT else None)
        if "PATIENT" not in kept:
            repo.chat_add(cur, conversation_id, "PATIENT", patient_text, language, intent, before=rows)
        if "AI_AGENT" not in kept:
            repo.chat_add(cur, conversation_id, "AI_AGENT", reply, language, intent)


# Not kept for the history: their links expire, and medical results stay in the hospital's own tables.
_NOT_KEPT = ("file", "record_summary")
_CARD = TypeAdapter(ChatCardOut)


def _save_cards(conversation_id: int, after_id: int, cards: List[Dict[str, Any]]) -> None:
    """The patient has the answer already, so a failure here must not look like a failed message."""
    cards = [{"type": c["type"], "row_count": c["row_count"]} if c["type"] in chat_billing.CARD_TYPES
             else _CARD.validate_python(c).model_dump(exclude_none=True) for c in cards if c["type"] not in _NOT_KEPT]
    if not cards:
        return
    try:
        with db.transaction() as cur:
            repo.chat_save_cards(cur, conversation_id, after_id, cards)
    except Exception as error:  # e.g. migration 059 was not run yet
        logger.error("Chat cards not saved: %s", type(error).__name__)


def _saved_cards(message_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    """Without those that an earlier version saved in a form that no longer fits."""
    try:
        with db.transaction() as cur:
            saved = repo.chat_cards(cur, message_ids)
    except Exception as error:
        logger.error("Chat cards not loaded: %s", type(error).__name__)
        return {}

    def fits(card: Any) -> bool:
        try:
            return bool(_CARD.validate_python(card))
        except ValidationError:
            logger.warning("A saved chat card does not fit any more")
            return False
    return {message_id: [c for c in cards if fits(c)] for message_id, cards in saved.items()}


def _reply(answer: Answer) -> Dict[str, Any]:
    return {"reply": {"text": chat_texts.plain(answer.text), "quick_replies": answer.quick_replies,
                      "cards": answer.cards, "attachments": answer.attachments},
            "intent": answer.intent}


# ─── Taps on cards ───────────────────────────────────────────────────────────

# action type -> function(turn, action) returning (what the user chose, as shown in the chat; the answer)
TAP_HANDLERS: Dict[str, Callable[[Turn, Any], Tuple[str, Answer]]] = {**chat_booking.TAP_HANDLERS}


def _tap_turn(phone: str, patient: Dict[str, Any], action: Any, language: str) -> Dict[str, Any]:
    conversation_id, _ = _open_conversation(phone, patient["id"], language)
    with db.transaction() as cur:
        after_id = repo.chat_last_message_id(cur, conversation_id)
    turn = Turn(phone, patient, conversation_id, language)
    if chat_appointments.owns(turn, action):
        chosen, answer = chat_appointments.tap(turn, action)
    else:
        handler = TAP_HANDLERS.get(action.type)
        chosen, answer = handler(turn, action) if handler else (chat_booking.TAPPED, chat_booking.resume(turn))
    _record_turn(conversation_id, after_id, chosen, answer.text, language, answer.intent)
    _save_cards(conversation_id, after_id, answer.cards)
    return _reply(answer)


# ─── Public API ──────────────────────────────────────────────────────────────

def _patient(phone: str, patient_id: int) -> Tuple[Dict[str, Any], set]:
    """The patient and all patient ids of the account. FORBIDDEN_PATIENT if it is someone else's."""
    account = patient_scope.assert_patient_access(phone, patient_id)
    return next(r for r in account.rows if r["id"] == patient_id), account.ids


def tap_card(phone: str, patient_id: int, action: Any, language: str) -> Dict[str, Any]:
    """Does not involve the agent, so it also works for family members with another phone number."""
    patient, _ = _patient(phone, patient_id)
    return _one_turn(phone, patient_id, lambda: _tap_turn(phone, patient, action, LANGUAGES[language]))


def send_message(phone: str, patient_id: int, text: Optional[str], quick_reply_id: Optional[str],
                 language: str) -> Dict[str, Any]:
    patient, account_ids = _patient(phone, patient_id)
    return _one_turn(phone, patient_id,
                     lambda: _turn(phone, patient, account_ids, text, quick_reply_id, LANGUAGES[language]))


def _one_turn(phone: str, patient_id: int, turn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    lock = _lock_for(_code_prefix(phone, patient_id))
    if not lock.lock.acquire(timeout=TURN_WAIT_SECONDS):
        raise MobileError(409, CHAT_FAILED, "Please wait for the previous answer.")
    try:
        return turn()
    except MobileError:
        raise
    except Exception as error:
        # Only the place and the kind of error: the message can contain patient data.
        frame = traceback.extract_tb(error.__traceback__)[-1]
        logger.error("Mobile chat failed: %s in %s, line %s", type(error).__name__, frame.name, frame.lineno)
        raise MobileError(502, CHAT_FAILED, FAILED_MESSAGE) from None
    finally:
        lock.lock.release()


def _turn(phone: str, patient: Dict[str, Any], account_ids, text: Optional[str], button: Optional[str],
          language: str) -> Dict[str, Any]:
    patient_id = patient["id"]
    if not button and text and re.match(r"\s*(btn_|PATIENT_PROFILE_SELECT:)", text, re.I):
        button = text.strip()  # the agent treats such text as a button tap
    conversation_id, code = _open_conversation(phone, patient_id, language)
    turn = Turn(phone, patient, conversation_id, language)
    # The agent finds patients by phone number, so for a family member with another number it would
    # answer with the guardian's record. Those can only use what works without the agent.
    with_agent = patient["direct_match"]
    states = _states()
    state = states.get_conversation_state(code) if with_agent else {}
    if not text or text.strip() == button:
        offered = {q["id"]: q["title"] for q in _quick_replies(state.get("interactive_buttons"), language)}
        text = offered.get(button) or _menu_title(button, language)

    awaiting = "AWAITING_BOOKING_ID" in (state.get("pending_stage"), state.get("previous_question"))
    remembered = str((state.get("entities") or {}).get("booking_id") or "").replace("-", "").upper()
    references = _references(chat_billing.without_bill_numbers(text), button, awaiting)
    _check_references(references + ([remembered] if remembered else []), account_ids)

    with db.transaction() as cur:
        after_id = repo.chat_last_message_id(cur, conversation_id)

    emergency = not button and _is_emergency(text)
    answer = None
    if not emergency and (button or not _is_medical_advice(text, language)):
        handoff = _handoff_for(button, text)
        booking = (chat_help.message(turn, button, text)
                   or (chat_billing.message(turn, button, text) if handoff in (None, "pay") else None)
                   or _appointments(turn, button, text, references, handoff)
                   or (chat_records.message(turn, button, text) if not handoff else None)
                   or _booking(turn, button, text, handoff))
        if booking and booking[1] is chat_booking.EMERGENCY:
            emergency = True
        elif booking:
            text, answer = booking
        elif handoff:
            answer = _handoff_answer(handoff, turn)
    else:
        chat_help.leave(turn)

    if answer is None and not with_agent:
        if not emergency:
            raise MobileError(409, CHAT_FAILED, "For this family member the chat can only show records and bills and book or change appointments, because "
                                                "they are registered with a different phone number.")
        answer = Answer(f"{_languages().translate_response('EMERGENCY_GUIDANCE', language)}\n\n108 / 112",
                        "EMERGENCY_GUIDANCE")
    if answer is None:
        states.save_conversation_state(code, _pin(state, patient_id, language))

        def ask(interactive_id):
            result = _agent().process_agent_message(
                conversation_code=code, patient_code=patient["patient_code"], message_text=text,
                language_override=language, interactive_id=interactive_id)
            if not isinstance(result, dict) or not str(result.get("response") or "").strip():
                raise RuntimeError("the agent returned no response")
            return result

        result = ask(button)
        if emergency and result.get("intent") not in EMERGENCY_INTENTS:
            # e.g. "severe chest pain, book appointment" opens the booking menu in the agent.
            result = ask("btn_emergency")
        state = states.get_conversation_state(code)
        if result.get("intent") in (chat_appointments.INTENTS[chat_appointments.CANCEL],
                                    chat_appointments.INTENTS[chat_appointments.RESCHEDULE]):
            cache_service.invalidate_cache("mobile_dates_")
        answer = _convert(result, state, turn, text)

    if answer.intent in EMERGENCY_INTENTS:
        answer = answer._replace(cards=[chat_help.emergency_card(turn)])
    if answer.reset and with_agent:
        states.save_conversation_state(code, _default_state(code, patient_id, language))
    _record_turn(conversation_id, after_id, text, answer.text, language, answer.intent)
    _save_cards(conversation_id, after_id, answer.cards)
    return _reply(answer)


_ROLES = {"PATIENT": "user", "AI_AGENT": "assistant"}


def _shown(row: Dict[str, Any]) -> str:
    """The user's own messages stay exactly as typed."""
    return row["message_text"] if row["sender_type"] == "PATIENT" else chat_texts.plain(row["message_text"])


def history(phone: str, patient_id: int, limit: int) -> List[Dict[str, Any]]:
    patient_scope.assert_patient_access(phone, patient_id)
    with db.transaction() as cur:
        rows = repo.chat_history(cur, _code_prefix(phone, patient_id), limit)
    cards = _saved_cards([r["id"] for r in rows])
    return [{"id": r["id"], "role": _ROLES.get(r["sender_type"], "staff"), "text": _shown(r),
             "cards": cards.get(r["id"], []),
             "created_at": r["created_at"].isoformat() if r["created_at"] else None} for r in rows]
