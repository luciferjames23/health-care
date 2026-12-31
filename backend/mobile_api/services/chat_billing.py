"""Bills, the outstanding balance, payments and insurance inside the chat. Read-only: nothing can be paid here.

The figures come from services/patient_360_service.py, the same functions that answer in WhatsApp. They are only
on the cards. The texts, which are saved in the chat history, name the section and the patient, and of a card only
its type and number of rows are saved (chat_adapter).
"""
import re
from datetime import date, datetime
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from mobile_api.errors import NOT_FOUND, MobileError
from mobile_api.services import (
    chat_appointments, chat_booking, chat_flow, chat_help, chat_routing, chat_texts, db, patient_scope, repo,
)
from mobile_api.services.chat_booking import TAPPED, join, say
from mobile_api.services.chat_flow import Answer, Turn
from services import appointment_payments

INTENT = "BILLING_AND_PAYMENTS"
FLOW = "billing"
PAGE = 10
CARD_TYPES = ("bill_table", "balance_summary", "payment_table", "insurance_status")
MENU, BILLS, BALANCE, PAYMENTS, INSURANCE = "menu", "bills", "balance", "payments", "insurance"
_PAY = "pay"

_SERVICE_PAYMENTS = 30  # patient_360_service returns no more than this
_REFUND = "REFUND-"  # payment_refund_service also writes a refund as a payment, with this in front

Row = Dict[str, Any]


def _ledger():
    import services.patient_360_service as patient_360_service
    return patient_360_service


# ─── Values ──────────────────────────────────────────────────────────────────

def _inr(value: Any) -> str:
    return "-" if value is None else f"₹{appointment_payments.to_money(value):,.2f}"


def _filled(value: Any) -> Optional[str]:
    """The service fills missing values with a dash or N/A."""
    text = str(value if value is not None else "").strip()
    return None if text in ("", "—", "-", "N/A", "None") else text


def _day(value: Any) -> Optional[str]:
    """The service writes "05 Dec 2026", with a time after it for payments."""
    try:
        return datetime.strptime(str(value or "")[:11], "%d %b %Y").date().isoformat()
    except ValueError:
        return None


def _last4(value: Any) -> Optional[str]:
    """None when the whole number would be shown."""
    number = re.sub(r"[\W_]", "", _filled(value) or "")
    return number[-4:] if len(number) > 4 else None


def _due(record: Row) -> bool:
    return (record.get("outstanding_balance") or 0) > 0


# ─── Sections ────────────────────────────────────────────────────────────────

class Found(NamedTuple):
    card: Optional[Row]
    older: bool = False
    note: str = ""


def _records(patient_id: int) -> List[Row]:
    """The newest first. The service lists the bills before the single charges."""
    records = _ledger().get_patient_unified_billing_statement(patient_id).get("records") or []
    return sorted(records, key=lambda r: _day(r.get("date")) or "", reverse=True)


def _columns(turn: Turn, **titles: str) -> Dict[str, str]:
    return {name: say(turn, title) for name, title in titles.items()}


def _bill(turn: Turn, record: Row) -> Row:
    if not _due(record):
        status, label = "PAID", chat_texts.IS_PAID
    elif (record.get("paid_amount") or 0) > 0:
        status, label = "PARTLY_PAID", chat_texts.IS_PARTLY_PAID
    else:
        status, label = "UNPAID", chat_texts.IS_UNPAID
    return {"date": _day(record.get("date")), "bill_no": _filled(record.get("bill_number")) or "-",
            "description": _filled(record.get("reason")) or _filled(record.get("department")) or "-",
            "amount": _inr(record.get("total_amount")), "status": status, "status_label": say(turn, label)}


def _bill_table(turn: Turn, records: List[Row]) -> Row:
    return {"type": "bill_table", "row_count": len(records), "title": say(turn, chat_texts.MY_BILLS),
            "columns": _columns(turn, date=chat_texts.DATE, bill_no=chat_texts.BILL_NO,
                                description=chat_texts.DESCRIPTION, amount=chat_texts.AMOUNT, status=chat_texts.STATUS),
            "bills": [_bill(turn, r) for r in records]}


def _bills(turn: Turn, patient_id: int, offset: int) -> Found:
    records = _records(patient_id)
    page = records[offset:offset + PAGE]
    if not page:
        return Found(None)
    return Found(_bill_table(turn, page), len(records) > offset + PAGE, counter(turn) if any(map(_due, page)) else "")


