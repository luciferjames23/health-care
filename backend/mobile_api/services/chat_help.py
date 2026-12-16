"""Hospital information, the front desk and the emergency number inside the chat.

"Request a call back" asks for the patient, the time and a note. Patient and time are in the ids of the quick
replies. Only the note needs a step in the conversation's flow, because it is typed.
"""
import re
from typing import Any, Dict, List, Optional, Tuple

from mobile_api.errors import RATE_LIMITED, MobileError
from mobile_api.services import callback_service, chat_booking, chat_flow, chat_texts, hospital_info, patient_scope
from mobile_api.services.chat_booking import say
from mobile_api.services.chat_flow import Answer, Flow, Turn

FLOW = "callback"
NOTE, DONE, STOPPED = "note", "done", "stopped"
INFO_INTENT, STAFF_INTENT = "HOSPITAL_INFORMATION", "TALK_TO_STAFF"

TIMES = {"NOW": chat_texts.TIME_NOW, "MORNING": chat_texts.TIME_MORNING, "AFTERNOON": chat_texts.TIME_AFTERNOON,
         "EVENING": chat_texts.TIME_EVENING}

_INFO_BUTTONS = ("btn_hosp_info",)
_STAFF_BUTTONS = ("btn_cat_staff", "btn_talk_staff_exec")
# Only the request itself. "Talk to staff about my bill" and questions are still for the agent.
_INFO_TEXT = re.compile(r"\W*(the\s+)?hospital\s+(info|information|details)\W*", re.I)
_STAFF_TEXT = re.compile(
    r"\W*(please\s+)?((i\s+)?(want|need|would\s+like)\s+to\s+)?(talk|speak)\s+(to|with)\s+(an?\s+|the\s+)?"
    r"(hospital\s+)?(staff|front\s+desk|reception|receptionist)(\s+please)?\W*", re.I)
_CANCEL = re.compile(r"\W*(cancel|stop|quit|exit|never\s?mind|main\s+menu)\W*", re.I)


# ─── Cards ───────────────────────────────────────────────────────────────────

def _call(turn: Turn, title: str, number: str) -> Dict[str, str]:
    return {"kind": "call", "title": say(turn, title), "target": number}


def _open_help(turn: Turn) -> Dict[str, str]:
    return {"kind": "help", "title": say(turn, chat_texts.OPEN_HELP)}


def emergency_card(turn: Turn) -> Dict[str, Any]:
    """The number of the app's Emergency button."""
    own = hospital_info.emergency_phone()
    number = own or hospital_info.NATIONAL_EMERGENCY_PHONE
    return {"type": "contact", "emergency": True,
            "title": say(turn, chat_texts.EMERGENCY_TITLE if own else chat_texts.LOCAL_EMERGENCY),
            "rows": [{"label": say(turn, chat_texts.EMERGENCY_NUMBER), "value": number}],
            "links": [_call(turn, chat_texts.CALL_NOW, number)]}


def _info(turn: Turn) -> Answer:
    info = hospital_info.contact()
    rows = [{"label": say(turn, label), "value": value} for label, value in (
        (chat_texts.ADDRESS, info["address"]), (chat_texts.OPD_HOURS, info["opd_hours"]),
        (chat_texts.VISITING_HOURS, info["visiting_hours"]), (chat_texts.FACILITIES, ", ".join(info["facilities"])),
        (chat_texts.FRONT_DESK_LABEL, info["support_phone"]),
        (chat_texts.EMERGENCY_NUMBER, info["emergency_phone"])) if value]
    links = []
    if info["map_url"]:
        links.append({"kind": "map", "title": say(turn, chat_texts.OPEN_MAPS), "target": info["map_url"]})
    if info["support_phone"]:
        links.append(_call(turn, chat_texts.CALL_FRONT_DESK, info["support_phone"]))
    title = say(turn, chat_texts.HOSPITAL_INFO)
    card = {"type": "contact", "title": title, "rows": rows, "links": [*links, _open_help(turn)]}
    chips = [{"id": "btn_cat_staff", "title": say(turn, chat_texts.TALK_TO_STAFF)},
             *chat_booking.menu_chips(turn, "btn_book_appt", "btn_main_menu")]
    return Answer(title if rows else say(turn, chat_texts.FRONT_DESK_NO_NUMBER), INFO_INTENT, chips, cards=[card],
                  reset=True)


def _staff(turn: Turn) -> Answer:
    number = hospital_info.support_phone()
    rows = [{"label": say(turn, chat_texts.FRONT_DESK_LABEL), "value": number}] if number else []
    links = [_call(turn, chat_texts.CALL_FRONT_DESK, number)] if number else []
    card = {"type": "contact", "title": say(turn, chat_texts.TALK_TO_STAFF), "rows": rows,
            "links": [*links, _open_help(turn)]}
    chips = [{"id": "hs_callback", "title": say(turn, chat_texts.REQUEST_CALLBACK)}, *_menu(turn)]
    return Answer(say(turn, chat_texts.STAFF_TEXT), STAFF_INTENT, chips, cards=[card], reset=True)


# ─── Call back ───────────────────────────────────────────────────────────────

def _menu(turn: Turn) -> List[Dict[str, str]]:
    return chat_booking.menu_chips(turn, "btn_main_menu")


def _say(turn: Turn, text: str, chips: List[Dict[str, str]]) -> Answer:
    return Answer(say(turn, text), STAFF_INTENT, chips, reset=True)


def _cancel_chip(turn: Turn) -> Dict[str, str]:
    return {"id": "hs_cancel", "title": say(turn, chat_texts.CANCEL)}


