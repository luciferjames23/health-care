"""
registration_flow_service.py
============================
New-patient registration through a WhatsApp Flow (native form).

Sending:   send_registration_flow()  — one-time flow_token, patient's language, pre-fill.
Receiving: process_registration_flow_reply() — token check, server-side validation with
           the existing validators, then the EXISTING chat-registration completion
           (agent_service.handle_registration_confirmation): same duplicate check, same
           patient creation / ID generation, same success message and main menu.

Configuration (backend/.env):
    REGISTRATION_MODE=flow|chat            default flow; chat = conversational registration
    WHATSAPP_FLOW_ID_REGISTRATION_<CODE>   per language: EN TA HI TE ML KN UR
    WHATSAPP_FLOW_MODE=draft|published     default published
    WHATSAPP_FLOW_TOKEN_TTL_MINUTES        default 1440 (24 h)
Flows are created/published with whatsapp_flows/manage_flows.py.

Personal data (name, DOB, phone, email) is never logged.
"""

import datetime
import json
import os
import re
import secrets
import threading
import unicodedata
from typing import Any, Callable, Dict, List, Optional, Tuple

import db_config
from utils.phone_utils import normalize_phone, parse_and_normalize_phone
from whatsapp_flows.registration_flow import GENDER_IDS, LANGUAGE_CODES, SCREEN_ID

FLOW_NAME = "registration"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_NAME_ALLOWED_PUNCT = set(" .'-")
_table_ready = False
_table_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def _language(lang: Optional[str]) -> str:
    lang = str(lang or "ENGLISH").upper()
    return lang if lang in LANGUAGE_CODES else "ENGLISH"


def registration_mode() -> str:
    return os.getenv("REGISTRATION_MODE", "flow").strip().lower()


def get_registration_flow_id(language: str) -> Optional[str]:
    code = LANGUAGE_CODES[_language(language)]
    return os.getenv(f"WHATSAPP_FLOW_ID_REGISTRATION_{code}", "").strip() or None


def is_flow_registration_enabled(language: str) -> bool:
    """True when REGISTRATION_MODE=flow and a Flow exists for the patient's language."""
    return registration_mode() == "flow" and get_registration_flow_id(language) is not None


def flow_available(conversation_code: Optional[str], language: str) -> bool:
    """
    Whether this conversation can register through the WhatsApp form right now.
    Logs an actionable ERROR when flow mode is on but the language has no Flow id.
    """
    if registration_mode() != "flow":
        return False
    if not str(conversation_code or "").startswith("WA_"):
        return False  # web chat and other channels cannot render WhatsApp Flows
    lang = _language(language)
    if get_registration_flow_id(lang) is None:
        code = LANGUAGE_CODES[lang]
        print(f"[REG_FLOW][ERROR] REGISTRATION_MODE=flow but WHATSAPP_FLOW_ID_REGISTRATION_{code} is not set "
              f"(language {lang}). Run `python whatsapp_flows/manage_flows.py deploy`, add the printed id to "
              f"backend/.env and restart the backend. Using chat registration until then.")
        return False
    return True


def log_chat_fallback(reason: str, language: str, conversation_code: Optional[str] = None) -> None:
    print(f"[REG_FLOW][WARNING] Falling back to chat registration: reason={reason} "
          f"language={_language(language)} conversation={conversation_code}")


def fallback_to_chat_registration(session_id: str, language: str, reason: str) -> Dict[str, Any]:
    """Starts the conversational registration (visible WARNING) and returns its reply."""
    import agent.agent_service as agent_service
    import agent.state_manager as state_manager
    log_chat_fallback(reason, language, session_id)
    state = state_manager.get_conversation_state(session_id)
    return agent_service.start_new_patient_registration(session_id, state, _language(language), offer_form=False)


def _flow_mode() -> str:
    return "draft" if os.getenv("WHATSAPP_FLOW_MODE", "published").strip().lower() == "draft" else "published"


def _token_ttl_minutes() -> int:
    try:
        minutes = int(os.getenv("WHATSAPP_FLOW_TOKEN_TTL_MINUTES", "1440"))
    except ValueError:
        minutes = 1440
    return max(5, minutes)


