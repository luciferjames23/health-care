"""My appointments, rescheduling and cancelling inside the chat, with the rules of the Appointments tab
(booking_service).

The lists show the appointments of the whole account, because a family member's appointment can be booked
in any of its chats. Nothing is changed before the patient has confirmed it on a card. Rescheduling and
cancelling have no idempotency key, so a repeat that finds its work already done counts as a success.
"""
import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from mobile_api.errors import (
    ALREADY_CANCELLED, CANNOT_RESCHEDULE, DOCTOR_UNAVAILABLE, SLOT_IN_PAST, SLOT_TAKEN, VALIDATION_ERROR, MobileError,
)
from mobile_api.services import booking_service, chat_booking, chat_flow, chat_texts, doctor_service, patient_scope
from mobile_api.services.chat_booking import TAPPED, join, say
from mobile_api.services.chat_flow import Answer, Flow, Turn

Data = Dict[str, Any]
Appointment = Dict[str, Any]

FLOW = "appointments"
DONE = "done"
VIEW, RESCHEDULE, CANCEL = "view", "reschedule", "cancel"
INTENTS = {VIEW: "APPOINTMENT_STATUS", RESCHEDULE: "RESCHEDULE_APPOINTMENT", CANCEL: "CANCEL_APPOINTMENT"}
MAX_PAST = 10
PAST_CHIP = "ma_past"

# The service requires a reason, but for the patient it is optional. Same texts as in the app's screens.
RESCHEDULE_REASON = "Rescheduled by the patient in the mobile app"
CANCEL_REASON = "Cancelled by the patient in the mobile app"


def _active(turn: Turn) -> Optional[Flow]:
    flow = chat_flow.load(turn)
    return flow if flow and flow.flow == FLOW and flow.step != DONE else None


def _with(data: Data, **changes: Any) -> Data:
    return {k: v for k, v in {**data, **changes}.items() if v is not None}


def _answer(turn: Turn, data: Data, text: str, cards: List[Dict[str, Any]], chips=()) -> Answer:
    return Answer(text, INTENTS[data["mode"]], list(chips), cards=cards, reset=True)


# ─── Choosing an appointment ─────────────────────────────────────────────────

def _upcoming(turn: Turn) -> List[Appointment]:
    return [a for a in booking_service.list_appointments(turn.phone, None, "upcoming") if a["can_cancel"]]


def _item(turn: Turn, appointment: Appointment) -> Dict[str, Any]:
    several = len(patient_scope.load_account_patients(turn.phone).ids) > 1
    return {**{k: appointment[k] for k in ("booking_id", "doctor_name", "department", "date", "time", "status")},
            "patient_name": appointment["patient_name"] if several else None}


def _words(text: str) -> set:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) > 2}


def _narrow(turn: Turn, rows: List[Appointment], text: str, by_date: bool) -> List[Appointment]:
    """The appointments that fit the doctor, family member and date in the text. What fits none is ignored."""
    words, relations = _words(text), chat_booking.family_mention(text)
    related = {p["id"] for p in patient_scope.load_account_patients(turn.phone).summaries()
               if not p["is_self"] and p["relationship"] in (relations or ())}
    day = chat_booking.wish_in(text).get("wish_date") if by_date else None
    for fits in (lambda a: words & _words(" ".join(chat_booking.name_words(a["doctor_name"] or ""))),
                 lambda a: a["patient_id"] in related or words & _words(a["patient_name"]),
                 lambda a: day and a["date"] == day):
        rows = [a for a in rows if fits(a)] or rows
    return rows


