"""My appointments, rescheduling, changing the doctor and cancelling inside the chat, with the rules of the
Appointments tab (booking_service).

What is known so far is kept in the flow's data. `_show` asks for the first thing that is missing:
patient -> appointment -> what to change -> (doctor) -> date and time -> confirm. Every step reads the
appointment again, which also checks that it belongs to the account. Nothing is changed before the patient has
confirmed it on a card, and the old time is only given up together with getting the new one.
"""
import os
import re
import uuid
from datetime import date
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from mobile_api.errors import (
    ALREADY_CANCELLED, CANNOT_RESCHEDULE, DOCTOR_UNAVAILABLE, SLOT_IN_PAST, SLOT_TAKEN, VALIDATION_ERROR, MobileError,
)
from mobile_api.services import (
    booking_service, chat_booking, chat_flow, chat_routing, chat_texts, doctor_service, patient_scope,
)
from mobile_api.services.chat_booking import TAPPED, join, say
from mobile_api.services.chat_flow import Answer, Flow, Turn

Data = Dict[str, Any]
Appointment = Dict[str, Any]

FLOW = "appointments"
DONE = "done"
VIEW, RESCHEDULE, CANCEL = "view", "reschedule", "cancel"
INTENTS = {VIEW: "APPOINTMENT_STATUS", RESCHEDULE: "RESCHEDULE_APPOINTMENT", CANCEL: "CANCEL_APPOINTMENT"}
TIME, DOCTOR = "time", "doctor"  # what to change
SAME, OTHER = "same", "other"  # the department of the new doctor
MAX_PAST = 10


class Scope(NamedTuple):
    title: str
    text: str
    nothing: str


UPCOMING, PAST, CANCELLED = "upcoming", "past", "cancelled"
SCOPES = {UPCOMING: Scope(chat_texts.UPCOMING, chat_texts.MY_UPCOMING, chat_texts.NO_UPCOMING),
          PAST: Scope(chat_texts.PAST_VISITS, chat_texts.PAST_LIST, chat_texts.NO_PAST),
          CANCELLED: Scope(chat_texts.IS_CANCELLED, chat_texts.CANCELLED_LIST, chat_texts.NO_CANCELLED)}
# BOOKED is the database's word for an appointment that is not confirmed yet.
STATUSES = {"CONFIRMED": chat_texts.IS_CONFIRMED, "BOOKED": chat_texts.IS_PENDING, "COMPLETED": chat_texts.IS_COMPLETED,
            "CANCELLED": chat_texts.IS_CANCELLED, "RESCHEDULED": chat_texts.IS_RESCHEDULED,
            "NO_SHOW": chat_texts.IS_MISSED}
_NOT_VISITS = ("CANCELLED", "RESCHEDULED")

# The service requires a reason, but for the patient it is optional. Same texts as in the app's screens.
RESCHEDULE_REASON = "Rescheduled by the patient in the mobile app"
DOCTOR_REASON = "Doctor changed by the patient in the mobile app"
CANCEL_REASON = "Cancelled by the patient in the mobile app"


def _active(turn: Turn) -> Optional[Flow]:
    flow = chat_flow.load(turn)
    return flow if flow and flow.flow == FLOW and flow.step != DONE else None


def _with(data: Data, **changes: Any) -> Data:
    """The data with these changes. None removes a value."""
    return {k: v for k, v in {**data, **changes}.items() if v is not None}


def _answer(turn: Turn, data: Data, text: str, cards: List[Dict[str, Any]], chips=()) -> Answer:
    return Answer(text, INTENTS[data["mode"]], list(chips), cards=cards, reset=True)


def _front_desk(turn: Turn) -> str:
    number = (os.getenv("HOSPITAL_SUPPORT_PHONE") or "").strip()  # like GET /hospital/config
    return say(turn, chat_texts.FRONT_DESK, name=number) if number else say(turn, chat_texts.FRONT_DESK_NO_NUMBER)


# ─── For whom ────────────────────────────────────────────────────────────────

def _several(turn: Turn) -> bool:
    return len(patient_scope.load_account_patients(turn.phone).ids) > 1


def _named_patients(turn: Turn, text: str) -> Optional[List[Dict[str, Any]]]:
    """The family members the text means, None when it names nobody."""
    relations, people = chat_booking.family_mention(text), chat_booking.account(turn)
    if relations is not None:
        return [p for p in people if not p["is_self"] and (not relations or p["relationship"] in relations)]
    if re.search(r"\b(dr|doctor)\b", text, re.I):  # a doctor can have the same first name
        return None
    return [p for p in people if p["name"].lower().split()[0] in _words(text)] or None


def _known_patient(turn: Turn) -> Optional[int]:
    """Who this is about without asking: chosen a moment ago, chosen in the app, or the only one."""
    flow = chat_flow.load(turn)
    if flow and flow.flow == FLOW and flow.data.get("patient_id"):
        return flow.data["patient_id"]
    people = chat_booking.account(turn)
    is_self = any(p["is_self"] for p in people if p["id"] == turn.patient["id"])
    return None if is_self and len(people) > 1 else turn.patient["id"]


def _ask_patient(turn: Turn, data: Data, note: str = "") -> Answer:
    chat_flow.save(turn, FLOW, "patient", _with(data, patient_id=None, booking_id=None))
    chips = [{"id": f"ma_patient_{p['id']}", "title": chat_booking.patient_label(turn, p)}
             for p in chat_booking.account(turn)]
    return _answer(turn, data, join(note, say(turn, chat_texts.FOR_WHOM)), [], chips)


