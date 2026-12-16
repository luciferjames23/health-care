"""AI chat for the mobile app (contract #20-21): a thin layer over the WhatsApp agent.

The agent (agent/agent_service.py) is called unchanged. This module adds what the app needs:
  - one conversation per (account phone, patient), channel MOBILE_APP, closed after 24 h idle;
  - the patient chosen in the app is pinned before every turn, so the agent never asks for or
    switches to another family member;
  - booking, rescheduling, paying and editing people are handed over to the app's own screens. The
    agent's payments are simulated and would be stored as SUCCESS although nobody paid. An `action`
    in the reply is the button that opens the screen, with the doctor or appointment already chosen;
  - booking ids typed by the user must belong to the account (the agent does not check this).
"""
import logging
import re
import threading
import time
import traceback
import weakref
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

import utils.cache_service as cache_service
from mobile_api.errors import CHAT_FAILED, FORBIDDEN_PATIENT, MobileError
from mobile_api.services import booking_service, chat_files, chat_texts, db, doctor_service, patient_scope, repo
from utils.phone_utils import to_meta_digits

logger = logging.getLogger("mobile_api")

LANGUAGES = {"en": "ENGLISH", "ta": "TAMIL", "hi": "HINDI", "te": "TELUGU",
             "ml": "MALAYALAM", "kn": "KANNADA", "ur": "URDU"}
TURN_WAIT_SECONDS = 30

FAILED_MESSAGE = ("Sorry, the assistant is not available right now. Please try again. "
                  "In an emergency, call 108 or 112.")

# In the agent's state: the last answer was about choosing a doctor, so a bare name is the choice.
DOCTOR_ASKED = "mobile_doctor_asked"

EMERGENCY_INTENTS = {"EMERGENCY", "EMERGENCY_GUIDANCE"}
BOOKING_INTENTS = {"BOOK_APPOINTMENT", "DEPENDENT_PATIENT", "APPOINTMENT_CONFIRMATION"}
PEOPLE_INTENTS = {"PATIENT_IDENTIFICATION", "REGISTER_PATIENT", "PATIENT_REGISTRATION"}
PAYMENT_STATES = {"PAYMENT_METHOD_REQUIRED", "MOCK_PAYMENT_PROMPT"}

# kind -> (intent returned to the app, message)
HANDOFF = {
    "book": ("BOOK_APPOINTMENT", chat_texts.BOOK),
    "pay": ("BILLING_AND_PAYMENTS", chat_texts.PAY),
    "people": ("PATIENT_PROFILE", chat_texts.PEOPLE),
}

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
    r"\b(book|schedule|fix|reserve)\b.*\b(appointments?|appt|consultation|slot|doctor|dr|visit|for my)\b"
    r"|\b(make|take|need|want)\s+(an?\s+)?(appointment|appt)\b|^\s*(book|booking|appointment)\s*$", re.I)
_PEOPLE_TEXT = re.compile(
    r"\b(switch|change|select)\s+(the\s+)?(patient|profile)\b|\bregister\b.*\bpatient\b|^\s*new patient\s*$"
    r"|\b(change|update|edit|correct)\s+(my\s+)?(profile|name|phone|mobile|number|gender|dob|date of birth)\b", re.I)

_RESCHEDULE_TEXT = re.compile(r"\b(re-?schedul\w*|postpone)\b", re.I)

# Words that can stand next to a doctor's name without changing what the message means.
_NAME_FILLERS = set("a an the i we my to for with is it ok okay yes please want would like need see meet consult "
                    "choose select book appointment doctor docter dr mr mrs ms".split())
_TITLES = {"dr", "mr", "mrs", "ms", "prof"}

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


# ─── Choosing a doctor or an appointment, which the app's screens continue ───

class _Answer(NamedTuple):
    text: str
    intent: str
    quick_replies: List[Dict[str, str]] = []
    action: Optional[Dict[str, Any]] = None
    attachments: List[Dict[str, str]] = []
    reset: bool = False
    cards: List[Dict[str, Any]] = []