def _balance(turn: Turn, patient_id: int, offset: int) -> Found:
    statement = _ledger().get_patient_unified_billing_statement(patient_id)
    unpaid = [r for r in statement.get("records") or [] if _due(r)]
    if not unpaid:
        return Found(None)
    days = [day for day in (_day(r.get("date")) for r in unpaid) if day]
    return Found({"type": "balance_summary", "row_count": 1, "title": say(turn, chat_texts.OUTSTANDING),
                  "columns": _columns(turn, total_due=chat_texts.TOTAL_DUE, unpaid_bills=chat_texts.UNPAID_BILLS,
                                      oldest_unpaid=chat_texts.OLDEST_UNPAID),
                  "total_due": _inr((statement.get("summary") or {}).get("outstanding_balance")),
                  "unpaid_bills": len(unpaid), "oldest_unpaid": min(days, default=None)}, note=counter(turn))


_REFUNDED = {"REFUNDED": chat_texts.IS_REFUNDED, "PARTIALLY_REFUNDED": chat_texts.IS_PARTLY_REFUNDED}


def _payments(turn: Turn, patient_id: int, offset: int) -> Found:
    """Only money that was received, so not a payment link that nobody used."""
    listed = _ledger().get_patient_all_payment_history(patient_id) or []
    received = [p for p in listed if p.get("status") in appointment_payments.RECEIVED_PAYMENT_STATUSES
                and not str(p.get("transaction_reference") or "").startswith(_REFUND)]
    page = received[offset:offset + PAGE]
    if not page:
        return Found(None)
    rows = [{"date": _day(p.get("date")), "method": _filled(p.get("method")) or "-", "amount": _inr(p.get("amount")),
             "reference": _last4(p.get("reference")),
             "note": say(turn, _REFUNDED[p["status"]]) if p["status"] in _REFUNDED else None} for p in page]
    older = len(received) > offset + PAGE
    cut = not older and len(listed) >= _SERVICE_PAYMENTS
    return Found({"type": "payment_table", "row_count": len(rows), "title": say(turn, chat_texts.PAYMENT_HISTORY),
                  "columns": _columns(turn, date=chat_texts.DATE, method=chat_texts.METHOD, amount=chat_texts.AMOUNT,
                                      reference=chat_texts.PAYMENT_REFERENCE),
                  "payments": rows}, older, say(turn, chat_texts.ONLY_LATEST) if cut else "")


def _insurance(turn: Turn, patient_id: int, offset: int) -> Found:
    with db.transaction() as cur:
        visits = repo.insurance_at_booking(cur, patient_id, 3)
    policies = []
    for policy in _ledger().get_patient_insurance_and_claims(patient_id).get("policies") or []:
        status = (_filled(policy.get("status")) or "").upper()
        known = {"ACTIVE": chat_texts.IS_ACTIVE, "EXPIRED": chat_texts.IS_EXPIRED}.get(status)
        policies.append({"provider": _filled(policy.get("provider")) or "-", "policy_no": _last4(policy.get("policy_number")),
                         "status": status, "status_label": say(turn, known) if known else status.capitalize() or "-"})
    if not policies and not visits:
        return Found(None)
    return Found({
        "type": "insurance_status", "row_count": len(policies) + len(visits),
        "title": say(turn, chat_texts.INSURANCE_STATUS),
        "columns": _columns(turn, provider=chat_texts.PROVIDER, policy_no=chat_texts.POLICY_NO, status=chat_texts.STATUS),
        "policies": policies, "visits_title": say(turn, chat_texts.VISIT_INSURANCE),
        "visits": [{"date": v["date"].isoformat() if isinstance(v["date"], date) else None,
                    "status_label": say(turn, chat_booking.INSURANCE[v["insurance_status"]])} for v in visits]})


class Section(NamedTuple):
    title: str
    nothing: str
    read: Callable[[Turn, int, int], Found]


SECTIONS = {
    BILLS: Section(chat_texts.MY_BILLS, chat_texts.NO_BILLS, _bills),
    BALANCE: Section(chat_texts.OUTSTANDING, chat_texts.NOTHING_DUE, _balance),
    PAYMENTS: Section(chat_texts.PAYMENT_HISTORY, chat_texts.NO_PAYMENTS, _payments),
    INSURANCE: Section(chat_texts.INSURANCE_STATUS, chat_texts.NO_INSURANCE, _insurance),
}