def _choose(turn: Turn, data: Data, rows: List[Appointment], note: str = "") -> Answer:
    if not rows:
        chat_flow.save(turn, FLOW, DONE, data)
        chips = [*chat_booking.menu_chips(turn, "btn_book_appt"), _past_chip(turn),
                 *chat_booking.menu_chips(turn, "btn_main_menu")]
        return _answer(turn, data, join(note, say(turn, chat_texts.NO_UPCOMING)), [], chips)
    flow = chat_flow.save(turn, FLOW, "choose", {**data, "booking_ids": [a["booking_id"] for a in rows]})
    question = {VIEW: chat_texts.MY_UPCOMING, RESCHEDULE: chat_texts.WHICH_RESCHEDULE,
                CANCEL: chat_texts.WHICH_CANCEL}[data["mode"]]
    card = flow.card("appointment_list", appointments=[_item(turn, a) for a in rows])
    return _answer(turn, data, join(note, say(turn, question)), [card],
                   [_past_chip(turn)] if data["mode"] == VIEW else [])


def _past_chip(turn: Turn) -> Dict[str, str]:
    return {"id": PAST_CHIP, "title": say(turn, chat_texts.PAST)}


def _past(turn: Turn) -> Answer:
    """Cancelled ones too, also when their date is still to come."""
    data = {"mode": VIEW}
    rows = booking_service.list_appointments(turn.phone, None, "past")[:MAX_PAST]
    if not rows:
        chat_flow.save(turn, FLOW, DONE, data)
        return _answer(turn, data, say(turn, chat_texts.NO_PAST), [], chat_booking.menu_chips(turn, "btn_my_appts"))
    flow = chat_flow.save(turn, FLOW, "choose", {**data, "booking_ids": [a["booking_id"] for a in rows]})
    card = flow.card("appointment_list", appointments=[_item(turn, a) for a in rows])
    return _answer(turn, data, say(turn, chat_texts.PAST_LIST), [card], chat_booking.menu_chips(turn, "btn_my_appts"))


def start(turn: Turn, mode: str, text: str = "", booking_ids: Optional[List[str]] = None, note: str = "") -> Answer:
    """`booking_ids`: what the patient named, empty when there is no such appointment."""
    data: Data = {"mode": mode}
    if mode == RESCHEDULE:
        # "from Monday to Friday": the new time comes last.
        data.update(chat_booking.wish_in(text.rsplit(" to ", 1)[-1]))
    if booking_ids and len(booking_ids) == 1:
        return _show(turn, {**data, "booking_id": booking_ids[0]}, note)
    if booking_ids is not None:
        note = join(note, say(turn, chat_texts.APPOINTMENT_NOT_FOUND))
    rows = _narrow(turn, _upcoming(turn), text, by_date=mode != RESCHEDULE)
    flow = _active(turn)
    shown = flow.data.get("booking_id") if flow else None
    if len(rows) > 1 and mode != VIEW and shown in [a["booking_id"] for a in rows]:
        return _show(turn, {**data, "booking_id": shown}, note)  # "cancel it", below the appointment
    if len(rows) == 1 and booking_ids is None:
        return _show(turn, {**data, "booking_id": rows[0]["booking_id"]}, note)
    return _choose(turn, data, rows, note)


# ─── One appointment ─────────────────────────────────────────────────────────

def _show(turn: Turn, data: Data, note: str = "") -> Answer:
    """The question of the current step, with the appointment as it is now."""
    if not data.get("booking_id"):
        return _choose(turn, data, _upcoming(turn), note)
    appointment = booking_service.get_appointment(turn.phone, data["booking_id"])  # checks the account
    if data["mode"] == VIEW:
        return _details(turn, data, appointment, note)
    if not appointment["can_cancel" if data["mode"] == CANCEL else "can_reschedule"]:
        text = chat_texts.CANNOT_CANCEL if data["mode"] == CANCEL else chat_texts.CANNOT_RESCHEDULE
        return _details(turn, {"mode": data["mode"], "booking_id": data["booking_id"]}, appointment,
                        join(note, say(turn, text, name=appointment["booking_id"])))
    data = {**data, "old_date": appointment["date"], "old_time": appointment["time"],
            "doctor_id": appointment["doctor_id"], "doctor_name": appointment["doctor_name"]}
    return (_ask_cancel if data["mode"] == CANCEL else _ask_time)(turn, data, appointment, note)


