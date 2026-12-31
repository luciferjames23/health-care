"""Booking inside the chat, with the rules of the Book tab (doctor_service and booking_service).

What is known so far is kept in the flow's data. `_next` asks for the first thing that is missing:
patient -> department -> doctor -> reason -> date and time -> insurance -> confirm. So nothing is asked
twice, in whatever order the patient gives it.
"""
import re
import uuid
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from mobile_api.errors import DOCTOR_UNAVAILABLE, FORBIDDEN_PATIENT, SLOT_IN_PAST, SLOT_TAKEN, MobileError
from mobile_api.services import (
    booking_service, chat_flow, chat_routing, chat_texts, db, doctor_service, hospital_time, patient_scope, repo,
)
from mobile_api.services.chat_flow import Answer, Flow, Turn

Data = Dict[str, Any]

INTENT = "BOOK_APPOINTMENT"
FLOW = "book"
DONE = "done"
EMERGENCY = Answer("", "EMERGENCY")  # the caller gives the emergency text
TAPPED = "Selected an option"  # shown as the patient's message when the choice has no better name
DAYS_AHEAD = doctor_service.MAX_DAYS
MAX_DATES = 14

# Words that can stand next to a doctor's name without changing what the message means.
_NAME_FILLERS = set("a an the i we my to for with is it ok okay yes please want would like need see meet consult "
                    "choose select book appointment doctor docter dr mr mrs ms".split())
_TITLES = {"dr", "mr", "mrs", "ms", "prof"}

REASONS = {"1": chat_texts.REASON_CHECKUP, "2": chat_texts.REASON_FOLLOW_UP, "3": chat_texts.REASON_FEVER,
           "4": chat_texts.REASON_PAIN}
INSURANCE = {"INSURED": chat_texts.INSURED, "SELF_PAY": chat_texts.SELF_PAY, "NOT_SURE": chat_texts.NOT_SURE}
CHANGES = {"doctor": chat_texts.CHANGE_DOCTOR, "time": chat_texts.CHANGE_TIME, "reason": chat_texts.CHANGE_REASON,
           "insurance": chat_texts.CHANGE_INSURANCE, "patient": chat_texts.CHANGE_PATIENT}

_MENU = {"btn_my_appts": "My appointments", "btn_main_menu": "Main Menu", "btn_book_appt": "Book an appointment",
         "btn_cat_billing": "Billing & Payments"}

# A booking is made of these. A new idempotency key is needed when one of them changes.
_DETAILS = ("patient_id", "doctor_id", "date", "time", "visit_reason")


def say(turn: Turn, text: str, **values: str) -> str:
    return chat_texts.app_text(text, turn.language, **values)


def join(*parts: str) -> str:
    return "\n\n".join(p for p in parts if p)


def _with(data: Data, **changes: Any) -> Data:
    """The data with these changes. None removes a value."""
    new = {k: v for k, v in {**data, **changes}.items() if v is not None}
    if any(new.get(k) != data.get(k) for k in _DETAILS):
        new.pop("key", None)
    return new


def _active(turn: Turn) -> Optional[Flow]:
    flow = chat_flow.load(turn)
    return flow if flow and flow.flow == FLOW and flow.step != DONE else None


def is_active(turn: Turn) -> bool:
    return _active(turn) is not None


def _data(turn: Turn) -> Data:
    flow = _active(turn)
    return flow.data if flow else {}


def _ask(turn: Turn, step: str, data: Data, text: str, chips: Optional[List[Dict[str, str]]] = None) -> Answer:
    chat_flow.save(turn, FLOW, step, data)
    return Answer(text, INTENT, chips or [], reset=True)


def _next(turn: Turn, data: Data, note: str = "") -> Answer:
    """`note`: shown above the question."""
    if data.get("ask_patient"):
        return _ask_patient(turn, data, note)
    if not data.get("doctor_id"):
        if data.get("choices"):
            return _choose_among(turn, data, note)
        if data.get("department_id"):
            return _show_department(turn, data, note)
        return _ask_department(turn, data, note)
    if not data.get("visit_reason"):
        chips = [{"id": f"bk_reason_{k}", "title": say(turn, v)} for k, v in REASONS.items()]
        chips.append({"id": "bk_reason_other", "title": say(turn, chat_texts.OTHER)})
        return _ask(turn, "reason", data, join(note, say(turn, chat_texts.ASK_REASON)), chips)
    if not data.get("time"):
        data, note, dates, slots = find_time(turn, data, note)
        if not dates:
            return _ask_department(turn, data, note, chat_texts.OTHER_DEPARTMENT)
        if not data.get("time"):
            return ask_time(turn, FLOW, data, note, dates, slots, INTENT, mode="book")
    if not data.get("insurance"):
        insurer = None if data.get("ask_insurance") else _insurance_on_record(turn, data)
        if insurer is None:
            chips = [{"id": f"bk_ins_{k}", "title": say(turn, v)} for k, v in INSURANCE.items()]
            return _ask(turn, "insurance", data, join(note, say(turn, chat_texts.ASK_INSURANCE)), chips)
        data = _with(data, insurance="INSURED", insurer=insurer)
    return _confirm_card(turn, data, note)