# ─── The table ───────────────────────────────────────────────────────────────

def _rows(turn: Turn, patient_id: Optional[int], scope: str) -> List[Appointment]:
    """Upcoming ones the soonest first, the others the latest first. `patient_id` None: the whole account."""
    rows = booking_service.list_appointments(turn.phone, patient_id, "upcoming" if scope == UPCOMING else "past")
    if scope == UPCOMING:
        return [a for a in rows if a["status"] in ("CONFIRMED", "BOOKED")]
    return [a for a in rows if (a["status"] in _NOT_VISITS) == (scope == CANCELLED)]


def _changeable(rows: List[Appointment], mode: str) -> List[Appointment]:
    return [a for a in rows if a["can_cancel" if mode == CANCEL else "can_reschedule"]]


def _item(turn: Turn, appointment: Appointment) -> Dict[str, Any]:
    status = appointment["status"] or ""
    return {**{k: appointment[k] for k in ("booking_id", "doctor_name", "department", "date", "time", "status")},
            "status_label": say(turn, STATUSES[status]) if status in STATUSES else status.capitalize() or "-",
            "patient_name": appointment["patient_name"] if _several(turn) else None}


def _row(turn: Turn, appointment: Appointment) -> Dict[str, Any]:
    buttons = []
    if appointment["can_reschedule"]:
        buttons.append({"type": RESCHEDULE, "title": say(turn, chat_texts.RESCHEDULE)})
    if appointment["can_cancel"]:
        buttons.append({"type": CANCEL, "title": say(turn, chat_texts.CANCEL)})
    return {**_item(turn, appointment), "patient_name": None, "buttons": buttons}


def _table(turn: Turn, data: Data, rows: List[Appointment], scope: str, text: str) -> Answer:
    """All rows are of one patient."""
    flow = chat_flow.save(turn, FLOW, "choose", {**data, "booking_ids": [a["booking_id"] for a in rows]})
    columns = {"when": chat_texts.CHANGE_TIME, "doctor": chat_texts.CHANGE_DOCTOR, "department": chat_texts.DEPARTMENT,
               "status": chat_texts.STATUS, "booking_id": chat_texts.BOOKING_ID}
    card = flow.card("appointment_table", title=say(turn, SCOPES[scope].title),
                     patient_name=rows[0]["patient_name"] if _several(turn) else None,
                     columns={k: say(turn, v) for k, v in columns.items()}, appointments=[_row(turn, a) for a in rows])
    return _answer(turn, data, text, [card], _list_chips(turn, scope))


def _list_chips(turn: Turn, scope: str) -> List[Dict[str, str]]:
    chips = [] if scope == UPCOMING else chat_booking.menu_chips(turn, "btn_my_appts")
    chips += [{"id": f"ma_{s}", "title": say(turn, SCOPES[s].title)} for s in (PAST, CANCELLED) if s != scope]
    if _several(turn):
        chips.append({"id": "ma_whom", "title": say(turn, chat_texts.OTHER_PATIENT)})
    return chips + chat_booking.menu_chips(turn, "btn_main_menu")


def _list(turn: Turn, data: Data, note: str = "", only: Optional[List[Appointment]] = None) -> Answer:
    """`only`: the ones that fit what the patient wrote."""
    mode, scope = data["mode"], data.get("scope", UPCOMING)
    rows = only or _rows(turn, data["patient_id"], scope)
    if mode != VIEW:
        can = _changeable(rows, mode)
        if not can:
            chat_flow.save(turn, FLOW, DONE, data)
            text = join(note, say(turn, chat_texts.NOTHING_TO_CHANGE), _front_desk(turn) if rows else "")
            chips = chat_booking.menu_chips(turn, "btn_book_appt", "btn_my_appts", "btn_main_menu")
            return _answer(turn, data, text, [], chips)
        if len(can) == 1 and not note:
            return _show(turn, {**data, "booking_id": can[0]["booking_id"]})
        question = chat_texts.WHICH_RESCHEDULE if mode == RESCHEDULE else chat_texts.WHICH_CANCEL
        return _table(turn, data, can, UPCOMING, join(note, say(turn, question)))
    if not rows:
        chat_flow.save(turn, FLOW, DONE, data)
        book = chat_booking.menu_chips(turn, "btn_book_appt") if scope == UPCOMING else []
        return _answer(turn, data, join(note, say(turn, SCOPES[scope].nothing)), [], book + _list_chips(turn, scope))
    more = scope != UPCOMING and len(rows) > MAX_PAST
    text = join(note, say(turn, SCOPES[scope].text), say(turn, chat_texts.ONLY_LATEST) if more else "")
    return _table(turn, data, rows[:MAX_PAST] if more else rows, scope, text)


# ─── Which appointment ───────────────────────────────────────────────────────

def _words(text: str) -> set:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) > 2}


def _narrow(rows: List[Appointment], text: str, by_date: bool) -> List[Appointment]:
    """The appointments that fit the doctor and the date in the text. What fits none is ignored."""
    words = _words(text)
    day = chat_booking.wish_in(text).get("wish_date") if by_date else None
    for fits in (lambda a: words & _words(" ".join(chat_booking.name_words(a["doctor_name"] or ""))),
                 lambda a: day and a["date"] == day):
        rows = [a for a in rows if fits(a)] or rows
    return rows