# ─── Answers ─────────────────────────────────────────────────────────────────

def counter(turn: Turn) -> str:
    """Instead of any way to pay."""
    return join(say(turn, chat_texts.PAY), chat_appointments.front_desk(turn))


def _title(turn: Turn, section: str) -> str:
    return (say(turn, SECTIONS[section].title) if section in SECTIONS
            else chat_booking.menu_chips(turn, "btn_cat_billing")[0]["title"])


def _chip(turn: Turn, section: str, patient_id: Optional[int]) -> Row:
    return {"id": f"bl_{section}_{patient_id}" if patient_id else f"bl_{section}", "title": _title(turn, section)}


def pay(turn: Turn) -> Answer:
    known = _known_patient(turn)
    return Answer(counter(turn), INTENT, [_chip(turn, BALANCE, known), _chip(turn, MENU, known),
                                          *chat_booking.menu_chips(turn, "btn_main_menu")], reset=True)


def _menu(turn: Turn, patient_id: Optional[int]) -> Answer:
    title = _title(turn, MENU)
    if patient_id:
        title = f"{title}: {_patient(turn, patient_id)['name']}"
    return Answer(join(title, say(turn, chat_texts.ASK_BILLING)), INTENT,
                  [*(_chip(turn, s, patient_id) for s in SECTIONS), *chat_booking.menu_chips(turn, "btn_main_menu")],
                  reset=True)


def _answer(turn: Turn, section: str, patient: Row, found: Found, offset: int = 0) -> Answer:
    patient_id = patient["id"]
    text = join(f"{_title(turn, section)}: {patient['name']}",
                "" if found.card else say(turn, SECTIONS[section].nothing), found.note)
    chips = [_chip(turn, MENU, patient_id)]
    if found.older:
        chips.insert(0, {"id": f"bl_{section}_{patient_id}_{offset + PAGE}", "title": say(turn, chat_texts.SHOW_OLDER)})
    if chat_appointments.several(turn):
        chips.append({"id": f"bl_whom_{section}", "title": say(turn, chat_texts.OTHER_PATIENT)})
    return Answer(text, INTENT, [*chips, *chat_booking.menu_chips(turn, "btn_main_menu")],
                  cards=[{**found.card, "patient_name": patient["name"]}] if found.card else [], reset=True)


def _show(turn: Turn, section: str, patient_id: int, offset: int = 0) -> Answer:
    """Access is checked here, whoever was named or tapped."""
    patient = _patient(turn, patient_id)
    _remember(turn, "shown", {"patient_id": patient_id})
    if section == MENU:
        return _menu(turn, patient_id)
    return _answer(turn, section, patient, SECTIONS[section].read(turn, patient_id, offset), offset)


# ─── For whom ────────────────────────────────────────────────────────────────

def _patient(turn: Turn, patient_id: int) -> Row:
    account = patient_scope.assert_patient_access(turn.phone, patient_id)
    return next(p for p in account.summaries() if p["id"] == patient_id)


def _remember(turn: Turn, step: str, data: Row) -> None:
    """Not while something is being booked or changed: there is one flow per conversation, and that one must go on."""
    flow = chat_flow.load(turn)
    running = (flow and flow.flow in (chat_booking.FLOW, chat_appointments.FLOW)
               and flow.step not in (chat_booking.DONE, chat_appointments.DONE))
    if not running or flow.data.get("mode") == chat_appointments.VIEW:
        chat_flow.save(turn, FLOW, step, data)


def _known_patient(turn: Turn) -> Optional[int]:
    """Who this is about without asking: chosen a moment ago, chosen in the app, or the only one."""
    flow = chat_flow.load(turn)
    if flow and flow.flow == FLOW and flow.data.get("patient_id"):
        return flow.data["patient_id"]
    people = chat_booking.account(turn)
    is_self = any(p["is_self"] for p in people if p["id"] == turn.patient["id"])
    return None if is_self and len(people) > 1 else turn.patient["id"]


def _ask_patient(turn: Turn, section: str, note: str = "") -> Answer:
    _remember(turn, "patient", {"section": section})
    chips = [{"id": f"bl_for_{section}_{p['id']}", "title": chat_booking.patient_label(turn, p)}
             for p in chat_booking.account(turn)]
    return Answer(join(note, say(turn, chat_texts.FOR_WHOM)), INTENT, chips, reset=True)