def start(turn: Turn) -> Answer:
    """The patient wants to book: from the beginning, or where the running booking is."""
    return _next(turn, _data(turn))


def again(turn: Turn, cancelled: Dict[str, Any]) -> Answer:
    """A new booking like an appointment that was cancelled. What no longer fits is asked."""
    data = _with(_for_patient(turn, {}, cancelled["patient_id"]), visit_reason=cancelled["reason"] or None)
    try:
        data = _with_doctor(data, doctor_service.get_doctor(cancelled["doctor_id"]))
    except MobileError:  # no longer active
        pass
    return _next(turn, data)


# ─── Patient ─────────────────────────────────────────────────────────────────

# The words in Indian scripts are the start of the word, because endings follow.
_RELATIONS = {
    ("SON",): "son, மகன், बेटा, बेटे, కొడుకు, മകൻ, മകന, بیٹا, بیٹے",
    ("DAUGHTER",): "daughter, மகள், बेटी, కూతురు, മകൾ, മകള, ಮಗಳು, بیٹی",
    ("SON", "DAUGHTER", "CHILD"): "child, kid, baby, குழந்தை, ಮಗ",
    ("MOTHER",): "mother, mom, mum, அம்மா, माँ, मां, అమ్మ, അമ്മ, ತಾಯಿ, والدہ",
    ("FATHER",): "father, dad, அப்பா, पिता, నాన్న, അച്ഛ, ತಂದೆ, والد",
    ("SPOUSE",): "wife, husband, spouse, மனைவி, கணவர், पत्नी, पति, భార్య, భర్త, ഭാര്യ, ഭർത്താ, ಹೆಂಡತಿ, ಗಂಡ, بیوی, شوہر",
    ("OTHER", "FAMILY"): "brother, sister, uncle, aunt, grandmother, grandfather, grandson, granddaughter, friend, cousin",
    (): "family member, someone else, relative",
}
_RELATION_LABELS = {"SELF": chat_texts.SELF, "SPOUSE": chat_texts.SPOUSE, "SON": chat_texts.SON,
                    "DAUGHTER": chat_texts.DAUGHTER, "FATHER": chat_texts.FATHER, "MOTHER": chat_texts.MOTHER,
                    "CHILD": chat_texts.FAMILY, "PARENT": chat_texts.FAMILY, "OTHER": chat_texts.FAMILY,
                    "FAMILY": chat_texts.FAMILY}


def family_mention(text: str) -> Optional[Tuple[str, ...]]:
    """The relationships that are meant, () for any, None when no family member is mentioned."""
    for relations, words in _RELATIONS.items():
        for word in words.split(", "):
            if word.isascii():
                before = "" if " " in word or word == "relative" else r"(my|for|our)\s+(\w+\s+)?"
                if re.search(rf"\b{before}{word}\b", text, re.I):
                    return relations
            elif chat_routing.has_word(text, word):
                return relations
    return None


def account(turn: Turn) -> List[Dict[str, Any]]:
    return patient_scope.load_account_patients(turn.phone).summaries()


def _patient_row(turn: Turn, data: Data) -> Dict[str, Any]:
    """The patient the booking is for. Read again every time, so access is checked at every step."""
    patient_id = data.get("patient_id") or turn.patient["id"]
    account = patient_scope.assert_patient_access(turn.phone, patient_id)
    return next(r for r in account.rows if r["id"] == patient_id)


def _summary(turn: Turn, data: Data) -> Dict[str, Any]:
    patient_id = data.get("patient_id") or turn.patient["id"]
    for patient in account(turn):
        if patient["id"] == patient_id:
            return patient
    raise MobileError(403, FORBIDDEN_PATIENT, "You cannot access this patient")