def _shown(turn: Turn) -> Optional[str]:
    """The appointment the last answer was about, when it was only one."""
    flow = _active(turn)
    if flow is None:
        return None
    listed = flow.data.get("booking_ids") or []
    return flow.data.get("booking_id") or (listed[0] if len(listed) == 1 else None)


def start(turn: Turn, mode: str, text: str = "", booking_ids: Optional[List[str]] = None,
          change: Optional[str] = None) -> Answer:
    """`booking_ids`: what the patient named, empty when there is no such appointment."""
    data, note = _with({"mode": mode}, change=change), ""
    if mode == RESCHEDULE and change != DOCTOR:
        # "from Monday to Friday": the new time comes last.
        data.update(chat_booking.wish_in(text.rsplit(" to ", 1)[-1]))
    if booking_ids and len(booking_ids) == 1:
        return _show(turn, {**data, "booking_id": booking_ids[0]})
    if booking_ids is not None:
        note, text = say(turn, chat_texts.APPOINTMENT_NOT_FOUND), ""

    named = _named_patients(turn, text)
    if named is not None and len(named) != 1:
        return _ask_patient(turn, data, "" if named else say(turn, chat_texts.UNKNOWN_FAMILY))
    patient_id = named[0]["id"] if named else None

    rows = _rows(turn, patient_id, UPCOMING)
    fitting = _narrow(rows, text, by_date=mode != RESCHEDULE)
    if mode != VIEW and not note:
        shown = _shown(turn)
        if shown and not named and len(fitting) == len(rows):
            return _show(turn, {**data, "booking_id": shown})  # "cancel it", below the appointment
        can = _changeable(fitting, mode)
        if len(fitting) < len(rows) and len(can) == 1:
            return _show(turn, {**data, "booking_id": can[0]["booking_id"]})
    patient_id = patient_id or _known_patient(turn)
    if patient_id is None and mode != VIEW:  # no question when there is only one possible answer
        people = {a["patient_id"] for a in _changeable(fitting, mode)} or {turn.patient["id"]}
        patient_id = people.pop() if len(people) == 1 else None
    if patient_id is None:
        return _ask_patient(turn, data, note)
    only = [a for a in fitting if a["patient_id"] == patient_id] if len(fitting) < len(rows) else None
    return _list(turn, {**data, "patient_id": patient_id}, note, only)


# ─── One appointment ─────────────────────────────────────────────────────────

def _show(turn: Turn, data: Data, note: str = "") -> Answer:
    """The question that comes next, with the appointment as it is now."""
    if not data.get("booking_id"):
        return _list(turn, data, note) if data.get("patient_id") else _ask_patient(turn, data, note)
    appointment = booking_service.get_appointment(turn.phone, data["booking_id"])  # checks the account
    data = _with(data, patient_id=appointment["patient_id"], booking_ids=None)
    if data["mode"] == VIEW:
        scope = CANCELLED if appointment["status"] in _NOT_VISITS else UPCOMING if appointment["can_cancel"] else PAST
        return _table(turn, _with(data, booking_id=None), [appointment], scope,
                      join(note, say(turn, chat_texts.ONE_APPOINTMENT)))
    if not _changeable([appointment], data["mode"]):
        return _refuse(turn, data, appointment, note)
    doctor = data.get("new_doctor") or {"id": appointment["doctor_id"], "name": appointment["doctor_name"] or "-",
                                        "department": appointment["department"]}
    data = {**data, "old_date": appointment["date"], "old_time": appointment["time"],
            "old_doctor_id": appointment["doctor_id"], "doctor_id": doctor["id"], "doctor_name": doctor["name"]}
    if data["mode"] == CANCEL:
        return _ask_cancel(turn, data, appointment, note)
    if data.get("change") == DOCTOR and not data.get("new_doctor"):
        return _ask_doctor(turn, data, appointment, note)
    if not (data.get("change") or data.get("wish_date") or data.get("wish_times")):
        return _ask_change(turn, data, appointment, note)
    return _ask_time(turn, data, appointment, doctor, note)


def _refuse(turn: Turn, data: Data, appointment: Appointment, note: str) -> Answer:
    text = chat_texts.CANNOT_CANCEL if data["mode"] == CANCEL else chat_texts.CANNOT_RESCHEDULE
    chat_flow.save(turn, FLOW, DONE, {"mode": data["mode"], "patient_id": data["patient_id"]})
    card = {"type": "appointment_actions", "appointment": _item(turn, appointment), "buttons": []}
    return _answer(turn, data, join(note, say(turn, text, name=appointment["booking_id"]), _front_desk(turn)), [card],
                   chat_booking.menu_chips(turn, "btn_book_appt", "btn_my_appts", "btn_main_menu"))


def _actions(turn: Turn, data: Data, step: str, appointment: Appointment, text: str,
             buttons: List[Tuple[str, str]]) -> Answer:
    flow = chat_flow.save(turn, FLOW, step, data)
    card = flow.card("appointment_actions", appointment=_item(turn, appointment),
                     buttons=[{"type": kind, "title": say(turn, title)} for kind, title in buttons])
    return _answer(turn, data, text, [card])


def _ask_cancel(turn: Turn, data: Data, appointment: Appointment, note: str) -> Answer:
    return _actions(turn, data, "cancel", appointment, join(note, say(turn, chat_texts.CANCEL_QUESTION)),
                    [("confirm_cancel", chat_texts.YES_CANCEL), ("keep", chat_texts.KEEP)])