def _details(turn: Turn, data: Data, appointment: Appointment, note: str) -> Answer:
    buttons = []
    if appointment["can_reschedule"]:
        buttons.append({"type": "reschedule", "title": say(turn, chat_texts.RESCHEDULE)})
    if appointment["can_cancel"]:
        buttons.append({"type": "cancel", "title": say(turn, chat_texts.CANCEL_APPOINTMENT)})
    flow = chat_flow.save(turn, FLOW, "details", data)
    card = flow.card("appointment_actions", appointment=_item(turn, appointment), buttons=buttons)
    text = note or say(turn, chat_texts.ONE_APPOINTMENT)
    return _answer(turn, data, text, [card], [*chat_booking.menu_chips(turn, "btn_my_appts"), _past_chip(turn)])


def _ask_cancel(turn: Turn, data: Data, appointment: Appointment, note: str) -> Answer:
    flow = chat_flow.save(turn, FLOW, "cancel", data)
    card = flow.card("appointment_actions", appointment=_item(turn, appointment), buttons=[
        {"type": "confirm_cancel", "title": say(turn, chat_texts.YES_CANCEL)},
        {"type": "keep", "title": say(turn, chat_texts.KEEP)}])
    return _answer(turn, data, join(note, say(turn, chat_texts.CANCEL_QUESTION)), [card])


def _ask_time(turn: Turn, data: Data, appointment: Appointment, note: str) -> Answer:
    if not data.get("time"):
        data, note, dates, slots = chat_booking.find_time(turn, data, note)
        if not dates:
            return _details(turn, {"mode": VIEW, "booking_id": data["booking_id"]}, appointment, note)
        if not data.get("time"):
            return chat_booking.ask_time(turn, FLOW, data, note, dates, slots, INTENTS[RESCHEDULE],
                                         mode="reschedule", booking_id=data["booking_id"])
    flow = chat_flow.save(turn, FLOW, "confirm", data)
    card = flow.card("confirm_booking", mode="reschedule", old_date=data["old_date"], old_time=data["old_time"],
                     **_card_details(appointment), date=data["date"], time=data["time"], buttons=[
                         {"type": "confirm", "title": say(turn, chat_texts.CONFIRM)},
                         {"type": "change", "title": say(turn, chat_texts.CHANGE)},
                         {"type": "keep", "title": say(turn, chat_texts.KEEP)}])
    return _answer(turn, data, join(note, say(turn, chat_texts.CHECK_DETAILS)), [card])


def _card_details(appointment: Appointment) -> Dict[str, Any]:
    return {"patient_name": appointment["patient_name"], "doctor_name": appointment["doctor_name"] or "-",
            "department": appointment["department"], "reason": appointment["reason"]}


# ─── Changing it ─────────────────────────────────────────────────────────────

def _changed_elsewhere(data: Data, appointment: Appointment) -> bool:
    return any(appointment[now] != data[then]
               for now, then in (("date", "old_date"), ("time", "old_time"), ("doctor_id", "doctor_id")))


def _again(turn: Turn, data: Data, note: str) -> Answer:
    return _show(turn, _with(data, time=None), say(turn, note))


def _reschedule(turn: Turn, flow: Flow, reason: Optional[str] = None) -> Answer:
    data = flow.data
    appointment = booking_service.get_appointment(turn.phone, data["booking_id"])
    if not (appointment["can_reschedule"] and (appointment["date"], appointment["time"]) == (data["date"], data["time"])):
        # Otherwise an earlier attempt was saved, but its answer did not arrive.
        if appointment["can_reschedule"] and _changed_elsewhere(data, appointment):
            return _again(turn, data, chat_texts.APPOINTMENT_CHANGED)
        try:
            booking_service.reschedule(turn.phone, data["booking_id"], date.fromisoformat(data["date"]), data["time"],
                                       reason or RESCHEDULE_REASON)
        except MobileError as error:
            if error.error_code == CANNOT_RESCHEDULE:
                return _show(turn, data)  # says why
            if error.error_code not in (SLOT_TAKEN, SLOT_IN_PAST, DOCTOR_UNAVAILABLE):
                raise
            doctor_service.forget_available_dates(data["doctor_id"])
            return _again(turn, data, chat_texts.SLOT_GONE_KEPT)
    return _finish(turn, flow)