# ---------------------------------------------------------------------------
# Tokens (whatsapp_flow_tokens, migration 049)
# ---------------------------------------------------------------------------
def ensure_flow_tokens_table() -> None:
    """Creates the token table on first use (same SQL as migration 049)."""
    global _table_ready
    if _table_ready:
        return
    with _table_lock:
        if _table_ready:
            return
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "migrations", "049_create_whatsapp_flow_tokens.sql")
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            with open(path, encoding="utf-8") as f:
                cur.execute(f.read())
            conn.commit()
            _table_ready = True
        finally:
            cur.close()
            conn.close()


def create_flow_token(whatsapp_number: str, conversation_code: str, language: str) -> str:
    ensure_flow_tokens_table()
    token = f"reg_{secrets.token_urlsafe(24)}"
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            INSERT INTO whatsapp_flow_tokens (flow_token, flow_name, whatsapp_number, conversation_code, language, expires_at)
            VALUES (%s, %s, %s, %s, %s, LOCALTIMESTAMP + make_interval(mins => %s));
        """, (token, FLOW_NAME, normalize_phone(whatsapp_number), conversation_code, _language(language),
              _token_ttl_minutes()))
        conn.commit()
        return token
    finally:
        cur.close()
        conn.close()


def get_flow_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    ensure_flow_tokens_table()
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT flow_token, whatsapp_number, conversation_code, language, status, expires_at,
                   (expires_at <= LOCALTIMESTAMP) AS is_expired
            FROM whatsapp_flow_tokens WHERE flow_token = %s AND flow_name = %s;
        """, (token, FLOW_NAME))
        row = cur.fetchone()
        if not row:
            return None
        return {"flow_token": row[0], "whatsapp_number": row[1], "conversation_code": row[2],
                "language": row[3], "status": row[4], "expires_at": row[5], "is_expired": bool(row[6])}
    finally:
        cur.close()
        conn.close()


def classify_token(token_row: Optional[Dict[str, Any]], sender: str) -> str:
    """OK | ALREADY_SUBMITTED | EXPIRED | INVALID for a submitted form's token (expiry uses the DB clock)."""
    if not token_row or token_row.get("whatsapp_number") != normalize_phone(sender):
        return "INVALID"
    if token_row.get("status") == "CONSUMED":
        return "ALREADY_SUBMITTED"
    if token_row.get("status") != "PENDING" or token_row.get("is_expired"):
        return "EXPIRED"
    return "OK"


def _transition_token(token: str, new_status: str, wamid: Optional[str] = None) -> bool:
    """Atomic PENDING -> new_status. False if another request already moved it."""
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            UPDATE whatsapp_flow_tokens
            SET status = %s, consumed_wamid = %s, consumed_at = CURRENT_TIMESTAMP
            WHERE flow_token = %s AND status = 'PENDING' AND expires_at > LOCALTIMESTAMP
            RETURNING flow_token;
        """, (new_status, wamid, token))
        moved = cur.fetchone() is not None
        conn.commit()
        return moved
    finally:
        cur.close()
        conn.close()


def consume_flow_token(token: str, wamid: Optional[str]) -> bool:
    return _transition_token(token, "CONSUMED", wamid)


def reject_flow_token(token: str, wamid: Optional[str]) -> bool:
    return _transition_token(token, "REJECTED", wamid)


def _set_token_status(token: str, status: str, patient_id: Optional[int] = None) -> None:
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("UPDATE whatsapp_flow_tokens SET status = %s, patient_id = COALESCE(%s, patient_id) WHERE flow_token = %s;",
                    (status, patient_id, token))
        conn.commit()
    finally:
        cur.close()
        conn.close()


# ---------------------------------------------------------------------------
# Parsing & validation
# ---------------------------------------------------------------------------
def parse_flow_reply(interactive: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extracts the submitted form dict from an interactive nfm_reply message."""
    if not isinstance(interactive, dict) or interactive.get("type") != "nfm_reply":
        return None
    nfm = interactive.get("nfm_reply") or {}
    raw = nfm.get("response_json")
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _clean_name(raw: Any) -> Optional[str]:
    import agent.language_service as language_service
    name = language_service.sanitize_patient_name(raw if isinstance(raw, str) else None)
    if not name:
        return None
    name = re.sub(r"\s+", " ", name).strip()
    if not (2 <= len(name) <= 80):
        return None
    letters = 0
    for ch in name:
        cat = unicodedata.category(ch)
        if cat.startswith("L"):
            letters += 1
        elif cat.startswith("M") or ch in _NAME_ALLOWED_PUNCT:
            continue
        else:
            return None  # digits, symbols, emoji
    return name if letters >= 2 else None