def _ask_change(turn: Turn, data: Data, appointment: Appointment, note: str) -> Answer:
    return _actions(turn, data, "options", appointment, join(note, say(turn, chat_texts.ASK_CHANGE)),
                    [("change_time", chat_texts.OTHER_TIME), ("change_doctor", chat_texts.OTHER_DOCTOR),
                     (CANCEL, chat_texts.CANCEL_INSTEAD)])


# ─── Another doctor ──────────────────────────────────────────────────────────

def _ask_doctor(turn: Turn, data: Data, appointment: Appointment, note: str) -> Answer:
    where, everyone = data.get("department"), doctor_service.list_doctors()
    if data.get("choices"):  # doctors with the same name
        named = [d for d in everyone if d["id"] in data["choices"]]
        return (_doctors(turn, data, named, join(note, say(turn, chat_texts.WHICH_DOCTOR)))
                or _ask_department(turn, data, appointment, note))
    if not where:
        chat_flow.save(turn, FLOW, "where", data)
        return _answer(turn, data, join(note, say(turn, chat_texts.SAME_OR_DIFFERENT)), [], [
            {"id": "ma_same", "title": say(turn, chat_texts.SAME_DEPARTMENT)},
            {"id": "ma_other", "title": say(turn, chat_texts.DIFFERENT_DEPARTMENT)}])
    if where == OTHER:
        return _ask_department(turn, data, appointment, note)
    name = (appointment["department"] or "-") if where == SAME else where["name"]
    symptom = where != SAME and where.get("symptom")
    text = say(turn, chat_texts.SEE_DEPARTMENT if symptom else chat_texts.DEPARTMENT_DOCTORS, name=name)
    return (_doctors(turn, data, [d for d in everyone if d["department"] == name], join(note, text))
            or _ask_department(turn, data, appointment, join(note, say(turn, chat_texts.NO_OTHER_DOCTORS, name=name))))


def _doctors(turn: Turn, data: Data, doctors: List[Dict[str, Any]], text: str) -> Optional[Answer]:
    """Those with a free time, without the doctor the patient has now. None when there are none."""
    doctors = chat_booking.available([d for d in doctors if d["id"] != data["old_doctor_id"]])
    if not doctors:
        return None
    flow = chat_flow.save(turn, FLOW, "doctor", {**data, "doctor_ids": [d["id"] for d in doctors]})
    return _answer(turn, data, text, [chat_booking.doctor_card(flow, doctors)])


def _ask_department(turn: Turn, data: Data, appointment: Appointment, note: str) -> Answer:
    data = _with(data, department=OTHER, choices=None)
    chat_flow.save(turn, FLOW, "department", data)
    chips = [{"id": f"ma_dept_{d['id']}", "title": d["name"]} for d in chat_routing.bookable()
             if d["name"] != appointment["department"]]
    return _answer(turn, data, join(note, say(turn, chat_texts.ASK_NEW_DEPARTMENT)), [], chips)


def _choose_doctor(turn: Turn, data: Data, doctor: Dict[str, Any]) -> Answer:
    data = _with(data, choices=None, doctor_ids=None, date=None, time=None)
    if doctor["id"] == data["old_doctor_id"]:  # typed the name of the doctor the appointment is with
        return _show(turn, _with(data, change=TIME, new_doctor=None, department=None))
    return _show(turn, {**data, "new_doctor": {k: doctor[k] for k in ("id", "name", "department")}})


def _typed_doctor(turn: Turn, flow: Flow, text: str, normalized: str) -> Optional[Answer]:
    """The text as a doctor, department or symptom. The same routing as for a new booking."""
    data = _with(flow.data, choices=None, doctor_ids=None)
    if re.fullmatch(r"\W*(the\s+)?same(\s+(one|department))?\W*", text, re.I) \
            or _is(turn, text, chat_texts.SAME_DEPARTMENT):
        return _show(turn, {**data, "department": SAME})
    if re.fullmatch(r"\W*(an?\s+)?(different|other|another)(\s+(one|department))?\W*", text, re.I) \
            or _is(turn, text, chat_texts.DIFFERENT_DEPARTMENT):
        return _show(turn, {**data, "department": OTHER})
    doctors = chat_booking.named_doctors(text, None, bare=True)
    if len(doctors) == 1:
        return _choose_doctor(turn, data, doctors[0])
    if doctors:
        return _show(turn, {**data, "choices": [d["id"] for d in doctors]})
    if chat_routing.is_other_topic(text):
        return None
    match, unsure = chat_booking.match_department(flow, text, normalized, False)
    if match and match.emergency:
        return chat_booking.EMERGENCY
    if match:
        account = patient_scope.assert_patient_access(turn.phone, data["patient_id"])
        patient = next(r for r in account.rows if r["id"] == data["patient_id"])
        match = chat_routing.for_patient(match, patient, chat_routing.bookable())
        return _show(turn, {**data, "department": {"name": match.department, "symptom": match.symptom}})
    return _show(turn, data, say(turn, chat_texts.UNSURE_DEPARTMENT)) if unsure else None


# ─── Date, time and confirming ───────────────────────────────────────────────