def _cancel(turn: Turn, flow: Flow) -> Answer:
    data = flow.data
    appointment = booking_service.get_appointment(turn.phone, data["booking_id"])
    if appointment["can_cancel"] and _changed_elsewhere(data, appointment):
        return _again(turn, data, chat_texts.APPOINTMENT_CHANGED)
    try:
        booking_service.cancel(turn.phone, data["booking_id"], CANCEL_REASON)
    except MobileError as error:
        if error.error_code == VALIDATION_ERROR:  # it has started by now
            return _show(turn, data)
        if error.error_code != ALREADY_CANCELLED:
            raise
    return _finish(turn, flow)


def _finish(turn: Turn, flow: Flow) -> Answer:
    data = {**flow.data, "confirmed_version": flow.version}
    chat_flow.save(turn, FLOW, DONE, data)
    return _finished(turn, data)


def _finished(turn: Turn, data: Data) -> Answer:
    appointment = booking_service.get_appointment(turn.phone, data["booking_id"])
    if data["mode"] == CANCEL:
        text = chat_texts.CANCELLED
        card = {"type": "appointment_actions", "appointment": _item(turn, appointment), "buttons": []}
    else:
        text = chat_texts.RESCHEDULED
        card = {"type": "booking_confirmed", "booking_id": data["booking_id"], **_card_details(appointment),
                "date": appointment["date"], "time": appointment["time"]}
    return _answer(turn, data, say(turn, text), [card], chat_booking.menu_chips(turn, "btn_my_appts", "btn_main_menu"))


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
    r"|மாற்ற|बदल|మార్చ|മാറ്റ|ಬದಲ|بدل", re.I)
_SHOW = re.compile(r"^\W*(show |see |view )?my bookings?\W*$|காட்டு|பார்க்க|दिखा|देख|చూపించ|చూడ|കാണ|ತೋರಿಸ|ನೋಡ|دکھا|دیکھ", re.I)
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


def message(turn: Turn, button: Optional[str], text: str, normalized: str, references: List[str],
            booking_ids: List[str], to_book: bool) -> Optional[Tuple[str, Answer]]:
    """(what the patient chose or wrote, the answer), or None when it is about something else.
    `references`: the booking numbers in the message; `booking_ids`: the appointments that really exist.
    The caller has checked that they belong to the account."""
    if button:
        if button == PAST_CHIP:
            return say(turn, chat_texts.PAST), _past(turn)
        one = _ONE_BUTTON.fullmatch(button)
        if one:
            return text, start(turn, _ONE[one.group(1).lower()], booking_ids=booking_ids)
        mode = _BUTTONS.get(button.lower())
        return (text, start(turn, mode)) if mode else None

    explicit = bool(references or _APPOINTMENT.search(text))
    mode = _wanted(text, normalized, explicit)
    if to_book and not (explicit and mode in (CANCEL, RESCHEDULE)):
        return None
    if booking_ids and not mode and re.fullmatch(r"\W*[a-z]*[\s_-]*[\w-]*\d\W*", text, re.I):
        mode = VIEW  # nothing but the number
    flow = _active(turn)
    if not (mode and explicit) or _KEEP.fullmatch(text) or (flow and flow.step == "cancel"):
        answer = _typed_answer(turn, flow, text) if flow else None
        if answer:
            return text, answer
    if not mode or (not explicit and chat_booking.is_active(turn)):  # "cancel" is about that booking
        return None
    return text, start(turn, mode, text, booking_ids if references else None)