def show(turn: Turn, section: str, text: str = "") -> Answer:
    """For the family member in the text, else for the known patient. Never guesses between two."""
    named = chat_appointments.named_patients(turn, text)
    if named is not None and len(named) != 1:
        return _ask_patient(turn, section, "" if named else say(turn, chat_texts.UNKNOWN_FAMILY))
    patient_id = named[0]["id"] if named else _known_patient(turn)
    if patient_id:
        return _show(turn, section, patient_id)
    return _menu(turn, None) if section == MENU else _ask_patient(turn, section)


# ─── One bill ────────────────────────────────────────────────────────────────

_BILL_NUMBER = re.compile(r"\b(?:INV|MER-BIL|BILL?|CHG)-[\w-]*\d[\w-]*", re.I)
_BILL_ID = re.compile(r"\bbill\s*(?:(?:id|no\b\.?|number)\s*[:#-]?|#)\s*([\w-]*\d[\w-]*)", re.I)


def without_bill_numbers(text: str) -> str:
    """A bill number can contain a booking number, which is checked in another way."""
    return _BILL_ID.sub(" ", _BILL_NUMBER.sub(" ", text))


def _one_bill(turn: Turn, number: str) -> Answer:
    """Only looks at the bills of this account, so somebody else's bill is as unknown as one that does not exist."""
    wanted = number.upper()
    for patient in patient_scope.load_account_patients(turn.phone).summaries():
        for record in _records(patient["id"]):
            if wanted in (str(record.get("bill_number") or "").upper(), str(record.get("bill_id") or "")):
                _remember(turn, "shown", {"patient_id": patient["id"]})
                note = counter(turn) if _due(record) else ""
                return _answer(turn, BILLS, patient, Found(_bill_table(turn, [record]), note=note))
    raise MobileError(404, NOT_FOUND, "Bill not found")


# ─── Messages and quick replies ──────────────────────────────────────────────

# The first one that fits.
_WORDS = tuple((section, re.compile(words, re.I)) for section, words in (
    (BALANCE, r"\b(outstanding|unpaid|dues|my balance|balance due|due amount|amount due|pending (amount|bills?|payments?))\b"
              r"|\b(how much|what)\b.*\b(owe|to pay|i pay)\b(?!\s+for)"),
    (PAYMENTS, r"\bpayments?\s+(history|made|records?|details)\b|\b(previous|past|last|my|show)\s+payments?\b"
               r"|\b(transactions?|receipts?)\b|\bi\s+(have\s+)?paid\b"),
    (INSURANCE, r"\binsur\w*|\b(tpa|mediclaim)\b"),
    (_PAY, r"\b(pay|paying)\b|\bpayment\s+(link|methods?|options?|online)\b|\bonline\s+payment\b|\bmake\s+(a\s+)?payment\b"),
    (BILLS, r"\b(bills?|invoices?)\b"),
    (MENU, r"\b(billing|payments?)\b"),
))
# In Indian scripts and Urdu: the word or, where endings follow, its start (chat_routing.has_word).
_OTHER_SCRIPTS = (
    (BALANCE, "நிலுவை, பாக்கி, बकाया, బకాయి, കുടിശ്ശിക, ಬಾಕಿ, بقایا"),
    (INSURANCE, "காப்பீ, बीमा, इंश्योरेंस, బీమా, ఇన్సూరెన్స్, ഇൻഷുറൻസ്, ವಿಮೆ, ಇನ್ಶೂರೆನ್ಸ್, انشورنس, بیمہ"),
    (_PAY, "செலுத்த, भुगतान, చెల్లించ, പണമടയ്ക്ക, ಪಾವತಿಸ, ادائیگی"),
    (BILLS, "பில், ரசீது, बिल, బిల్, ബിൽ, ബില്ല, ಬಿಲ್, بل"),
)
# About something else, even when a bill or insurance is named. If the agent then answers with bills, `instead_of` helps.
_OTHER = re.compile(
    r"\b(appointments?|appts?|bookings?|book|cancel\w*|re-?schedul\w*|refunds?|staff|front desk|reception\w*|human"
    r"|call ?back|reports?|pre-?admission)\b|\bhow much\b.*\bpay for\b", re.I)
_ASKS = re.compile(r"\b(my|show|see|view|how much|what|pay|owe)\b|\?", re.I)