def _ask_time(turn: Turn, data: Data, appointment: Appointment, doctor: Dict[str, Any], note: str) -> Answer:
    if not data.get("time"):
        data, note, dates, slots = chat_booking.find_time(turn, {**data, "change": data.get("change") or TIME}, note)
        if not dates:  # another doctor, or back to the question what to change
            return _show(turn, _with(_options(data), change=DOCTOR if data.get("new_doctor") else None), note)
        if not data.get("time"):
            return chat_booking.ask_time(turn, FLOW, data, note, dates, slots, INTENTS[RESCHEDULE],
                                         mode="reschedule", booking_id=data["booking_id"])
    # Every confirm card has an own key, so repeated taps on it change the appointment once.
    flow = chat_flow.save(turn, FLOW, "confirm", {**data, "key": str(uuid.uuid4())})
    card = flow.card(
        "confirm_booking", mode="reschedule", patient_name=appointment["patient_name"], reason=appointment["reason"],
        old_label=say(turn, chat_texts.OLD), old_date=data["old_date"], old_time=data["old_time"],
        old_doctor_name=appointment["doctor_name"] or "-", old_department=appointment["department"],
        new_label=say(turn, chat_texts.NEW), date=data["date"], time=data["time"], doctor_name=doctor["name"],
        department=doctor["department"],
        buttons=[{"type": "confirm", "title": say(turn, chat_texts.CONFIRM)},
                 {"type": "change", "title": say(turn, chat_texts.CHANGE)},
                 {"type": "keep", "title": say(turn, chat_texts.KEEP)}])
    return _answer(turn, data, join(note, say(turn, chat_texts.CHECK_DETAILS)), [card])


def _options(data: Data) -> Data:
    """Back to the question what to change."""
    return _with(data, change=None, new_doctor=None, department=None, choices=None, doctor_ids=None, date=None, time=None)


def _changed_elsewhere(data: Data, appointment: Appointment) -> bool:
    return any(appointment[now] != data[then]
               for now, then in (("date", "old_date"), ("time", "old_time"), ("doctor_id", "old_doctor_id")))


def _again(turn: Turn, data: Data, note: str) -> Answer:
    return _show(turn, _with(data, time=None), say(turn, note))


def _reschedule(turn: Turn, flow: Flow, reason: Optional[str] = None) -> Answer:
    data = flow.data
    appointment = booking_service.get_appointment(turn.phone, data["booking_id"])
    if appointment["can_reschedule"]:
        if all(appointment[k] == data[k] for k in ("date", "time", "doctor_id")):
            return _finish(turn, flow, data["booking_id"])  # saved before, but that answer did not arrive
        if _changed_elsewhere(data, appointment):
            return _again(turn, data, chat_texts.APPOINTMENT_CHANGED)
    day = date.fromisoformat(data["date"])
    try:
        if data.get("new_doctor"):
            result = booking_service.change_doctor(turn.phone, data["booking_id"], data["doctor_id"], day, data["time"],
                                                   reason or DOCTOR_REASON, data["key"])
        else:
            result = booking_service.reschedule(turn.phone, data["booking_id"], day, data["time"],
                                                reason or RESCHEDULE_REASON, idempotency_key=data["key"])
    except MobileError as error:
        if error.error_code in (CANNOT_RESCHEDULE, ALREADY_CANCELLED):
            return _show(turn, data)  # says why
        if error.error_code not in (SLOT_TAKEN, SLOT_IN_PAST, DOCTOR_UNAVAILABLE):
            raise
        doctor_service.forget_available_dates(data["doctor_id"])
        return _again(turn, data, chat_texts.SLOT_GONE_KEPT)
    return _finish(turn, flow, result["booking_id"])


def _cancel(turn: Turn, flow: Flow) -> Answer:
    data = flow.data
    appointment = booking_service.get_appointment(turn.phone, data["booking_id"])
    if appointment["can_cancel"] and _changed_elsewhere(data, appointment):
        return _again(turn, data, chat_texts.APPOINTMENT_CHANGED)
    try:
        booking_service.cancel(turn.phone, data["booking_id"], CANCEL_REASON)
    except MobileError as error:
        if error.error_code == VALIDATION_ERROR:  # no longer allowed by now
            return _show(turn, data)
        if error.error_code != ALREADY_CANCELLED:
            raise
    return _finish(turn, flow, data["booking_id"])


def _finish(turn: Turn, flow: Flow, booking_id: str) -> Answer:
    """`booking_id`: a new one when the doctor was changed."""
    data = {**flow.data, "result_id": booking_id, "confirmed_version": flow.version}
    chat_flow.save(turn, FLOW, DONE, data)
    return _finished(turn, data)


def _finished(turn: Turn, data: Data) -> Answer:
    appointment = booking_service.get_appointment(turn.phone, data["result_id"])
    menu = chat_booking.menu_chips(turn, "btn_my_appts", "btn_main_menu")
    if data["mode"] == CANCEL:
        card = {"type": "appointment_actions", "appointment": _item(turn, appointment), "buttons": []}
        return _answer(turn, data, say(turn, chat_texts.CANCELLED), [card],
                       [{"id": "ma_again", "title": say(turn, chat_texts.BOOK_AGAIN)}, *menu])
    text = (say(turn, chat_texts.DOCTOR_CHANGED, name=appointment["doctor_name"] or "-") if data.get("new_doctor")
            else say(turn, chat_texts.RESCHEDULED))
    card = {"type": "booking_confirmed", "title": say(turn, chat_texts.BOOKING_UPDATED),
            **{k: appointment[k] for k in ("booking_id", "patient_name", "department", "reason", "date", "time")},
            "doctor_name": appointment["doctor_name"] or "-"}
    return _answer(turn, data, text, [card], menu)