def _typed_answer(turn: Turn, flow: Flow, text: str) -> Optional[Answer]:
    """The text as the answer to the question of the current step."""
    data, step = flow.data, flow.step
    if step == "cancel":
        if _YES_CANCEL.fullmatch(text) or _is(turn, text, chat_texts.YES_CANCEL):
            return _cancel(turn, flow)
        if _KEEP.fullmatch(text) or _is(turn, text, chat_texts.KEEP):
            return _keep(turn, data)
        return None
    if step in ("choose", "slot", "confirm") and (_STOP_CHANGE.fullmatch(text) or _is(turn, text, chat_texts.KEEP)):
        return _keep(turn, data)
    if step == "choose":
        rows = [booking_service.get_appointment(turn.phone, b) for b in data["booking_ids"]]
        fitting = _narrow(turn, rows, text, by_date=True)
        if len(fitting) == 1 < len(rows) and len(text.split()) <= 6:
            return _show(turn, {**_without_list(data), "booking_id": fitting[0]["booking_id"]})
    if step == "confirm":
        if _YES.fullmatch(text) or _is(turn, text, chat_texts.CONFIRM):
            return _reschedule(turn, flow)
        if re.fullmatch(r"\W*(no|change|edit|wrong)(\s+(the\s+)?(date|time))*\W*", text, re.I) \
                or _is(turn, text, chat_texts.CHANGE):
            return _show(turn, _with(data, date=None, time=None))
    if step in ("slot", "confirm") and len(text.split()) <= 6:
        wish = chat_booking.wish_in(text)
        if wish:
            return _show(turn, {**_with(data, time=None), **wish})
    return None


def _is(turn: Turn, text: str, title: str) -> bool:
    return text.strip().lower() == say(turn, title).lower()


def _without_list(data: Data) -> Data:
    return _with(data, booking_ids=None)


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
    if kind == "select_appointment":
        if payload.booking_id not in data["booking_ids"]:
            return TAPPED, resume(turn)
        appointment = booking_service.get_appointment(turn.phone, payload.booking_id)
        chosen = f"{appointment['doctor_name']}, {_day(appointment['date'])} {appointment['time']}"
        return chosen, _show(turn, {**_without_list(data), "booking_id": payload.booking_id})
    if kind in (RESCHEDULE, CANCEL):
        title = chat_texts.RESCHEDULE if kind == RESCHEDULE else chat_texts.CANCEL_APPOINTMENT
        return say(turn, title), _show(turn, {"mode": kind, "booking_id": data["booking_id"]})
    if kind in ("select_date", "select_slot"):
        if payload.date is None:
            return TAPPED, resume(turn)
        day = payload.date.isoformat()
        return (f"{_day(day)} {payload.time or ''}".strip(),
                _show(turn, {**data, "wish_date": day, "wish_times": [payload.time] if payload.time else []}))
    if kind == "confirm":
        return say(turn, chat_texts.CONFIRM), _reschedule(turn, flow, payload.reason)
    if kind == "change":
        return say(turn, chat_texts.CHANGE), _show(turn, _with(data, date=None, time=None))
    if kind == "confirm_cancel":
        return say(turn, chat_texts.YES_CANCEL), _cancel(turn, flow)
    return say(turn, chat_texts.KEEP), _keep(turn, data)


def _day(day: str) -> str:
    return f"{date.fromisoformat(day):%d-%m-%Y}"


# What can be tapped at each step.
_STEPS = {"choose": ("select_appointment",), "details": (RESCHEDULE, CANCEL), "slot": ("select_date", "select_slot"),
          "confirm": ("confirm", "change", "keep"), "cancel": ("confirm_cancel", "keep")}
_OWN = {"select_appointment", RESCHEDULE, CANCEL, "confirm_cancel", "keep"}