def _name_words(name: str) -> set:
    return set(re.findall(r"\w+", name.lower())) - _TITLES


def _named_doctors(text: str, department_id: Any, bare: bool) -> List[Dict[str, Any]]:
    """Doctors named in the text. `bare`: the text must be nothing but a name ("Moorthy", "Dr. Moorthy
    please"); "Dr. Moorthy timings" is a question for the agent."""
    words = set(re.findall(r"\w+", text.lower())) - _NAME_FILLERS
    if not words:
        return []
    found = []
    for doctor in doctor_service.list_doctors():
        name = _name_words(doctor["name"])
        # Initials alone do not name anyone.
        if any(len(word) > 2 for word in words & name) and (words <= name or not bare):
            found.append(doctor)
    in_department = [d for d in found if d["department_id"] == department_id]
    return found if len(found) < 2 else in_department or found


def _open_book(language: str, doctor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if doctor is None:
        return {"type": "open_booking", "title": chat_texts.app_text(chat_texts.OPEN_BOOK, language)}
    return {"type": "open_booking", "title": chat_texts.app_text(chat_texts.OPEN_DOCTOR, language),
            "doctor_id": doctor["id"]}


def _doctor_chips(doctors: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    return [{"id": f"btn_doc_{d['id']}", "title": d["name"]} for d in doctors]


def _doctor_answer(doctors: List[Dict[str, Any]], language: str) -> _Answer:
    intent = HANDOFF["book"][0]
    if len(doctors) > 1:
        return _Answer(chat_texts.app_text(chat_texts.WHICH_DOCTOR, language), intent, _doctor_chips(doctors))
    text = chat_texts.app_text(chat_texts.DOCTOR_CHOSEN, language, name=doctors[0]["name"])
    return _Answer(text, intent, action=_open_book(language, doctors[0]))


def _chosen_doctor(button: Optional[str], text: str, state: Dict[str, Any], handoff: Optional[str],
                   language: str) -> Optional[_Answer]:
    tapped = re.fullmatch(r"btn_doc_(\d{1,9})", button or "", re.I)
    if tapped:
        try:
            return _doctor_answer([doctor_service.get_doctor(int(tapped.group(1)))], language)
        except MobileError:  # no longer active
            return _Answer(chat_texts.app_text(chat_texts.BOOK, language), HANDOFF["book"][0],
                           action=_open_book(language))
    titled = re.search(r"\b(dr|doctor)\b", text, re.I)
    if button or handoff not in (None, "book") or not (titled or state.get(DOCTOR_ASKED)):
        return None
    department_id = state.get("selected_department_id") or (state.get("entities") or {}).get("department_id")
    # "Book Dr. Moorthy tomorrow" has more words than the name, but can only mean the booking screen.
    bare = not (handoff == "book" and titled)
    doctors = _named_doctors(text, department_id, bare)
    return _doctor_answer(doctors, language) if doctors else None


def _reschedule(phone: str, button: Optional[str], references: List[str], text: str,
                language: str) -> Optional[_Answer]:
    """For a tapped or typed appointment: the app's screen knows the free times and the rules."""
    if button:
        if not button.lower().startswith("btn_reschedule_existing_"):
            return None
    elif not _RESCHEDULE_TEXT.search(text) or re.search(r"\bcancel", text, re.I):
        return None
    with db.transaction() as cur:
        booking_ids = repo.appointment_booking_ids(cur, references) if references else []
    if len(booking_ids) != 1:
        return None
    booking_id = booking_ids[0]
    if not booking_service.get_appointment(phone, booking_id)["can_reschedule"]:
        return _Answer(chat_texts.app_text(chat_texts.CANNOT_RESCHEDULE, language, name=booking_id),
                       "RESCHEDULE_APPOINTMENT")
    return _Answer(chat_texts.app_text(chat_texts.RESCHEDULE, language, name=booking_id), "RESCHEDULE_APPOINTMENT",
                   action={"type": "open_reschedule", "booking_id": booking_id,
                           "title": chat_texts.app_text(chat_texts.OPEN_RESCHEDULE, language)})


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


def _handoff_answer(kind: str, language: str, advice: str = "") -> _Answer:
    intent, message = HANDOFF[kind]
    text = chat_texts.app_text(message, language)
    return _Answer(f"{advice}\n\n{text}" if advice else text, intent, reset=True,
                   action=_open_book(language) if kind == "book" else None)


def _convert(result: Dict[str, Any], state: Dict[str, Any], patient: Dict[str, Any], phone: str,
             language: str) -> _Answer:
    text = result["response"]
    intent = str(result.get("intent") or "UNKNOWN")
    buttons = result.get("interactive_buttons")
    if intent in EMERGENCY_INTENTS:
        # The agent's text stays complete: it has the phone numbers. Often it is only in English.
        if language != "ENGLISH" and not re.search(r"[^\W\d_a-zA-Z]", text):
            text = f"{_languages().translate_response('EMERGENCY_GUIDANCE', language)}\n\n{text}"
        return _Answer(text, intent, _quick_replies(buttons, language))

    if state.get("selected_patient_id") not in (None, patient["id"]):
        # The agent switches patient when a message contains another family member's first name,
        # even in "Dr. Ravi timings". This answer is then about the wrong person.
        name = patient.get("first_name") or "the selected patient"
        return _Answer(f"This chat is about {name}. To ask about another family member, please choose them in the "
                       f"app. If you did not mean a family member, please ask again without the name.",
                       HANDOFF["people"][0], reset=True)

    ids = [str(b.get("id", "")).lower() for b in buttons or [] if isinstance(b, dict)]
    paying = (any(i.startswith("btn_pay_") and i != "btn_pay_bill" for i in ids)
              or state.get("conversation_state") in PAYMENT_STATES)
    if paying or intent in BOOKING_INTENTS:
        if paying:  # never show a payment request
            return _handoff_answer("book" if intent in BOOKING_INTENTS else "pay", language)
        doctors = [q for q in _quick_replies(buttons, language) if q["id"].startswith("btn_doc_")]
        if doctors and not state.get("confirmation_pending"):
            # Not reset: the next message can be the name of one of these doctors.
            return _Answer(f"{text}\n\n{chat_texts.app_text(chat_texts.CHOOSE_DOCTOR, language)}", intent, doctors,
                           action=_open_book(language))
        # Keep useful advice, e.g. which department to see.
        return _handoff_answer("book", language, advice=text)
    if (intent in PEOPLE_INTENTS or state.get("profile_update_field")
            or any(i.startswith("btn_select_pat") for i in ids)):
        return _handoff_answer("people", language)
    text = chat_texts.translate(text, language)
    files = chat_files.attachments(phone, patient["id"], result)
    if files:
        text = f"{text}\n\n{chat_texts.app_text(chat_texts.FILE_READY, language)}"
    elif result.get("media_document") or result.get("media_image"):
        text = f"{text}\n\n{chat_texts.app_text(chat_texts.FILES, language)}"
    return _Answer(text, intent, _quick_replies(buttons, language), attachments=files)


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


def _reply(answer: _Answer) -> Dict[str, Any]:
    return {"reply": {"text": chat_texts.plain(answer.text), "quick_replies": answer.quick_replies,
                      "cards": answer.cards, "attachments": answer.attachments, "action": answer.action},
            "intent": answer.intent}


# ─── Taps on cards ───────────────────────────────────────────────────────────

class Tap(NamedTuple):
    """A tap on a card. The patient belongs to the account; ids in the payload are not checked yet."""
    phone: str
    patient: Dict[str, Any]
    conversation_id: int
    language: str
    flow_id: Optional[int]
    version: Optional[int]
    payload: Any  # schemas.ChatTapPayloadIn


# action type -> function returning (what the user chose, as shown in the chat; the answer)
TAP_HANDLERS: Dict[str, Callable[[Tap], Tuple[str, _Answer]]] = {}


def _outdated(tap: Tap) -> Tuple[str, _Answer]:
    return "Selected an option", _Answer(chat_texts.app_text(chat_texts.CARD_OUTDATED, tap.language), "CARD_OUTDATED")


def _tap_turn(phone: str, patient: Dict[str, Any], action: Any, language: str) -> Dict[str, Any]:
    conversation_id, _ = _open_conversation(phone, patient["id"], language)
    with db.transaction() as cur:
        after_id = repo.chat_last_message_id(cur, conversation_id)
    chosen, answer = TAP_HANDLERS.get(action.type, _outdated)(
        Tap(phone, patient, conversation_id, language, action.flow_id, action.version, action.payload))
    _record_turn(conversation_id, after_id, chosen, answer.text, language, answer.intent)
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
    if not patient["direct_match"]:
        # The agent finds patients by phone number, so it would answer with the guardian's record.
        raise MobileError(409, CHAT_FAILED, "Chat is not available for this family member, because they are "
                                            "registered with a different phone number.")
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
    states = _states()
    state = states.get_conversation_state(code)
    doctor_asked = state.pop(DOCTOR_ASKED, False)
    if not text or text.strip() == button:
        offered = {q["id"]: q["title"] for q in _quick_replies(state.get("interactive_buttons"), language)}
        text = offered.get(button, "Selected an option")

    awaiting = "AWAITING_BOOKING_ID" in (state.get("pending_stage"), state.get("previous_question"))
    remembered = str((state.get("entities") or {}).get("booking_id") or "").replace("-", "").upper()
    references = _references(text, button, awaiting)
    _check_references(references + ([remembered] if remembered else []), account_ids)

    emergency = not button and _is_emergency(text)
    answer = None
    if not emergency and (button or not _is_medical_advice(text, language)):
        handoff = _handoff_for(button, text)
        answer = (_chosen_doctor(button, text, {**state, DOCTOR_ASKED: doctor_asked}, handoff, language)
                  or (_handoff_answer(handoff, language) if handoff else None)
                  or _reschedule(phone, button, references, text, language))
        if not answer and not button and not references and _RESCHEDULE_TEXT.search(text) \
                and not re.search(r"\bcancel", text, re.I):
            button = "btn_reschedule_appt"  # lists the appointments to choose from

    with db.transaction() as cur:
        after_id = repo.chat_last_message_id(cur, conversation_id)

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
        answer = _convert(result, state, patient, phone, language)

    if answer.reset:
        state = _default_state(code, patient_id, language)
    asks_doctor = (answer.intent == HANDOFF["book"][0]
                   or any(q["id"].startswith("btn_doc_") for q in answer.quick_replies))
    if answer.reset or asks_doctor or doctor_asked:
        if asks_doctor:
            state[DOCTOR_ASKED] = True
            state["interactive_buttons"] = answer.quick_replies
        states.save_conversation_state(code, _pin(state, patient_id, language))
    _record_turn(conversation_id, after_id, text, answer.text, language, answer.intent)
    if answer.intent in ("CANCEL_APPOINTMENT", "RESCHEDULE_APPOINTMENT"):
        cache_service.invalidate_cache("mobile_dates_")
    return _reply(answer)


_ROLES = {"PATIENT": "user", "AI_AGENT": "assistant"}


def _shown(row: Dict[str, Any]) -> str:
    """The user's own messages stay exactly as typed."""
    return row["message_text"] if row["sender_type"] == "PATIENT" else chat_texts.plain(row["message_text"])


def history(phone: str, patient_id: int, limit: int) -> List[Dict[str, Any]]:
    patient_scope.assert_patient_access(phone, patient_id)
    with db.transaction() as cur:
        rows = repo.chat_history(cur, _code_prefix(phone, patient_id), limit)
    return [{"id": r["id"], "role": _ROLES.get(r["sender_type"], "staff"), "text": _shown(r),
             "created_at": r["created_at"].isoformat() if r["created_at"] else None} for r in rows]