def _keep(turn: Turn, data: Data) -> Answer:
    chat_flow.save(turn, FLOW, DONE, data)
    return _answer(turn, data, say(turn, chat_texts.KEPT), [],
                   chat_booking.menu_chips(turn, "btn_my_appts", "btn_main_menu"))


# ─── Messages and quick replies ──────────────────────────────────────────────

_APPOINTMENT = re.compile(
    r"\b(appointments?|appts?|bookings?)\b|அப்பாயி|சந்திப்பு|अपॉइ|अपॉइं|अपाइ|అపాయింట్|അപ്പോയിന്റ്|ಅಪಾಯಿಂಟ್|اپائنٹمنٹ|اپوائنٹمنٹ",
    re.I)
_CHANGE = re.compile(
    r"\b(re-?\s?schedul\w*|postpone|prepone|(change|move|shift)\b.*\b(appointments?|appts?|booking))\b"
    r"|மாற்ற|बदल|మార్చ|മാറ്റ|ಬದಲ|بدل|تبدیل", re.I)
_CHANGE_DOCTOR = re.compile(r"\b(change|switch|replace)\b.*\b(doctors?|docters?|dr)\b", re.I)
_OTHER_DOCTOR = re.compile(r"\b(different|another|other)\s+(doctor|docter|dr)\b", re.I)
_DOCTOR = re.compile(r"மருத்துவ|டாக்டர|डॉक्टर|డాక్టర|ഡോക്ട|ವೈದ್ಯ|ಡಾಕ್ಟ|ڈاکٹر")
_SHOW = re.compile(r"^\W*(show |see |view )?my bookings?\W*$|காட்டு|பார்க்க|दिखा|देख|చూపించ|చూడ|കാണ|ತೋರಿಸ|ನೋಡ|دکھا|دیکھ", re.I)
_PAST_WORDS = re.compile(
    r"\b(past|previous|old|earlier|completed)\b.*\b(appointments?|appts?|bookings?)\b|\b(past|previous)\s+visits?\b", re.I)
_CANCELLED_WORDS = re.compile(r"\bcancell?ed\s+(appointments?|appts?|bookings?)\b", re.I)
_OTHER_CANCEL = re.compile(r"\b(bills?|payments?|polic(y|ies)|refunds?|charges?|fees?|insurance|admission|surgery)\b", re.I)
_OTHER_VIEW = re.compile(r"\b(bring|carry|prepare|documents?|need|where|fees?|cost|bills?|insurance|reports?|timings?)\b", re.I)

_YES = re.compile(r"\W*(yes|yeah|ok|okay|confirm|confirmed|sure|correct)(\s+please)?\W*", re.I)
_YES_CANCEL = re.compile(r"\W*(yes|yeah|ok|okay|confirm|sure)\W*(please)?\W*(cancel\s*(it|this|(the |my )?appointment)?)?\W*", re.I)
_KEEP = re.compile(r"\W*(no|stop|quit|exit|never\s?mind|don'?t( cancel)?|(no\W+)?keep(\s+(it|this|the|my|appointment))*)\W*", re.I)
_STOP_CHANGE = re.compile(r"\W*(cancel|stop|quit|exit|never\s?mind|keep(\s+(it|this|the|my|appointment))*)\W*", re.I)

_BUTTONS = {"btn_my_appts": VIEW, "btn_appt_details": VIEW, "btn_cancel_appt": CANCEL, "btn_reschedule_appt": RESCHEDULE}
# The agent's buttons for one appointment. None of them cancels: the patient still has to confirm.
_ONE = {"appt": VIEW, "cancel_existing": CANCEL, "exec_cancel": CANCEL, "confirm_cancel": CANCEL,
        "reschedule_existing": RESCHEDULE}
_ONE_BUTTON = re.compile(r"btn_(appt(?=_\d)|cancel_existing|exec_cancel|confirm_cancel|reschedule_existing)_.+", re.I)


def offers_appointments(button_ids: List[str]) -> Optional[str]:
    """What the agent wants to do with one of the appointments it lists."""
    return next((_ONE[m.group(1).lower()] for m in map(_ONE_BUTTON.fullmatch, button_ids) if m), None)


def _wanted(text: str, normalized: str, named: bool) -> Optional[str]:
    """`named`: an appointment is mentioned, by that word or by its number."""
    import agent.intent_detector as intent_detector
    if re.search(r"\bcancers?\b", text, re.I):
        normalized = text  # the spelling correction makes "cancel" of it
    intents = {intent_detector.detect_intent(t, "GREETING") for t in (text, normalized)}
    if INTENTS[CANCEL] in intents:
        return None if _OTHER_CANCEL.search(text) else CANCEL
    if INTENTS[RESCHEDULE] in intents or (named and _CHANGE.search(text)):
        return RESCHEDULE
    if (named and (INTENTS[VIEW] in intents or _SHOW.search(text))) and not _OTHER_VIEW.search(text):
        return VIEW
    return None


def _wants_other_doctor(flow: Optional[Flow], text: str) -> bool:
    return bool(_CHANGE_DOCTOR.search(text) or (flow and _OTHER_DOCTOR.search(text))
                or (_DOCTOR.search(text) and _CHANGE.search(text)))


def _wanted_scope(turn: Turn, text: str) -> Optional[str]:
    if _CANCELLED_WORDS.search(text) or _is(turn, text, SCOPES[CANCELLED].title):
        return CANCELLED
    to_change = re.search(r"\bcancel\b", text, re.I) or _CHANGE.search(text) or _OTHER_VIEW.search(text)
    return PAST if (_PAST_WORDS.search(text) and not to_change) or _is(turn, text, SCOPES[PAST].title) else None


