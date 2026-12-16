"""Health records, discharge summaries and X-rays inside the chat.

Only what the hospital has released is shown: verified lab results, approved discharge summaries, and on
an X-ray only the finding a radiologist has confirmed, never that of the AI models. The texts that are saved
in the chat history name the section, the content is only on the cards.

Nothing is stored in the conversation's flow, so a booking that is under way is not disturbed.
"""
import re
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from mobile_api.services import chat_booking, chat_files, chat_routing, chat_texts, db, patient_scope, repo
from mobile_api.services.chat_booking import join, say
from mobile_api.services.chat_flow import Answer, Turn

INTENT = "HEALTH_RECORDS"
MAX_ITEMS = 10
MAX_FILES = 5
MENU = "menu"

Patient = Dict[str, Any]
Card = Dict[str, Any]


class Found(NamedTuple):
    cards: List[Card]
    more: bool = False  # there are older ones
    note: str = ""


def _iso(day: Any) -> Optional[str]:
    return day.isoformat()[:10] if day else None


def _rows(read: Callable, patient_id: int, limit: int) -> Tuple[List[Dict[str, Any]], bool]:
    with db.transaction() as cur:
        rows = read(cur, patient_id, limit + 1)
    return rows[:limit], len(rows) > limit


def _summary(turn: Turn, section: str, items: List[Dict[str, Any]], note: str = "") -> List[Card]:
    if not items:
        return []
    return [{"type": "record_summary", "section": section, "title": say(turn, SECTIONS[section].title),
             "items": items, "note": say(turn, note) if note else None}]


def _comma(*parts: Any) -> Optional[str]:
    return ", ".join(str(p).strip() for p in parts if p and str(p).strip()) or None


# ─── Sections ────────────────────────────────────────────────────────────────

def _lab(turn: Turn, patient_id: int) -> Found:
    rows, more = _rows(repo.records_lab, patient_id, MAX_ITEMS)
    items = []
    for r in rows:
        name, parameter = r["test_name"], r["test_parameter"]
        value = " ".join(p for p in (r["result_value"], r["unit"]) if p)
        if r["reference_range"]:
            value += f" ({say(turn, chat_texts.REFERENCE, name=r['reference_range'])})"
        items.append({"label": name if not parameter or parameter == name else _comma(name, parameter),
                      "value": value, "date": _iso(r["result_date"])})
    return Found(_summary(turn, "lab", items, chat_texts.LAB_NOTE), more)


def _prescriptions(turn: Turn, patient_id: int) -> Found:
    rows, more = _rows(repo.records_prescriptions, patient_id, MAX_ITEMS)
    items = [{"label": r["medication"], "value": _comma(r["dosage"], r["frequency"], r["duration"], r["instructions"]),
              "date": _iso(r["prescription_date"])} for r in rows]
    return Found(_summary(turn, "rx", items, chat_texts.RX_NOTE), more)


def _diagnoses(turn: Turn, patient_id: int) -> Found:
    rows, more = _rows(repo.records_diagnoses, patient_id, MAX_ITEMS)
    items = [{"label": r["diagnosis_name"], "date": _iso(r["diagnosis_date"])} for r in rows]
    return Found(_summary(turn, "dx", items), more)


def _stays(turn: Turn, patient_id: int) -> Found:
    rows, more = _rows(repo.records_admissions, patient_id, MAX_ITEMS)
    items = [{"label": r["reason_for_admission"] or r["admission_number"] or "-", "date": _iso(r["admission_date"]),
              "value": say(turn, chat_texts.DISCHARGED_ON, name=f"{r['discharge_date']:%d-%m-%Y}")
              if r["discharge_date"] else None} for r in rows]
    return Found(_summary(turn, "stay", items), more)


def _discharge_summaries(turn: Turn, patient_id: int) -> Found:
    rows, more = _rows(repo.records_discharge_summaries, patient_id, MAX_FILES)
    with db.transaction() as cur:
        waiting = repo.records_discharge_waiting(cur, patient_id)
    cards = [chat_files.card(turn.phone, patient_id, "discharge", r["summary_id"], _iso(r["discharge_date"]))
             for r in rows]
    return Found(cards, more, say(turn, chat_texts.DISCHARGE_WAITING) if waiting else "")