def _with_patient(turn: Turn, data: Data, text: str) -> Data:
    """Who the message is about. Asks only when a family member is mentioned and it is not clear which one."""
    relations = family_mention(text)
    if relations is None:
        return data
    current = _summary(turn, data)
    if not current["is_self"] and (not relations or current["relationship"] in relations):
        return data  # already chosen, in the app or in this booking
    fitting = [p for p in account(turn) if not p["is_self"] and p["relationship"] in relations]
    if len(fitting) == 1:
        return _for_patient(turn, data, fitting[0]["id"])
    return _with(data, ask_patient="unknown" if relations and not fitting else "which")


def _for_patient(turn: Turn, data: Data, patient_id: int) -> Data:
    changed = patient_id != (data.get("patient_id") or turn.patient["id"])
    data = _with(data, patient_id=patient_id, ask_patient=None)
    # Insurance belongs to the person.
    return _with(data, insurance=None, insurer=None, ask_insurance=None) if changed else data


def patient_label(turn: Turn, patient: Dict[str, Any]) -> str:
    return f"{patient['name']} ({say(turn, _RELATION_LABELS[patient['relationship']])})"


def _ask_patient(turn: Turn, data: Data, note: str) -> Answer:
    question = chat_texts.UNKNOWN_FAMILY if data["ask_patient"] == "unknown" else chat_texts.ASK_PATIENT
    chips = [{"id": f"bk_patient_{p['id']}", "title": patient_label(turn, p)} for p in account(turn)]
    return _ask(turn, "patient", data, join(note, say(turn, question)), chips)


# ─── Department and doctor ───────────────────────────────────────────────────

def _ask_department(turn: Turn, data: Data, note: str = "", question: str = chat_texts.ASK_PROBLEM) -> Answer:
    if data.get("unsure"):
        question = chat_texts.UNSURE_DEPARTMENT
    elif data.get("visit_reason") and question == chat_texts.ASK_PROBLEM:
        question = chat_texts.ASK_DEPARTMENT  # the problem is known already
    chips = [{"id": f"btn_dept_{d['id']}", "title": d["name"]} for d in chat_routing.bookable()]
    data = _with(data, unsure=None, department_id=None, department=None, doctor_id=None, choices=None, date=None,
                 time=None)
    return _ask(turn, "department", data, join(note, say(turn, question)), chips)