def _date_text(raw: Any) -> str:
    """DatePicker returns 'YYYY-MM-DD'; older clients send epoch milliseconds."""
    text = str(raw or "").strip()
    if text.isdigit() and len(text) >= 10:
        ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
        return datetime.datetime.fromtimestamp(int(text) / 1000, tz=ist).strftime("%Y-%m-%d")
    return text


def validate_registration_submission(form: Dict[str, Any], sender_number: str) -> Tuple[Dict[str, Any], List[str]]:
    """
    Server-side validation (the form's own checks are never trusted).
    Returns (clean_fields, error_message_keys). clean_fields fit state["registration_fields"].
    """
    import agent.date_normalizer as date_normalizer

    errors: List[str] = []
    clean: Dict[str, Any] = {}

    name = _clean_name(form.get("full_name"))
    if name:
        parts = name.split(maxsplit=1)
        clean["first_name"], clean["last_name"] = parts[0], (parts[1] if len(parts) > 1 else "")
        clean["full_name"] = name
    else:
        errors.append("REG_FLOW_ERR_NAME")

    ok, dob, reason = date_normalizer.validate_dob(_date_text(form.get("date_of_birth")), allow_ambiguous=False)
    if ok:
        clean["date_of_birth"] = dob
    else:
        errors.append("REG_FLOW_ERR_DOB_FUTURE" if reason and "future" in reason.lower() else "REG_FLOW_ERR_DOB_INVALID")

    gender = str(form.get("gender") or "").strip().capitalize()
    if gender in GENDER_IDS:
        clean["gender"] = gender
    else:
        errors.append("REG_FLOW_ERR_GENDER")

    canonical, _, valid = parse_and_normalize_phone(str(form.get("phone") or "").strip() or sender_number)
    if valid and canonical:
        clean["phone"] = canonical
    else:
        errors.append("REG_FLOW_ERR_PHONE")

    email = str(form.get("email") or "").strip()
    if email:
        if len(email) <= 254 and _EMAIL_RE.match(email):
            clean["email"] = email.lower()
        else:
            errors.append("REG_FLOW_ERR_EMAIL")
    else:
        clean["email"] = None

    if form.get("consent") not in (True, "true", "True", 1, "1"):
        errors.append("REG_FLOW_ERR_CONSENT")

    return clean, errors


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------
def send_registration_flow(to_number: str, conversation_code: str, language: str,
                           body_key: str = "REG_FLOW_BODY", body_kwargs: Optional[dict] = None,
                           prefill: Optional[dict] = None, body_prefix: Optional[str] = None) -> Dict[str, Any]:
    """
    Sends the registration form in the patient's language with a fresh one-time token.
    Returns {"success": False, "reason": ...} when the form cannot be sent, so the caller
    falls back to chat registration.
    """
    import agent.date_normalizer as date_normalizer
    import agent.language_service as language_service
    import voice.whatsapp_client as whatsapp_client

    lang = _language(language)
    flow_id = get_registration_flow_id(lang)
    if registration_mode() != "flow" or not flow_id:
        return {"success": False, "reason": "FLOW_DISABLED"}

    try:
        token = create_flow_token(to_number, conversation_code, lang)
    except Exception as exc:
        print(f"[REG_FLOW] token creation failed: {exc}")
        return {"success": False, "reason": "TOKEN_ERROR"}

    prefill = prefill or {}
    canonical_wa, _, wa_valid = parse_and_normalize_phone(to_number)
    data = {
        "full_name": prefill.get("full_name") or "",
        "phone": prefill.get("phone") or (canonical_wa if wa_valid else ""),
        "email": prefill.get("email") or "",
        "max_date": date_normalizer.get_current_kolkata_date().strftime("%Y-%m-%d"),
    }
    body = language_service.translate_response(body_key, lang, **(body_kwargs or {}))
    if body_prefix:
        body = f"{body_prefix}\n\n{body}"
    cta = language_service.translate_response("REG_FLOW_CTA", lang)
    res = whatsapp_client.send_flow_message(to_number, body, flow_id, token, cta, SCREEN_ID, data=data, mode=_flow_mode())
    if not res.get("success"):
        _set_token_status(token, "FAILED")
        print(f"[REG_FLOW] send failed lang={lang} error={res.get('error')}")
        return {"success": False, "reason": "SEND_ERROR", "error": res.get("error")}
    print(f"[REG_FLOW] form sent lang={lang} token={token[:10]}... mode={_flow_mode()}")
    return {"success": True, "message_id": res.get("message_id"), "flow_token": token}