def _xrays(turn: Turn, patient_id: int) -> Found:
    rows, more = _rows(repo.records_xrays, patient_id, MAX_FILES)
    cards, without_image = [], []
    for r in rows:
        confirmed = (r["review_status"] or "").strip().lower() == "confirmed"
        note = (r["radiologist_finding"] if confirmed else say(turn, chat_texts.XRAY_NOT_CONFIRMED)) or None
        if r["has_image"]:
            cards.append({**chat_files.card(turn.phone, patient_id, "xray", r["scan_id"], _iso(r["scan_date"])),
                          "note": note})
        else:
            without_image.append({"label": f"{r['scan_type'] or 'X-Ray'} ({say(turn, chat_texts.NO_IMAGE)})",
                                  "value": note, "date": _iso(r["scan_date"])})
    return Found(cards + _summary(turn, "xray", without_image), more)


class Section(NamedTuple):
    title: str
    read: Callable[[Turn, int], Found]


SECTIONS = {
    "lab": Section(chat_texts.LAB, _lab),
    "rx": Section(chat_texts.PRESCRIPTIONS, _prescriptions),
    "dx": Section(chat_texts.DIAGNOSES, _diagnoses),
    "stay": Section(chat_texts.STAYS, _stays),
    "ds": Section(chat_texts.DISCHARGE, _discharge_summaries),
    "xray": Section(chat_texts.XRAYS, _xrays),
}


# ─── Answers ─────────────────────────────────────────────────────────────────

def _chip(turn: Turn, section: str, patient_id: int) -> Dict[str, str]:
    title = chat_texts.RECORDS if section == MENU else SECTIONS[section].title
    return {"id": f"rec_{section}_{patient_id}", "title": say(turn, title)}


def _show(turn: Turn, section: str, patient_id: int) -> Answer:
    """Access is checked here, whoever was named or tapped."""
    patient_scope.assert_patient_access(turn.phone, patient_id)
    name = next(p["name"] for p in _account(turn) if p["id"] == patient_id)
    if section == MENU:
        return Answer(say(turn, chat_texts.WHICH_RECORDS, name=name), INTENT,
                      [_chip(turn, s, patient_id) for s in SECTIONS], reset=True)
    found = SECTIONS[section].read(turn, patient_id)
    text = f"{say(turn, SECTIONS[section].title)}: {name}"
    if not found.cards:
        text = join(text, say(turn, chat_texts.NOTHING_ON_FILE))
    elif found.more:
        text = join(text, say(turn, chat_texts.ONLY_LATEST))
    return Answer(join(text, found.note), INTENT,
                  [_chip(turn, MENU, patient_id), *chat_booking.menu_chips(turn, "btn_main_menu")],
                  cards=found.cards, reset=True)


def _account(turn: Turn) -> List[Patient]:
    return patient_scope.load_account_patients(turn.phone).summaries()


def _for_named(turn: Turn, section: str, text: str) -> Answer:
    """For the family member in the text, else for the patient of this chat. Never guesses between two."""
    people, relations = _account(turn), chat_booking.family_mention(text)
    if relations is not None:
        meant = [p for p in people if not p["is_self"] and (not relations or p["relationship"] in relations)]
    else:
        words = set(re.findall(r"\w{3,}", text.lower()))
        meant = [p for p in people if p["name"].lower().split()[0] in words]
        if not meant or re.search(r"\b(dr|doctor)\b", text, re.I):
            return _show(turn, section, turn.patient["id"])
    if len(meant) == 1:
        return _show(turn, section, meant[0]["id"])
    chips = [{"id": f"rec_{section}_{p['id']}", "title": p["name"]} for p in meant or people]
    return Answer(say(turn, chat_texts.WHOSE_RECORDS if meant else chat_texts.UNKNOWN_FAMILY), INTENT, chips, reset=True)


# ─── Messages and quick replies ──────────────────────────────────────────────