def available(doctors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Doctors with a free time, the earliest first."""
    found = []
    for doctor in doctors:
        try:
            dates = doctor_service.get_available_dates(doctor["id"], days=DAYS_AHEAD)
        except MobileError:  # became inactive a moment ago
            continue
        if dates:
            found.append({**doctor, "next_date": dates[0]})
    return sorted(found, key=lambda d: (d["next_date"], d["name"]))


def _doctor_list(turn: Turn, doctors: List[Dict[str, Any]], text: str, data: Data) -> Answer:
    flow = chat_flow.save(turn, FLOW, "doctor", {**data, "doctor_ids": [d["id"] for d in doctors]})
    return Answer(text, INTENT, cards=[doctor_card(flow, doctors)], reset=True)


def doctor_card(flow: Flow, doctors: List[Dict[str, Any]]) -> Dict[str, Any]:
    departments = {(d["department_id"], d["department"]) for d in doctors}
    department_id, department = departments.pop() if len(departments) == 1 else (None, None)
    return flow.card("doctor_list", department_id=department_id, department=department, doctors=[
        {k: d.get(k) for k in ("id", "name", "specialization", "qualification", "experience_years",
                               "consultation_fee", "next_date")} for d in doctors])


def _show_department(turn: Turn, data: Data, note: str) -> Answer:
    match = chat_routing.for_patient(
        chat_routing.Match(department_id=data["department_id"], department=data["department"]),
        _patient_row(turn, data), chat_routing.bookable())
    data = _with(data, department_id=match.department_id, department=match.department)
    doctors = available(doctor_service.list_doctors(match.department_id))
    if not doctors:
        return _ask_department(turn, data, join(note, say(turn, chat_texts.NO_DOCTORS, name=match.department)),
                               chat_texts.OTHER_DEPARTMENT)
    question = chat_texts.SEE_DEPARTMENT if data.get("visit_reason") else chat_texts.DEPARTMENT_DOCTORS
    return _doctor_list(turn, doctors, join(note, say(turn, question, name=match.department)), data)


def _choose_among(turn: Turn, data: Data, note: str) -> Answer:
    named = [d for d in doctor_service.list_doctors() if d["id"] in data["choices"]]
    doctors = available(named)
    if not doctors:
        if named:
            note = join(note, say(turn, chat_texts.NO_FREE_TIME, name=named[0]["name"]))
        return _ask_department(turn, data, note, chat_texts.OTHER_DEPARTMENT)
    return _doctor_list(turn, doctors, note or say(turn, chat_texts.WHICH_DOCTOR), data)


def name_words(name: str) -> set:
    return set(re.findall(r"\w+", name.lower())) - _TITLES


def named_doctors(text: str, department_id: Any, bare: bool) -> List[Dict[str, Any]]:
    """Doctors named in the text. `bare`: the text must be nothing but a name ("Moorthy", "Dr. Moorthy
    please"); "Dr. Moorthy timings" is a question for the agent."""
    words = set(re.findall(r"\w+", text.lower())) - _NAME_FILLERS
    if not words:
        return []
    found = []
    for doctor in doctor_service.list_doctors():
        name = name_words(doctor["name"])
        # Initials alone do not name anyone.
        if any(len(word) > 2 for word in words & name) and (words <= name or not bare):
            found.append(doctor)
    in_department = [d for d in found if d["department_id"] == department_id]
    return found if len(found) < 2 else in_department or found


def _with_doctor(data: Data, doctor: Dict[str, Any]) -> Data:
    if data.get("doctor_id") != doctor["id"]:
        data = _with(data, date=None, time=None)
    return _with(data, doctor_id=doctor["id"], doctor_name=doctor["name"], department_id=doctor["department_id"],
                 department=doctor["department"], consultation_fee=doctor.get("consultation_fee"), choices=None,
                 unsure=None)


def _with_department(data: Data, department_id: int, department: str) -> Data:
    return _with(data, department_id=department_id, department=department, doctor_id=None, choices=None,
                 date=None, time=None)


def tapped_department(turn: Turn, department_id: int) -> Tuple[str, Answer]:
    data = _data(turn)
    for department in chat_routing.bookable():
        if department["id"] == department_id:
            return department["name"], _next(turn, _with_department(data, department_id, department["name"]))
    return TAPPED, _ask_department(turn, data)


def tapped_doctor(turn: Turn, doctor_id: int) -> Tuple[str, Answer]:
    """A button of the agent, or a doctor on a card."""
    data = _data(turn)
    try:
        doctor = doctor_service.get_doctor(doctor_id)
    except MobileError:  # no longer active
        return TAPPED, _ask_department(turn, data)
    return doctor["name"], _next(turn, _with_doctor(data, doctor))


def agent_doctors(turn: Turn, doctor_ids: List[int], advice: str, text: str) -> Answer:
    """The doctors the agent offers, as a card below its advice."""
    data = _data(turn)
    if data.get("doctor_id"):
        return _next(turn, data)
    if not data.get("visit_reason") and chat_routing.is_complaint(text):
        data = _with(data, visit_reason=_reason(text))
    return _choose_among(turn, _with(data, choices=doctor_ids), advice)


# ─── Reason ──────────────────────────────────────────────────────────────────

_REQUEST = re.compile(
    r"\b(please|kindly|i\s+(want|need|would\s+like|wish)\s+to|can\s+you|((book|schedule|fix|make|get|need|want)\s+)?"
    r"(an?\s+|the\s+)?(appointment|appt|consultation|booking)|book|(with\s+)?dr\b\.?\s*(\w\b\.?\s*)?\w+)\b",
    re.I)
_WHEN = re.compile(r"\b(on\s+|at\s+)?((day\s+after\s+)?tomorrow|today)\b", re.I)
_LEAD = re.compile(r"^(for|with|and|about|because|as|of|i\s+have|i\s+am\s+having|i'?m\s+having|i'?ve|i\s+got|i\s+feel"
                   r"|i\s+am\s+suffering\s+from|suffering\s+from|an?|the|my\s+\w+\s+(has|is\s+having))\b\s*", re.I)


def _reason(text: str) -> str:
    """The patient's own words without the request around them: "Fever since 2 days"."""
    reason = _REQUEST.sub(" ", text)
    if not _PAST.search(text):  # "since today" belongs to the reason, "tomorrow 10 am" does not
        reason = re.sub(r"\b(at|on)\s*$", "", _TIME.sub(" ", _WHEN.sub(" ", reason)), flags=re.I)
    reason = re.sub(r"\s+", " ", reason).strip(" .,;:!?-")
    while _LEAD.match(reason):
        reason = _LEAD.sub("", reason, count=1).strip(" .,;:!?-")
    reason = reason or text.strip()
    return (reason[0].upper() + reason[1:])[:200]


# ─── Date and time ───────────────────────────────────────────────────────────

_PAST = re.compile(r"\b(since|ago|yesterday|last|past)\b", re.I)
_TIME = re.compile(r"(?<![\d:/.-])(\d{1,2})(?:[:.](\d{2}))?\s*([ap])\.?m\b|(?<![\d:/.-])(\d{1,2})[:.](\d{2})(?![\d:/.-])",
                   re.I)


def _wished_date(text: str) -> Optional[str]:
    import agent.date_normalizer as date_normalizer
    today = hospital_time.today()
    found = date_normalizer.parse_and_normalize_date(text, today)[0]
    short = re.search(r"(?<![\d:/.-])(\d{1,2})[/-](\d{1,2})(?![\d/-])", text)
    try:
        if found:
            day = date.fromisoformat(found)
        elif short:
            day = date(today.year, int(short.group(2)), int(short.group(1)))
        else:
            return None
        if today - timedelta(days=366) < day < today - timedelta(days=60):  # "5 January", typed in December
            day = day.replace(year=day.year + 1)
    except ValueError:
        return None
    return day.isoformat()


def wish_in(text: str) -> Data:
    """A date and time in the text ("tomorrow 10am"), to be compared with the free ones."""
    if _PAST.search(text):  # "fever since Monday"
        return {}
    wish: Data = {}
    day, at = _wished_date(text), _TIME.search(text)
    if day:
        wish["wish_date"] = day
    if at:
        hour, minute, half = int(at.group(1) or at.group(4)), at.group(2) or at.group(5) or "00", (at.group(3) or "").lower()
        if half:
            hours = [hour % 12 + (12 if half == "p" else 0)]
        else:
            hours = [hour, hour + 12] if hour < 12 else [hour]  # "5:30" can be in the afternoon
        wish["wish_times"] = [f"{h:02d}:{minute}" for h in hours]
    return wish


def find_time(turn: Turn, data: Data, note: str) -> Tuple[Data, str, List[str], List[str]]:
    """(data, note, free dates, free times on the chosen date). The data has a `time` when the wish is free.
    Without free dates the note says so."""
    doctor_id, name = data["doctor_id"], data["doctor_name"]
    day, wish_times = data.get("wish_date") or data.get("date"), data.get("wish_times")
    data = _with(data, wish_date=None, wish_times=None)
    try:
        dates = doctor_service.get_available_dates(doctor_id, days=DAYS_AHEAD)
    except MobileError as error:
        if error.error_code != DOCTOR_UNAVAILABLE:
            raise
        dates = []
    if not dates:
        return data, join(note, say(turn, chat_texts.NO_FREE_TIME, name=name)), [], []
    slots: List[str] = []
    if day:
        if date.fromisoformat(day) >= hospital_time.today():
            slots = doctor_service.get_slots(doctor_id, date.fromisoformat(day))
        if not slots:
            doctor_service.forget_available_dates(doctor_id)
            dates = [d for d in dates if d != day]
            note, day, wish_times = join(note, say(turn, chat_texts.DAY_FULL, name=name)), None, None
    data = _with(data, date=day)
    free = [t for t in wish_times or [] if t in slots]
    if len(free) == 1:
        return _with(data, time=free[0]), note, dates, slots
    if wish_times and slots and not free:
        note = join(note, say(turn, chat_texts.TIME_NOT_FREE))
    return data, note, dates, slots


def ask_time(turn: Turn, flow_name: str, data: Data, note: str, dates: List[str], slots: List[str], intent: str,
             **fields: Any) -> Answer:
    """The card to choose a date and time, with what find_time returned."""
    day, name = data.get("date"), data["doctor_name"]
    flow = chat_flow.save(turn, flow_name, "slot", data)
    card = flow.card("slot_picker", doctor_id=data["doctor_id"], doctor_name=name, dates=dates[:MAX_DATES],
                     selected_date=day, slots=slots, **fields)
    question = say(turn, chat_texts.CHOOSE_TIME if day else chat_texts.CHOOSE_DATE, name=name)
    return Answer(join(note, question), intent, cards=[card], reset=True)


# ─── Insurance ───────────────────────────────────────────────────────────────

def _insurance_on_record(turn: Turn, data: Data) -> Optional[str]:
    """The insurer of a policy that is valid today."""
    patient_id = _patient_row(turn, data)["id"]
    with db.transaction() as cur:
        return repo.insurance_valid(cur, patient_id, hospital_time.today())


_INSURANCE_WORDS = (
    ("NOT_SURE", r"(i\s+am\s+|i'?m\s+)?(not\s+sure|unsure)|(i\s+)?(don'?t|do\s+not)\s+know|no\s+idea|maybe"),
    ("INSURED", r"(yes|yeah|i|am|i'm|have|got|an?|health|insured|insurance)([\s,]+"
                r"(yes|yeah|i|am|i'm|have|got|an?|health|insured|insurance))*"),
    ("SELF_PAY", r"(no|none|not insured|no insurance|(i\s+)?(don'?t|do not) have( any| an)? insurance"
                 r"|(i\s+)?(will\s+)?(self|cash|pay|pay myself|pay by cash)|self[\s-]?pay(ing)?)"),
)


def typed_insurance(turn: Turn, text: str) -> Optional[str]:
    cleaned = text.strip(" .!").lower()
    for status, title in INSURANCE.items():
        if cleaned == say(turn, title).lower():
            return status
    return next((status for status, words in _INSURANCE_WORDS if re.fullmatch(words, cleaned)), None)


# ─── Confirm ─────────────────────────────────────────────────────────────────

def _details(turn: Turn, data: Data) -> Dict[str, Any]:
    patient = _summary(turn, data)
    insurance = say(turn, INSURANCE[data["insurance"]])
    return {"patient_name": patient["name"],
            "patient_relationship": say(turn, _RELATION_LABELS[patient["relationship"]]),
            "doctor_name": data["doctor_name"], "department": data["department"], "date": data["date"],
            "time": data["time"], "reason": data["visit_reason"],
            "insurance": f"{insurance} ({data['insurer']})" if data.get("insurer") else insurance}


def _confirm_card(turn: Turn, data: Data, note: str) -> Answer:
    data = {**data, "key": data.get("key") or str(uuid.uuid4())}
    flow = chat_flow.save(turn, FLOW, "confirm", data)
    card = flow.card("confirm_booking", mode="book", consultation_fee=data.get("consultation_fee"),
                     **_details(turn, data), buttons=[{"type": "confirm", "title": say(turn, chat_texts.CONFIRM)},
                                                      {"type": "change", "title": say(turn, chat_texts.CHANGE)}])
    return Answer(join(note, say(turn, chat_texts.CHECK_DETAILS)), INTENT, cards=[card], reset=True)


def _ask_change(turn: Turn, data: Data) -> Answer:
    several = len(account(turn)) > 1
    chips = [{"id": f"bk_change_{k}", "title": say(turn, v)} for k, v in CHANGES.items()
             if several or k != "patient"]
    return _ask(turn, "confirm", data, say(turn, chat_texts.ASK_CHANGE), chips)


def _change(turn: Turn, data: Data, what: str) -> Answer:
    cleared = {"doctor": {"doctor_id": None, "date": None, "time": None},
               "time": {"date": None, "time": None},
               "reason": {"visit_reason": None},
               "insurance": {"insurance": None, "insurer": None, "ask_insurance": True},
               "patient": {"ask_patient": "which"}}
    return _next(turn, _with(data, **cleared[what]))


def _book(turn: Turn, flow: Flow) -> Answer:
    """The same service as the Book tab. Repeating this with the same key gives the same booking."""
    data = flow.data
    patient_id = _patient_row(turn, data)["id"]
    try:
        appointment, _ = booking_service.book(
            turn.phone, patient_id, data["doctor_id"], date.fromisoformat(data["date"]), data["time"],
            data["visit_reason"], data["key"], insurance=data["insurance"])
    except MobileError as error:
        if error.error_code not in (SLOT_TAKEN, SLOT_IN_PAST, DOCTOR_UNAVAILABLE):
            raise
        doctor_service.forget_available_dates(data["doctor_id"])
        return _next(turn, _with(data, time=None), say(turn, chat_texts.SLOT_GONE))
    done = {**data, "booking_id": appointment["booking_id"], "confirmed_version": flow.version}
    chat_flow.save(turn, FLOW, DONE, done)
    return _booked(turn, done)


def menu_chips(turn: Turn, *buttons: str) -> List[Dict[str, str]]:
    import agent.language_service as language_service
    titles = language_service.MENU_BUTTON_TRANSLATIONS.get(turn.language, {}) if turn.language != "ENGLISH" else {}
    # The agent answers the main menu, and it cannot help a family member with another phone number.
    return [{"id": b, "title": titles.get(b, _MENU[b])} for b in buttons
            if b != "btn_main_menu" or turn.patient["direct_match"]]


def _booked(turn: Turn, data: Data) -> Answer:
    card = {"type": "booking_confirmed", "booking_id": data["booking_id"], **_details(turn, data)}
    return Answer(say(turn, chat_texts.BOOKED), INTENT, menu_chips(turn, "btn_my_appts", "btn_main_menu"),
                  cards=[card], reset=True)


# ─── Typed messages ──────────────────────────────────────────────────────────

_YES = re.compile(r"\W*(yes|yeah|ok|okay|confirm|confirmed|book it|sure|correct)(\s+please)?\W*", re.I)
_NO = re.compile(r"\W*(no|wrong|(change|edit)(\s+(the\s+)?(date|time|slot|doctor|reason|insurance|patient))*)\W*", re.I)
_STOP = re.compile(r"\W*(cancel|stop|quit|exit|never\s?mind)(\s+(the|this|my))?(\s+booking)?\W*", re.I)
_ANOTHER = re.compile(r"\b(another|new|one more)\s+(appointment|booking|appt)\b", re.I)


def _is_small_talk(text: str) -> bool:
    """A greeting, or a question that the agent has an own answer for."""
    import agent.intent_detector as intent_detector
    return (bool(re.fullmatch(r"\W*(yes|no|ok|okay|hi|hello|thanks|thank you|menu)?\W*", text, re.I))
            or intent_detector.detect_intent(text, "GREETING") not in ("UNKNOWN", INTENT, "SYMPTOM_GUIDANCE"))


def _is(turn: Turn, text: str, title: str) -> bool:
    return text.strip().lower() == say(turn, title).lower()


def meant_patients(turn: Turn, text: str) -> List[Dict[str, Any]]:
    """For the text as the answer to "for whom?"."""
    words = set(re.findall(r"\w+", text.lower()))
    relations = family_mention(text) or family_mention(f"my {text}") or ()
    return [p for p in account(turn)
            if words & set(re.findall(r"\w+", p["name"].lower()))
            or (words & {"me", "myself", "self"} if p["is_self"] else p["relationship"] in relations)]


def _typed_patient(turn: Turn, data: Data, text: str) -> Optional[Answer]:
    meant = meant_patients(turn, text)
    return _next(turn, _for_patient(turn, data, meant[0]["id"])) if len(meant) == 1 else None


def _typed_answer(turn: Turn, flow: Flow, text: str) -> Optional[Answer]:
    """The text as the answer to the question of the current step."""
    data, step = flow.data, flow.step
    if _STOP.fullmatch(text):
        chat_flow.save(turn, FLOW, DONE, {})
        return Answer(say(turn, chat_texts.STOPPED), INTENT, reset=True)
    if step == "patient":
        return _typed_patient(turn, data, text)
    if step in ("reason", "reason_text"):
        if step == "reason" and (_is(turn, text, chat_texts.OTHER) or text.strip().lower() == "other"):
            return _ask(turn, "reason_text", data, say(turn, chat_texts.TYPE_REASON))
        if _is_small_talk(text) or named_doctors(text, None, bare=True):
            return None
        return _next(turn, _with(data, visit_reason=_reason(text)))
    if step == "insurance":
        status = typed_insurance(turn, text)
        if status:
            return _next(turn, _with(data, insurance=status))
    if step == "confirm":
        if _YES.fullmatch(text) or _is(turn, text, chat_texts.CONFIRM):
            return _book(turn, flow)
        if _NO.fullmatch(text) or _is(turn, text, chat_texts.CHANGE):
            return _ask_change(turn, data)
    if step in ("slot", "insurance", "confirm") and len(text.split()) <= 6:
        wish = wish_in(text)
        if wish and not chat_routing.find((text,)):
            return _next(turn, _with(data, time=None, **wish))
    return None


def match_department(flow: Optional[Flow], text: str, normalized: str,
           wants_booking: bool) -> Tuple[Optional[chat_routing.Match], bool]:
    """(the department, whether the patient named a problem that fits no department for sure)"""
    match = chat_routing.find((text, normalized))
    asked = bool(flow and flow.step == "department")
    if match or _is_small_talk(text) or not (asked or chat_routing.is_complaint(text)):
        return match, False
    match = chat_routing.ask_model(text, chat_routing.bookable())
    return match, match is None and (asked or wants_booking)


def typed(turn: Turn, text: str, normalized: str, wants_booking: bool) -> Optional[Answer]:
    """None: the message is not about booking, so the agent answers it."""
    flow = _active(turn)
    answer = _typed_answer(turn, flow, text) if flow else None
    if answer:
        return answer
    data = flow.data if flow and not _ANOTHER.search(text) else {}

    titled = re.search(r"\b(dr|doctor)\b", text, re.I)
    doctors = []
    if titled or flow:
        # "Book Dr. Moorthy tomorrow" has more words than the name, but can only mean a booking.
        doctors = named_doctors(text, data.get("department_id"), bare=not (wants_booking and titled))
    match, unsure = None, False
    if not doctors and not chat_routing.is_other_topic(text):
        match, unsure = match_department(flow, text, normalized, wants_booking)
    elif doctors and wants_booking:  # "book Dr. Moorthy for fever": only the reason is of interest
        named = chat_routing.find((text, normalized))
        data = _with(data, visit_reason=_reason(text)) if named and named.symptom else data
    if match and match.emergency:
        return EMERGENCY
    if not (doctors or match or unsure or wants_booking):
        return None

    if match:
        data = _with_department(data, match.department_id, match.department)
    if unsure or (match and match.symptom):
        data = _with(data, visit_reason=_reason(text), unsure=unsure or None)
    if len(doctors) == 1:
        data = _with_doctor(data, doctors[0])
    elif doctors:
        data = _with(data, doctor_id=None, date=None, time=None, choices=[d["id"] for d in doctors])
    wish = wish_in(text) if wants_booking else {}
    if wish:
        data = _with(data, time=None, **wish)
    return _next(turn, _with_patient(turn, data, text))


# ─── Taps ────────────────────────────────────────────────────────────────────

def tapped_chip(turn: Turn, button: str) -> Tuple[str, Answer]:
    """A quick reply of this module: bk_<question>_<choice>. An answer to an earlier question changes nothing."""
    _, question, choice = (button + "__").split("_", 2)
    choice = choice.rstrip("_")
    flow = _active(turn)
    step, data = (flow.step, flow.data) if flow else (None, {})
    if question == "patient" and step == "patient" and choice.isdigit():
        patient_id = _patient_row(turn, {"patient_id": int(choice)})["id"]
        data = _for_patient(turn, data, patient_id)
        return patient_label(turn, _summary(turn, data)), _next(turn, data)
    if question == "reason" and step == "reason":
        if choice == "other":
            return say(turn, chat_texts.OTHER), _ask(turn, "reason_text", data, say(turn, chat_texts.TYPE_REASON))
        if choice in REASONS:  # saved in English, for the hospital's staff
            return say(turn, REASONS[choice]), _next(turn, _with(data, visit_reason=REASONS[choice]))
    if question == "ins" and step == "insurance" and choice in INSURANCE:
        return say(turn, INSURANCE[choice]), _next(turn, _with(data, insurance=choice))
    if question == "change" and step == "confirm" and choice in CHANGES:
        return say(turn, CHANGES[choice]), _change(turn, data, choice)
    return TAPPED, resume(turn)


def resume(turn: Turn) -> Answer:
    """After a tap on an old card: the step the conversation is really at."""
    flow = _active(turn)
    if flow is None:
        return Answer(say(turn, chat_texts.CARD_OUTDATED), "CARD_OUTDATED")
    return _next(turn, flow.data, say(turn, chat_texts.OLD_CHOICE))


def _current(turn: Turn, action: Any, step: str) -> Optional[Flow]:
    flow = chat_flow.current(turn, action)
    return flow if flow and flow.flow == FLOW and flow.step == step else None


def select_doctor(turn: Turn, action: Any) -> Tuple[str, Answer]:
    flow = _current(turn, action, "doctor")
    if flow is None or action.payload.doctor_id not in flow.data.get("doctor_ids", []):
        return TAPPED, resume(turn)
    return tapped_doctor(turn, action.payload.doctor_id)


def select_slot(turn: Turn, action: Any) -> Tuple[str, Answer]:
    """A date, or a date with a time."""
    flow, day, at = _current(turn, action, "slot"), action.payload.date, action.payload.time
    if flow is None or day is None:
        return TAPPED, resume(turn)
    chosen = f"{day:%d-%m-%Y}" + (f" {at}" if at else "")
    return chosen, _next(turn, _with(flow.data, wish_date=day.isoformat(), wish_times=[at] if at else None))


def confirm(turn: Turn, action: Any) -> Tuple[str, Answer]:
    title, flow = say(turn, chat_texts.CONFIRM), chat_flow.load(turn)
    if flow and flow.flow == FLOW and flow.step == DONE and flow.id == action.flow_id \
            and flow.data.get("confirmed_version") == action.version:
        return title, _booked(turn, flow.data)  # the answer to the first tap did not arrive
    flow = _current(turn, action, "confirm")
    return (title, _book(turn, flow)) if flow else (TAPPED, resume(turn))


def change(turn: Turn, action: Any) -> Tuple[str, Answer]:
    flow = _current(turn, action, "confirm")
    return (say(turn, chat_texts.CHANGE), _ask_change(turn, flow.data)) if flow else (TAPPED, resume(turn))


TAP_HANDLERS = {"select_doctor": select_doctor, "select_date": select_slot, "select_slot": select_slot,
                "confirm": confirm, "change": change}