# ---------------------------------------------------------------------------
# Receiving
# ---------------------------------------------------------------------------
def process_registration_flow_reply(session_id: str, from_number: str, msg_id: str, form: Dict[str, Any],
                                    send_agent_response: Callable[[str, dict], Any]) -> Dict[str, Any]:
    """
    Handles a submitted registration form. send_agent_response(sender, agent_res) delivers
    the registration result (same message/buttons as chat registration).
    """
    import agent.agent_service as agent_service
    import agent.language_service as language_service
    import agent.state_manager as state_manager
    import voice.whatsapp_client as whatsapp_client

    token = (form or {}).get("flow_token")
    token_row = get_flow_token(token)
    state = state_manager.get_conversation_state(session_id)
    lang = _language((token_row or {}).get("language") or state.get("language"))
    status = classify_token(token_row, from_number)
    print(f"[REG_FLOW] reply wamid={msg_id} token={str(token)[:10]}... status={status}")

    if status == "ALREADY_SUBMITTED":
        whatsapp_client.send_text_message(from_number, language_service.translate_response("REG_FLOW_ALREADY_SUBMITTED", lang))
        return {"status": "already_submitted"}
    if status in ("EXPIRED", "INVALID"):
        sent = send_registration_flow(from_number, session_id, lang, body_key="REG_FLOW_EXPIRED")
        if not sent.get("success"):
            send_agent_response(from_number, fallback_to_chat_registration(session_id, lang, f"form resend failed: {sent.get('reason')}"))
        return {"status": status.lower()}

    clean, errors = validate_registration_submission(form, from_number)
    if errors:
        if not reject_flow_token(token, msg_id):
            whatsapp_client.send_text_message(from_number, language_service.translate_response("REG_FLOW_ALREADY_SUBMITTED", lang))
            return {"status": "already_submitted"}
        error_lines = "\n".join(language_service.translate_response(k, lang) for k in errors)
        prefill = {"full_name": clean.get("full_name") or str(form.get("full_name") or "")[:80],
                   "phone": clean.get("phone") or "", "email": str(form.get("email") or "")[:254]}
        print(f"[REG_FLOW] validation failed wamid={msg_id} errors={errors}")
        sent = send_registration_flow(from_number, session_id, lang, body_key="REG_FLOW_INVALID",
                                      body_kwargs={"errors": error_lines}, prefill=prefill)
        if not sent.get("success"):
            send_agent_response(from_number, fallback_to_chat_registration(session_id, lang, f"form resend failed: {sent.get('reason')}"))
        return {"status": "invalid", "errors": errors}

    if not consume_flow_token(token, msg_id):
        whatsapp_client.send_text_message(from_number, language_service.translate_response("REG_FLOW_ALREADY_SUBMITTED", lang))
        return {"status": "already_submitted"}

    agent_service.log_message_to_db(
        conversation_code=session_id, sender_type="PATIENT", message_text="[Registration form submitted]",
        language=lang, intent="PATIENT_REGISTRATION",
        metadata={"whatsapp_message_id": msg_id, "message_type": "FLOW"}, message_type="TEXT",
    )

    # Fill the same registration draft the chat flow builds, then run the existing completion.
    state["registration_fields"] = {
        "first_name": clean["first_name"], "last_name": clean["last_name"],
        "date_of_birth": clean["date_of_birth"], "gender": clean["gender"],
        "phone": clean["phone"], "email": clean["email"],
    }
    state["registration_name"] = clean["full_name"]
    state["registration_dob"] = clean["date_of_birth"]
    state["registration_gender"] = clean["gender"]
    state["language"] = lang
    # A submitted form always registers the person entered in it (e.g. a family member on a
    # registered number); the existing duplicate check links it if that person already exists.
    state["registration_completed"] = False
    state["patient_id"] = None
    state["selected_patient_id"] = None
    state.setdefault("entities", {})["patient_id"] = None
    state["registration_form_offered"] = False
    agent_res = agent_service.handle_registration_confirmation(session_id, state, lang)
    _set_token_status(token, "CONSUMED", state.get("patient_id"))
    send_agent_response(from_number, agent_res)
    print(f"[REG_FLOW] registration completed wamid={msg_id} patient_id={state.get('patient_id')}")
    return {"status": "registered", "patient_id": state.get("patient_id")}