# The first one that fits. The words in Indian scripts are the start of the word, because endings follow.
_WORDS = (
    ("xray", r"\bx[\s-]?rays?\b|\b(radiology|scans?)\b|எக்ஸ்|ஸ்கேன்|एक्स[\s-]?रे|स्कैन|ఎక్స్|స్కాన్|എക്സ്|സ്കാൻ|ಎಕ್ಸ್|ಸ್ಕ್ಯಾನ್|ایکس\s?رے|اسکین"),
    ("ds", r"\bdischarge\b|டிஸ்சார்ஜ்|डिस्चार्ज|డిశ్చార్జ్|ഡിസ്ചാർജ്|ಡಿಸ್ಚಾರ್ಜ್|ڈسچارج"),
    ("lab", r"\blabs?\b|\b(blood|urine|test)\s+(tests?|reports?|results?)\b|ஆய்வக|இரத்தப் பரிசோதனை|लैब|जांच रिपोर्ट|ల్యాబ్|ലാബ്|ಲ್ಯಾಬ್|لیب"),
    ("rx", r"\b(prescriptions?|medicines?|medications?)\b|மருந்து|दवा|మందు|മരുന്ന്|ಔಷಧ|دوا"),
    ("dx", r"\bdiagnos[ie]s\b"),
    ("stay", r"\b(admissions?|hospital stays?)\b"),
    (MENU, r"\b(records?|reports?)\b|அறிக்கை|மருத்துவப் பதிவு|रिपोर्ट|रिकॉर्ड|రిపోర్ట్|రికార్డ్|റിപ്പോർട്ട്|റെക്കോർഡ്|ವರದಿ|ದಾಖಲೆ|رپورٹ|ریکارڈ"),
)
_WORDS = tuple((section, re.compile(words, re.I)) for section, words in _WORDS)

_ASKS = re.compile(
    r"\b(my|our|his|her|show|view|see|send|download|open|get|give|find)\b|'s\b"
    r"|என்|எனது|காட்டு|பார்க்க|मेरी|मेरे|मेरा|दिखा|देख|నా |చూపించ|എന്റെ|കാണ|ನನ್ನ|ತೋರಿಸ|میری|میرے|میرا|دکھا", re.I)
# Questions about something else than the patient's own records.
_OTHER = re.compile(
    r"\b(costs?|price|how|fees?|charges?|timings?|hours|when|where|prepare|preparation|fasting|book|appointment|need|"
    r"should|can i|why|which|what|means?|explain|side effects?|bills?|payments?|insurance|doctor|department|status|"
    r"wrong|gives|gave me|causes|missed|forgot|allerg\w*|order|buy|refill|pre-?admission)\b", re.I)

_BUTTONS = {"btn_my_reports": MENU, "btn_clinical_records": MENU, "btn_cat_lab_reports": "lab", "btn_cat_xrays": "xray",
            "btn_cat_discharge": "ds"}
# The agent's buttons for one record.
_ONE = re.compile(r"btn_(send_xray_image|view_rad_report|xray|send_discharge_pdf|discharge|report)_\d+", re.I)


def _one(button: str) -> Optional[str]:
    match = _ONE.fullmatch(button)
    if not match:
        return None
    kind = match.group(1).lower()
    return "ds" if "discharge" in kind else "lab" if kind == "report" else "xray"


def offers_records(button_ids: List[str]) -> Optional[str]:
    """The section of the records that the agent lists."""
    return next((s for s in map(_one, button_ids) if s), None)


def show(turn: Turn, section: str, text: str) -> Answer:
    return _for_named(turn, section, text)


def message(turn: Turn, button: Optional[str], text: str) -> Optional[Tuple[str, Answer]]:
    """(what the patient chose or wrote, the answer), or None when it is about something else."""
    if button:
        own = re.fullmatch(r"rec_([a-z]+)_(\d{1,9})", button)
        if own and (own.group(1) == MENU or own.group(1) in SECTIONS):
            section, patient_id = own.group(1), int(own.group(2))
            return _chip(turn, section, patient_id)["title"], _show(turn, section, patient_id)
        section = _BUTTONS.get(button.lower()) or _one(button)
        return (text, _show(turn, section, turn.patient["id"])) if section else None

    section = next((s for s, words in _WORDS if words.search(text)), None)
    if not section or _OTHER.search(text) or chat_routing.is_complaint(text):
        return None
    # A few words are enough ("lab report"), but in a booking they can be the reason for the visit.
    short = len(text.split()) <= 3 or chat_booking.family_mention(text) is not None
    if not _ASKS.search(text) and (not short or chat_booking.is_active(turn)):
        return None
    return text, _for_named(turn, section, text)