def _ask_patient(turn: Turn) -> Answer:
    people = chat_booking.account(turn)
    if len(people) == 1:
        return _ask_time(turn, people[0]["id"])
    chips = [{"id": f"hs_patient_{p['id']}", "title": chat_booking.patient_label(turn, p)} for p in people]
    return _say(turn, chat_texts.FOR_WHOM, [*chips, _cancel_chip(turn)])


def _ask_time(turn: Turn, patient_id: int) -> Answer:
    chips = [{"id": f"hs_time_{patient_id}_{k}", "title": say(turn, v)} for k, v in TIMES.items()]
    return _say(turn, chat_texts.CALLBACK_WHEN, [*chips, _cancel_chip(turn)])


def _ask_note(turn: Turn, text: str) -> Answer:
    return _say(turn, text, [{"id": "hs_skip", "title": say(turn, chat_texts.SEND_WITHOUT_NOTE)}, _cancel_chip(turn)])


def _save(turn: Turn, flow: Flow, note: Optional[str]) -> Answer:
    try:
        callback_service.create(turn.phone, flow.data["patient_id"], flow.data["time"], note,
                                lambda: turn.conversation_id)
    except MobileError as error:
        if error.error_code != RATE_LIMITED:
            raise
        leave(turn)
        return _say(turn, chat_texts.CALLBACK_LIMIT, _menu(turn))
    chat_flow.save(turn, FLOW, DONE, {})
    return _say(turn, chat_texts.CALLBACK_SAVED, _menu(turn))


def _flow(turn: Turn) -> Optional[Flow]:
    flow = chat_flow.load(turn)
    return flow if flow and flow.flow == FLOW else None


def leave(turn: Turn) -> None:
    """The chat goes on with something else, so the next text is not the note."""
    flow = _flow(turn)
    if flow and flow.step == NOTE:
        chat_flow.save(turn, FLOW, STOPPED, {})


def _skip(turn: Turn) -> Tuple[str, Answer]:
    title, flow = say(turn, chat_texts.SEND_WITHOUT_NOTE), _flow(turn)
    if flow and flow.step == NOTE:
        return title, _save(turn, flow, None)
    # Done already: the answer to the first tap did not arrive.
    done = flow and flow.step == DONE
    return title, _say(turn, chat_texts.CALLBACK_SAVED if done else chat_texts.CARD_OUTDATED, _menu(turn))


def _tapped(turn: Turn, button: str) -> Tuple[str, Answer]:
    """A quick reply of this module: (its title, the answer)."""
    if button == "hs_callback":
        return say(turn, chat_texts.REQUEST_CALLBACK), _ask_patient(turn)
    if button == "hs_cancel":
        return say(turn, chat_texts.CANCEL), _say(turn, chat_texts.CALLBACK_STOPPED, _menu(turn))
    match = re.fullmatch(r"hs_(?:patient_(\d{1,9})|time_(\d{1,9})_([A-Z]+))", button)
    if match and match.group(1):
        patient_id = int(match.group(1))
        patient_scope.assert_patient_access(turn.phone, patient_id)
        patient = next(p for p in chat_booking.account(turn) if p["id"] == patient_id)
        return chat_booking.patient_label(turn, patient), _ask_time(turn, patient_id)
    if match and match.group(3) in TIMES:
        patient_id = int(match.group(2))
        patient_scope.assert_patient_access(turn.phone, patient_id)
        chat_flow.save(turn, FLOW, NOTE, {"patient_id": patient_id, "time": match.group(3)})
        return say(turn, TIMES[match.group(3)]), _ask_note(turn, chat_texts.CALLBACK_NOTE)
    return chat_booking.TAPPED, _say(turn, chat_texts.CARD_OUTDATED, _menu(turn))


# ─── Messages and quick replies ──────────────────────────────────────────────

def _is_title(turn: Turn, text: str, buttons: Tuple[str, ...]) -> bool:
    """The text is the title of a menu item, typed in the chat's language."""
    import agent.language_service as language_service
    titles = language_service.MENU_BUTTON_TRANSLATIONS.get(turn.language, {})
    return text.strip().casefold() in {titles[b].casefold() for b in buttons if titles.get(b)}


def message(turn: Turn, button: Optional[str], text: str) -> Optional[Tuple[str, Answer]]:
    """(what the patient chose or wrote, the answer), or None when it is about something else."""
    if button == "hs_skip":
        return _skip(turn)
    if button:
        leave(turn)
        if button.startswith("hs_"):
            return _tapped(turn, button)
        if button.lower() in _INFO_BUTTONS:
            return text, _info(turn)
        return (text, _staff(turn)) if button.lower() in _STAFF_BUTTONS else None
    flow = _flow(turn)
    if flow and flow.step == NOTE:
        if _CANCEL.fullmatch(text) or text.strip().casefold() == say(turn, chat_texts.CANCEL).casefold():
            leave(turn)
            return text, _say(turn, chat_texts.CALLBACK_STOPPED, _menu(turn))
        if len(text) > callback_service.MAX_NOTE:
            return text, _ask_note(turn, chat_texts.NOTE_TOO_LONG)
        return text, _save(turn, flow, text)
    if _INFO_TEXT.fullmatch(text) or _is_title(turn, text, _INFO_BUTTONS):
        return text, _info(turn)
    if _STAFF_TEXT.fullmatch(text) or _is_title(turn, text, _STAFF_BUTTONS):
        return text, _staff(turn)
    return None