_BUTTONS = {"btn_cat_billing": MENU, "btn_billing": MENU, "btn_billing_inq": MENU, "btn_my_bill": BILLS,
            "btn_view_bill": BILLS, "btn_balance": BALANCE, "btn_payment_history": PAYMENTS, "btn_insurance": INSURANCE}


def _is_for_the_booking(turn: Turn, text: str) -> bool:
    """The answer to a question of the booking that is under way, such as "no insurance"."""
    flow = chat_flow.load(turn)
    if not flow or flow.flow != chat_booking.FLOW:
        return False
    return ((flow.step in ("reason", "reason_text") and not _ASKS.search(text))
            or (flow.step == "insurance" and chat_booking.typed_insurance(turn, text) is not None)
            or (flow.step == "confirm" and bool(re.search(r"\b(change|edit)\b", text, re.I))))


def _section(turn: Turn, text: str) -> Optional[str]:
    for section in SECTIONS:
        if text.strip().casefold() == _title(turn, section).casefold():
            return section
    if chat_help.is_title(turn, text, ("btn_cat_billing",)):
        return MENU
    if _OTHER.search(text):
        return None
    return (next((s for s, words in _WORDS if words.search(text)), None)
            or next((s for s, words in _OTHER_SCRIPTS
                     if any(chat_routing.has_word(text, w) for w in words.split(", "))), None))


def _tapped(turn: Turn, button: str) -> Tuple[str, Answer]:
    """A quick reply of this module: (its title, the answer)."""
    sections = "|".join((MENU, *SECTIONS))
    asked = re.fullmatch(rf"bl_whom_({sections})", button)
    if asked:
        return say(turn, chat_texts.OTHER_PATIENT), _ask_patient(turn, asked.group(1))
    chosen = re.fullmatch(rf"bl_for_({sections})_(\d{{1,9}})", button)
    if chosen:
        patient = _patient(turn, int(chosen.group(2)))
        return chat_booking.patient_label(turn, patient), _show(turn, chosen.group(1), patient["id"])
    match = re.fullmatch(rf"bl_({sections})(?:_(\d{{1,9}})(?:_(\d{{1,4}}))?)?", button)
    if not match:
        return TAPPED, Answer(say(turn, chat_texts.CARD_OUTDATED), INTENT, [_chip(turn, MENU, None)], reset=True)
    section, patient_id, offset = match.groups()
    if not patient_id:
        return _title(turn, section), show(turn, section)
    title = say(turn, chat_texts.SHOW_OLDER) if offset else _title(turn, section)
    return title, _show(turn, section, int(patient_id), int(offset or 0))


def message(turn: Turn, button: Optional[str], text: str) -> Optional[Tuple[str, Answer]]:
    """(what the patient chose or wrote, the answer), or None when it is about something else."""
    if button:
        if button.startswith("bl_"):
            return _tapped(turn, button)
        section = _BUTTONS.get(button.lower())
        return (text, show(turn, section)) if section else None

    number = _BILL_NUMBER.search(text) or _BILL_ID.search(text)
    if number:
        return text, _one_bill(turn, number.group(number.lastindex or 0))
    section = _section(turn, text)
    if section:
        if _is_for_the_booking(turn, text):
            return None
        return text, pay(turn) if section == _PAY else show(turn, section, text)
    flow = chat_flow.load(turn)
    if flow and flow.flow == FLOW and flow.step == "patient" and len(text.split()) <= 4:
        meant = chat_booking.meant_patients(turn, text)
        if len(meant) == 1:
            return text, _show(turn, flow.data["section"], meant[0]["id"])
    return None


# ─── What the agent answers ──────────────────────────────────────────────────

_POLICIES = "Linked Policies:"  # the agent's answer about insurance has the whole policy numbers
_AT_THE_DESK = re.compile(r"^.*\bpay\b[^.\n]*\bat\b[^.\n]*\b(desk|counter)\b.*$", re.I | re.M)


def instead_of(turn: Turn, intent: str, reply: str, question: str) -> Optional[Answer]:
    """The cards, when the agent answers with bills or insurance itself."""
    if _POLICIES in reply:
        return show(turn, INSURANCE, question)
    return show(turn, MENU, question) if intent == INTENT else None


def with_counter(turn: Turn, reply: str) -> str:
    """The agent's "Pay at Hospital Desk" and the like as our own text."""
    return _AT_THE_DESK.sub(lambda _: counter(turn), reply)
