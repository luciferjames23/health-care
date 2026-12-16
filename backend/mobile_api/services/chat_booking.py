"""Booking inside the chat: department, then doctor. The rules are those of the Book tab (doctor_service)."""
import re
from typing import Any, Dict, List, Optional, Tuple

from mobile_api.errors import MobileError
from mobile_api.services import chat_flow, chat_routing, chat_texts, doctor_service
from mobile_api.services.chat_flow import Answer, Flow, Turn

INTENT = "BOOK_APPOINTMENT"
FLOW = "book"
EMERGENCY = Answer("", "EMERGENCY")  # the caller gives the emergency text
DAYS_AHEAD = doctor_service.MAX_DAYS

# Words that can stand next to a doctor's name without changing what the message means.
_NAME_FILLERS = set("a an the i we my to for with is it ok okay yes please want would like need see meet consult "
                    "choose select book appointment doctor docter dr mr mrs ms".split())
_TITLES = {"dr", "mr", "mrs", "ms", "prof"}


def _text(turn: Turn, text: str, **values: str) -> str:
    return chat_texts.app_text(text, turn.language, **values)


# ─── Department ──────────────────────────────────────────────────────────────

def _department_chips() -> List[Dict[str, str]]:
    return [{"id": f"btn_dept_{d['id']}", "title": d["name"]} for d in chat_routing.bookable()]


def ask_department(turn: Turn, advice: str = "", question: str = chat_texts.ASK_PROBLEM,
                   data: Optional[Dict[str, Any]] = None) -> Answer:
    chat_flow.save(turn, FLOW, "department", data or {})
    text = _text(turn, question)
    return Answer(f"{advice}\n\n{text}" if advice else text, INTENT, _department_chips(), reset=True)