def _scoped(turn: Turn, scope: str, text: str = "") -> Answer:
    data, named = {"mode": VIEW, "scope": scope}, _named_patients(turn, text)
    if named is None:
        patient_id = _known_patient(turn)
    else:
        patient_id = named[0]["id"] if len(named) == 1 else None
    return _list(turn, {**data, "patient_id": patient_id}) if patient_id else _ask_patient(turn, data)


def _tapped_chip(turn: Turn, button: str) -> Tuple[str, Answer]:
    """A quick reply of this module: ma_<choice>."""
    choice, _, number = button[len("ma_"):].partition("_")
    if choice in (PAST, CANCELLED):
        return say(turn, SCOPES[choice].title), _scoped(turn, choice)
    if choice == "whom":
        return say(turn, chat_texts.OTHER_PATIENT), _ask_patient(turn, {"mode": VIEW})
    flow = chat_flow.load(turn)
    step, data = (flow.step, flow.data) if flow and flow.flow == FLOW else ("", {})
    if choice == "patient" and re.fullmatch(r"\d{1,9}", number):
        patient_scope.assert_patient_access(turn.phone, int(number))
        patient = next(p for p in chat_booking.account(turn) if p["id"] == int(number))
        data = data if step == "patient" else {"mode": VIEW}
        return chat_booking.patient_label(turn, patient), _list(turn, {**data, "patient_id": patient["id"]})
    if choice == "again":
        cancelled = data.get("result_id") if step == DONE else None
        return say(turn, chat_texts.BOOK_AGAIN), (
            chat_booking.again(turn, booking_service.get_appointment(turn.phone, cancelled)) if cancelled
            else chat_booking.start(turn))
    if choice in (SAME, OTHER) and step == "where":
        title = chat_texts.SAME_DEPARTMENT if choice == SAME else chat_texts.DIFFERENT_DEPARTMENT
        return say(turn, title), _show(turn, {**data, "department": choice})
    if choice == "dept" and step == "department":
        for department in chat_routing.bookable():
            if str(department["id"]) == number:
                return department["name"], _show(turn, {**data, "department": {"name": department["name"]}})
    return TAPPED, resume(turn)


def message(turn: Turn, button: Optional[str], text: str, normalized: str, references: List[str],
            booking_ids: List[str], to_book: bool) -> Optional[Tuple[str, Answer]]:
    """(what the patient chose or wrote, the answer), or None when it is about something else.
    `references`: the booking numbers in the message; `booking_ids`: the appointments that really exist.
    The caller has checked that they belong to the account."""
    if button:
        if button.startswith("ma_"):
            return _tapped_chip(turn, button)
        one = _ONE_BUTTON.fullmatch(button)
        if one:
            return text, start(turn, _ONE[one.group(1).lower()], booking_ids=booking_ids)
        mode = _BUTTONS.get(button.lower())
        return (text, start(turn, mode)) if mode else None

    flow, booking = _active(turn), chat_booking.is_active(turn)
    named = booking_ids if references else None
    scope = None if references or to_book else _wanted_scope(turn, text)
    if scope:
        return text, _scoped(turn, scope, text)
    if not booking and _wants_other_doctor(flow, text):
        return text, start(turn, RESCHEDULE, text, named, change=DOCTOR)
    explicit = bool(references or _APPOINTMENT.search(text))
    mode = _wanted(text, normalized, explicit)
    if to_book and not (explicit and mode in (CANCEL, RESCHEDULE)):
        return None
    if booking_ids and not mode and re.fullmatch(r"\W*[a-z]*[\s_-]*[\w-]*\d\W*", text, re.I):
        mode = VIEW  # nothing but the number
    if not (mode and explicit) or _KEEP.fullmatch(text) or (flow and flow.step == "cancel"):
        answer = _typed_answer(turn, flow, text, normalized) if flow else None
        if answer:
            return text, answer
    if not mode or (not explicit and booking):  # "cancel" is about that booking
        return None
    return text, start(turn, mode, text, named)