def _available(doctors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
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


def _doctor_list(turn: Turn, doctors: List[Dict[str, Any]], text: str, data: Dict[str, Any],
                 department: Optional[str] = None) -> Answer:
    flow = chat_flow.save(turn, FLOW, "doctor", {**data, "doctor_ids": [d["id"] for d in doctors]})
    card = flow.card("doctor_list", department_id=data.get("department_id"), department=department, doctors=[
        {k: d.get(k) for k in ("id", "name", "specialization", "qualification", "experience_years",
                               "consultation_fee", "next_date")} for d in doctors])
    return Answer(text, INTENT, cards=[card], reset=True)


def show_department(turn: Turn, department_id: int, department: str, complaint: Optional[str] = None,
                    advice: str = "") -> Answer:
    """`complaint`: what the patient wrote, kept as the reason for the visit."""
    data = {"department_id": department_id, "reason": complaint}
    doctors = _available(doctor_service.list_doctors(department_id))
    if not doctors:
        return ask_department(turn, _text(turn, chat_texts.NO_DOCTORS, name=department), chat_texts.OTHER_DEPARTMENT,
                              {"reason": complaint})
    text = advice or _text(turn, chat_texts.SEE_DEPARTMENT if complaint else chat_texts.DEPARTMENT_DOCTORS,
                           name=department)
    return _doctor_list(turn, doctors, text, data, department)


def tapped_department(turn: Turn, department_id: int) -> Tuple[str, Answer]:
    flow = chat_flow.load(turn)
    complaint = flow.data.get("reason") if flow and flow.step == "department" else None
    for department in chat_routing.bookable():
        if department["id"] == department_id:
            return department["name"], show_department(turn, department_id, department["name"], complaint)
    return "Selected an option", ask_department(turn)


def route(turn: Turn, text: str, normalized: str, wants_booking: bool) -> Optional[Answer]:
    """For a symptom, disease or department in the text. None: the message is about something else."""
    if chat_routing.is_other_topic(text):
        return None
    match = chat_routing.find((text, normalized))
    departments = chat_routing.bookable()
    flow = chat_flow.load(turn)
    asked = bool(flow and flow.step == "department")
    by_model = match is None and not _is_small_talk(text) and (asked or chat_routing.is_complaint(text))
    if by_model:
        match = chat_routing.ask_model(text, departments)
    if match is None:
        if by_model and (asked or wants_booking):
            return ask_department(turn, question=chat_texts.UNSURE_DEPARTMENT, data={"reason": text[:500]})
        return None
    if match.emergency:
        return EMERGENCY
    match = chat_routing.for_patient(match, turn.patient, departments)
    return show_department(turn, match.department_id, match.department, text[:500])


def _is_small_talk(text: str) -> bool:
    """A greeting, or a question that the agent has an own answer for."""
    import agent.intent_detector as intent_detector
    return (bool(re.fullmatch(r"\W*(yes|no|ok|okay|hi|hello|thanks|thank you|menu)?\W*", text, re.I))
            or intent_detector.detect_intent(text, "GREETING") not in ("UNKNOWN", INTENT, "SYMPTOM_GUIDANCE"))


# ─── Doctor ──────────────────────────────────────────────────────────────────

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


def typed_doctor(turn: Turn, text: str, wants_booking: bool) -> Optional[Answer]:
    titled = re.search(r"\b(dr|doctor)\b", text, re.I)
    flow = chat_flow.load(turn)
    flow = flow if flow and flow.flow == FLOW else None
    if not (titled or flow):
        return None
    # "Book Dr. Moorthy tomorrow" has more words than the name, but can only mean a booking.
    bare = not (wants_booking and titled)
    doctors = _named_doctors(text, flow.data.get("department_id") if flow else None, bare)
    if len(doctors) == 1:
        return choose_doctor(turn, doctors[0], flow)
    if not doctors:
        return None
    available = _available(doctors)
    if not available:
        return ask_department(turn, _text(turn, chat_texts.NO_FREE_TIME, name=doctors[0]["name"]),
                              chat_texts.OTHER_DEPARTMENT)
    reason = flow.data.get("reason") if flow else None
    return _doctor_list(turn, available, _text(turn, chat_texts.WHICH_DOCTOR), {"reason": reason})


def choose_doctor(turn: Turn, doctor: Dict[str, Any], flow: Optional[Flow]) -> Answer:
    data = {"reason": flow.data.get("reason") if flow else None, "doctor_id": doctor["id"],
            "department_id": doctor["department_id"]}
    chat_flow.save(turn, FLOW, "date", data)
    return Answer(_text(turn, chat_texts.DOCTOR_CHOSEN, name=doctor["name"]), INTENT, reset=True, action={
        "type": "open_booking", "title": _text(turn, chat_texts.OPEN_DOCTOR), "doctor_id": doctor["id"]})


def tapped_doctor(turn: Turn, doctor_id: int) -> Tuple[str, Answer]:
    """A button of the agent, or a doctor on a card."""
    flow = chat_flow.load(turn)
    try:
        doctor = doctor_service.get_doctor(doctor_id)
    except MobileError:  # no longer active
        return "Selected an option", ask_department(turn)
    return doctor["name"], choose_doctor(turn, doctor, flow if flow and flow.flow == FLOW else None)


def agent_doctors(turn: Turn, doctor_ids: List[int], advice: str) -> Answer:
    """The doctors the agent offers, as a card below its advice."""
    doctors = _available([d for d in doctor_service.list_doctors() if d["id"] in doctor_ids])
    if not doctors:
        return ask_department(turn, advice)
    departments = {(d["department_id"], d["department"]) for d in doctors}
    department_id, department = departments.pop() if len(departments) == 1 else (None, None)
    return _doctor_list(turn, doctors, advice, {"department_id": department_id}, department)


# ─── Taps on cards ───────────────────────────────────────────────────────────

def resume(turn: Turn) -> Answer:
    """After a tap on an old card: the step the conversation is really at."""
    flow = chat_flow.load(turn)
    outdated = _text(turn, chat_texts.CARD_OUTDATED)
    if flow and flow.flow == FLOW and flow.step == "doctor":
        doctors = _available([d for d in doctor_service.list_doctors() if d["id"] in flow.data.get("doctor_ids", [])])
        if doctors:
            return _doctor_list(turn, doctors, _text(turn, chat_texts.CHOOSE_AGAIN), flow.data)
    return Answer(outdated, "CARD_OUTDATED")


def select_doctor(turn: Turn, action: Any) -> Tuple[str, Answer]:
    flow = chat_flow.current(turn, action)
    if flow is None or flow.step != "doctor" or action.payload.doctor_id not in flow.data.get("doctor_ids", []):
        return "Selected an option", resume(turn)
    return tapped_doctor(turn, action.payload.doctor_id)


TAP_HANDLERS = {"select_doctor": select_doctor}