def _typed_answer(turn: Turn, flow: Flow, text: str, normalized: str) -> Optional[Answer]:
    """The text as the answer to the question of the current step."""
    data, step = flow.data, flow.step
    if step == "cancel":
        if _YES_CANCEL.fullmatch(text) or _is(turn, text, chat_texts.YES_CANCEL):
            return _cancel(turn, flow)
        if _KEEP.fullmatch(text) or _is(turn, text, chat_texts.KEEP):
            return _keep(turn, data)
        return None
    if step == "options" and _is(turn, text, chat_texts.CANCEL_INSTEAD):
        return _show(turn, {**data, "mode": CANCEL})
    # Next to the button "Cancel instead", the word "cancel" means the appointment.
    if (_KEEP if step == "options" else _STOP_CHANGE).fullmatch(text) or _is(turn, text, chat_texts.KEEP):
        return _keep(turn, data)
    if step == "patient":
        meant = chat_booking.meant_patients(turn, text)
        return _list(turn, {**data, "patient_id": meant[0]["id"]}) if len(meant) == 1 else None
    if step == "choose":
        rows = [booking_service.get_appointment(turn.phone, b) for b in data["booking_ids"]]
        fitting = _narrow(rows, text, by_date=True)
        if len(fitting) == 1 < len(rows) and len(text.split()) <= 6:
            return _show(turn, {**data, "booking_id": fitting[0]["booking_id"]})
    if step == "options":
        if re.fullmatch(r"\W*(the\s+)?(doctor|dr)\W*", text, re.I) or _is(turn, text, chat_texts.OTHER_DOCTOR):
            return _show(turn, {**data, "change": DOCTOR})
        if re.fullmatch(r"\W*(change\b\W*)?((the|or|and|my|date|day|time|slot)\b\W*)+", text, re.I) \
                or _is(turn, text, chat_texts.OTHER_TIME):
            return _show(turn, {**data, "change": TIME})
    if step in ("where", "department", "doctor"):
        return _typed_doctor(turn, flow, text, normalized)
    if step == "confirm":
        if _YES.fullmatch(text) or _is(turn, text, chat_texts.CONFIRM):
            return _reschedule(turn, flow)
        if re.fullmatch(r"\W*(no|change|edit|wrong)\W*", text, re.I) or _is(turn, text, chat_texts.CHANGE):
            return _show(turn, _options(data))
        if re.fullmatch(r"\W*(no|change|edit|wrong)(\s+(the\s+)?(date|time))+\W*", text, re.I):
            return _show(turn, _with(data, date=None, time=None))
    if step in ("options", "slot", "confirm") and len(text.split()) <= 6:
        wish = chat_booking.wish_in(text)
        if wish:
            return _show(turn, {**_with(data, time=None), **wish})
    return None


def _is(turn: Turn, text: str, title: str) -> bool:
    return text.strip().lower() == say(turn, title).lower()


# ─── Taps ────────────────────────────────────────────────────────────────────

def resume(turn: Turn) -> Answer:
    """After a tap on an old card: the step the conversation is really at."""
    flow = _active(turn)
    if flow is None:
        return chat_booking.resume(turn)
    return _show(turn, flow.data, say(turn, chat_texts.OLD_CHOICE))


def owns(turn: Turn, action: Any) -> bool:
    """Booking uses some of the same actions, so for those the running flow decides."""
    flow = chat_flow.load(turn)
    return action.type in _OWN or bool(flow and flow.flow == FLOW)


def tap(turn: Turn, action: Any) -> Tuple[str, Answer]:
    flow = chat_flow.load(turn)
    if flow is None or flow.flow != FLOW or flow.id != action.flow_id:
        return TAPPED, resume(turn)
    if flow.step == DONE and action.type in ("confirm", "confirm_cancel") \
            and flow.data.get("confirmed_version") == action.version:
        title = chat_texts.CONFIRM if action.type == "confirm" else chat_texts.YES_CANCEL
        return say(turn, title), _finished(turn, flow.data)  # the answer to the first tap did not arrive
    if flow.version != action.version or action.type not in _STEPS.get(flow.step, ()):
        return TAPPED, resume(turn)

    data, payload, kind = flow.data, action.payload, action.type
    if flow.step == "choose":
        if payload.booking_id not in data["booking_ids"]:
            return TAPPED, resume(turn)
        title = chat_texts.RESCHEDULE if kind == RESCHEDULE else chat_texts.CANCEL
        # "change my doctor" or a date, said before the appointment was chosen, still counts.
        said = data if data["mode"] == kind else {"mode": kind}
        return f"{say(turn, title)}: {payload.booking_id}", _show(turn, {**said, "booking_id": payload.booking_id})
    if kind == CANCEL:
        return say(turn, chat_texts.CANCEL_INSTEAD), _show(turn, {"mode": CANCEL, "booking_id": data["booking_id"]})
    if kind == "change_time":
        return say(turn, chat_texts.OTHER_TIME), _show(turn, {**data, "change": TIME})
    if kind == "change_doctor":
        return say(turn, chat_texts.OTHER_DOCTOR), _show(turn, {**data, "change": DOCTOR})
    if kind == "select_doctor":
        doctor = next((d for d in doctor_service.list_doctors() if d["id"] == payload.doctor_id), None)
        if doctor is None or doctor["id"] not in data["doctor_ids"]:  # no longer active, or not on the card
            return TAPPED, resume(turn)
        return doctor["name"], _choose_doctor(turn, data, doctor)
    if kind in ("select_date", "select_slot"):
        if payload.date is None:
            return TAPPED, resume(turn)
        return (f"{payload.date:%d-%m-%Y} {payload.time or ''}".strip(),
                _show(turn, {**data, "wish_date": payload.date.isoformat(),
                             "wish_times": [payload.time] if payload.time else []}))
    if kind == "confirm":
        return say(turn, chat_texts.CONFIRM), _reschedule(turn, flow, payload.reason)
    if kind == "change":
        return say(turn, chat_texts.CHANGE), _show(turn, _options(data))
    if kind == "confirm_cancel":
        return say(turn, chat_texts.YES_CANCEL), _cancel(turn, flow)
    return say(turn, chat_texts.KEEP), _keep(turn, data)


# What can be tapped at each step.
_STEPS = {"choose": (RESCHEDULE, CANCEL), "options": ("change_time", "change_doctor", CANCEL),
          "doctor": ("select_doctor",), "slot": ("select_date", "select_slot"),
          "confirm": ("confirm", "change", "keep"), "cancel": ("confirm_cancel", "keep")}
_OWN = {RESCHEDULE, CANCEL, "change_time", "change_doctor", "confirm_cancel", "keep"}
