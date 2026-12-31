import sys
import os
import datetime
import random
import re
from typing import Optional, Dict, Any, List

# Add backend directory to sys.path
backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if backend_dir not in sys.path:
    sys.path.append(backend_dir)

import db_config
import agent.intent_detector as intent_detector
import agent.entity_extractor as entity_extractor
import agent.state_manager as state_manager
import agent.language_service as language_service
import agent.safety_service as safety_service
import agent.tool_registry as tool_registry
import knowledge.knowledge_service as knowledge_service
import agent.llm_service as llm_service
import agent.date_normalizer as date_normalizer
import agent.intent_router as intent_router
import agent.llm_intent_router as llm_intent_router
import agent.patient_identification_service as patient_id_service
import agent.response_validator as response_validator
import agent.grounding_validator as grounding_validator
import agent.conversation_stages as conversation_stages
import agent.reason_for_visit as reason_for_visit
import services.appointment_payments as appointment_payments
import services.payment_gateway_service as payment_gateway_service
import services.registration_flow_service as registration_flow_service
import agent.feedback_agent as feedback_agent
from utils.phone_utils import get_phone_query_condition, get_phone_query_params, normalize_phone, extract_whatsapp_number, to_canonical_e164, parse_and_normalize_phone
import utils.cache_service as cache_service
import services.patient_service as patient_service
import services.patient_360_service as patient_360_service


def format_time_12h(time_str: str) -> str:
    """Converts '09:00' to '09:00 AM' and '14:30' to '02:30 PM'."""
    try:
        if not time_str:
            return ""
        if "AM" in time_str.upper() or "PM" in time_str.upper():
            return time_str
        parts = time_str.split(":")
        hh = int(parts[0])
        mm = parts[1]
        period = "AM" if hh < 12 else "PM"
        display_h = hh if hh <= 12 else hh - 12
        if display_h == 0:
            display_h = 12
        return f"{display_h:02d}:{mm} {period}"
    except Exception:
        return str(time_str)

def format_safe_dob(pat_dob_raw) -> str:
    """Formats a DOB string safely. Returns 'Not provided' if raw value is not a valid date."""
    if not pat_dob_raw or str(pat_dob_raw).strip() in ["-", "None", "null", "Not provided"]:
        return "Not provided"
    try:
        is_v, norm_d, _ = date_normalizer.validate_dob(str(pat_dob_raw).strip(), allow_ambiguous=True)
        if is_v and norm_d:
            d_obj = datetime.datetime.strptime(norm_d, "%Y-%m-%d").date()
            return d_obj.strftime("%d-%b-%Y")
    except Exception:
        pass
    return "Not provided"

def format_safe_gender(gender_raw) -> str:
    """Formats gender safely. Returns '-' if missing or invalid."""
    if not gender_raw or str(gender_raw).strip() in ["-", "None", "null"]:
        return "-"
    g = str(gender_raw).strip().capitalize()
    if g in ["Male", "Female", "Other"]:
        return g
    return "-"

def format_patient_full_name(first_name: str = None, last_name: str = None, full_name: str = None) -> str:
    """Formats patient name safely. Prevents rendering 'None', 'null', 'undefined', 'N/A', or '.'."""
    invalid_terms = {"none", "null", "undefined", "n/a", "none none", ".", ""}
    
    if full_name and isinstance(full_name, str) and full_name.strip():
        parts = [p.strip() for p in full_name.strip().split() if p.strip().lower() not in invalid_terms]
        if parts:
            return " ".join(parts)
            
    parts = []
    if first_name and isinstance(first_name, str) and first_name.strip() and first_name.strip().lower() not in invalid_terms:
        parts.append(first_name.strip())
    if last_name and isinstance(last_name, str) and last_name.strip() and last_name.strip().lower() not in invalid_terms:
        parts.append(last_name.strip())
        
    return " ".join(parts) if parts else "Patient"


def get_specialist_titles(d_name: str) -> tuple:
    mapping = {
        "Dermatology": ("Dermatologist", "Dermatologists"),
        "General Medicine": ("General Medicine Doctor", "General Medicine Doctors"),
        "Cardiology": ("Cardiologist", "Cardiologists"),
        "Pediatrics": ("Pediatrician", "Pediatricians"),
        "Orthopedics": ("Orthopedist", "Orthopedists"),
        "ENT": ("ENT Specialist", "ENT Specialists"),
        "Gynecology": ("Gynecologist", "Gynecologists"),
        "Neurology": ("Neurologist", "Neurologists")
    }
    return mapping.get(d_name, (f"{d_name} Specialist" if d_name else "Specialist", f"{d_name} Specialists" if d_name else "Specialists"))

def sync_selected_doctor_state(state: dict, doctor_id: int):
    """
    Ensures selected_doctor_id, selected_doctor_name, selected_department_id, and
    selected_department_name are synchronized with DB ground truth in conversation state.
    """
    if not doctor_id:
        return
    try:
        doc_info = resolve_doctor_details(int(doctor_id))
        if doc_info and doc_info.get("name"):
            state["selected_doctor_id"] = int(doctor_id)
            state["selected_doctor_name"] = doc_info["name"]
            dept_id = doc_info.get("department_id")
            if dept_id:
                state["selected_department_id"] = dept_id
                state.setdefault("entities", {})["department_id"] = dept_id
            state["selected_department_name"] = doc_info.get("department")
            state.setdefault("entities", {})["doctor_id"] = int(doctor_id)
    except Exception as e:
        print(f"[SYNC_DOCTOR_STATE_ERR] Failed to sync doctor state for id={doctor_id}: {e}")

def restore_selected_doctor_state(state: dict):
    """
    Restores doctor_id and department_id into state["entities"] if selected_doctor_id exists.
    Clears stale doctor/department state when starting a fresh booking reason query.
    """
    if state.get("conversation_state") in ["BOOKING_REASON_REQUIRED", "AWAITING_SYMPTOM"]:
        state["selected_doctor_id"] = None
        state["selected_doctor_name"] = None
        state["selected_department_id"] = None
        state["selected_department_name"] = None
        if "entities" in state:
            state["entities"]["doctor_id"] = None
            state["entities"]["department_id"] = None
        return

    sel_doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
    if sel_doc_id:
        sync_selected_doctor_state(state, sel_doc_id)

def validate_and_enforce_selected_doctor(conversation_code: str, state: dict, response_payload: dict) -> dict:
    """
    Stale context / mismatch protection guard:
    Ensures that if selected_doctor_id is active in state, response_payload does NOT reference
    a different doctor (context leakage). If a mismatch is detected, rebuilds the response
    specifically for the active selected doctor.
    """
    if not isinstance(response_payload, dict) or not response_payload.get("response"):
        return response_payload

    sel_doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
    if not sel_doc_id:
        return response_payload

    try:
        doc_info = resolve_doctor_details(int(sel_doc_id))
        if not doc_info or not doc_info.get("name"):
            return response_payload
            
        resp_text = response_payload.get("response", "")
        
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        other_docs = []
        try:
            cur.execute("SELECT display_name FROM doctors WHERE id != %s AND status = 'ACTIVE';", (int(sel_doc_id),))
            other_docs = [r[0] for r in cur.fetchall()]
        finally:
            cur.close()
            conn.close()

        mismatch = False
        for other_name in other_docs:
            if other_name in resp_text and doc_info["name"] not in resp_text:
                mismatch = True
                print(f"[CONTEXT_GUARD_ALERT] Intercepted doctor mismatch! Response mentioned '{other_name}' instead of selected doctor '{doc_info['name']}'. Rebuilding response for selected doctor!")
                break

        if mismatch:
            current_lang = state.get("language", "ENGLISH")
            intent = state.get("intent", "DOCTOR_AVAILABILITY")
            appt_date = state.get("entities", {}).get("appointment_date")
            if appt_date:
                res_slots = tool_registry.tool_get_available_slots(conversation_code, int(sel_doc_id), appt_date)
                slots_list = res_slots.get("slots", []) if res_slots.get("success") else []
                if slots_list:
                    return build_verified_slot_selection_response(conversation_code, state, int(sel_doc_id), doc_info, appt_date, slots_list, current_lang=current_lang, intent=intent)
                else:
                    return build_verified_date_selection_response(conversation_code, state, int(sel_doc_id), doc_info, failed_date=appt_date, current_lang=current_lang, intent=intent)
            else:
                return build_verified_date_selection_response(conversation_code, state, int(sel_doc_id), doc_info, current_lang=current_lang, intent=intent)
    except Exception as e:
        print(f"[VALIDATE_DOCTOR_ERR] Error in validate_and_enforce_selected_doctor: {e}")

    return response_payload


def get_verified_doctor_available_dates(conversation_code: str, doctor_id: int, start_offset: int = 0, max_days: int = 21, limit: int = 4) -> list:
    """
    Queries actual availability for a doctor over future dates.
    Returns ONLY dates that have at least 1 real available slot in DB.
    Each item: {"date": "YYYY-MM-DD", "title": "Fri, Sep 11", "slots": [...], "count": int}
    """
    import datetime
    try:
        import pytz
        ist = pytz.timezone("Asia/Kolkata")
    except ImportError:
        from zoneinfo import ZoneInfo
        ist = ZoneInfo("Asia/Kolkata")
    today = datetime.datetime.now(ist).date()
    valid_dates = []
    
    for offset in range(start_offset, max_days + 1):
        d_obj = today + datetime.timedelta(days=offset)
        d_str = d_obj.strftime("%Y-%m-%d")
        res = tool_registry.tool_get_available_slots(conversation_code, doctor_id, d_str)
        slots = res.get("slots", []) if res.get("success") else []
        if slots:
            valid_dates.append({
                "date": d_str,
                "title": d_obj.strftime("%a, %b %d"),
                "slots": slots,
                "count": len(slots)
            })
            if len(valid_dates) >= limit:
                break
    return valid_dates


def build_verified_slot_selection_response(conversation_code: str, state: dict, doc_id: int, doc_info: dict, target_date: str, slots_list: list, details_header: str = "", current_lang: str = "ENGLISH", intent: str = "BOOK_APPOINTMENT") -> dict:
    """
    Renders slot selection response for a validated target_date with non-empty slots_list.
    Presents an interactive time slot list so the patient explicitly selects their preferred time.
    """
    state["entities"]["appointment_date"] = target_date
    state["entities"]["appointment_time"] = None
    state["conversation_state"] = "TIME_SELECTION"
    state["confirmation_pending"] = False

    formatted_date_str = target_date
    if target_date:
        try:
            dt = datetime.datetime.strptime(target_date, "%Y-%m-%d")
            formatted_date_str = dt.strftime("%A, %B %d").replace(" 0", " ")
        except Exception:
            formatted_date_str = target_date

    doc_name = doc_info.get("name", "Doctor")
    dept_name = doc_info.get("department", "Cardiology")

    header_title = "📅 *Available time slots*"
    choose_prompt = "Please select an available time slot below:"
    list_title = "Choose a time ▼"

    lang = (current_lang or "ENGLISH").upper()
    if lang == "TAMIL":
        header_title = "📅 *கிடைக்கும் நேரங்கள்*"
        choose_prompt = "கீழே உள்ள நேரத்தில் ஒன்றை தேர்வு செய்யவும்:"
        list_title = "நேரத்தை தேர்வு செய்க ▼"
    elif lang == "HINDI":
        header_title = "📅 *उपलब्ध समय स्लॉट*"
        choose_prompt = "कृपया नीचे दिए गए समय में से चुनें:"
        list_title = "समय चुनें ▼"
    elif lang == "TELUGU":
        header_title = "📅 *అందుబాటులో ఉన్న సమయాలు*"
        choose_prompt = "దయచేసి క్రింది సమయాన్ని ఎంచుకోండి:"
        list_title = "సమయాన్ని ఎంచుకోండి ▼"
    elif lang == "MALAYALAM":
        header_title = "📅 *ലഭ്യമായ സമയങ്ങൾ*"
        choose_prompt = "ദയവായി താഴെയുള്ള സമയം തിരഞ്ഞെടുക്കുക:"
        list_title = "സമയം തിരഞ്ഞെടുക്കുക ▼"
    elif lang == "KANNADA":
        header_title = "📅 *ಲಭ್ಯವಿರುವ ಸಮಯಗಳು*"
        choose_prompt = "ದಯವಿಟ್ಟು ಕೆಳಗಿನ ಸಮಯವನ್ನು ಆಯ್ಕೆಮಾಡಿ:"
        list_title = "ಸಮಯವನ್ನು ಆಯ್ಕೆಮಾಡಿ ▼"
    elif lang == "URDU":
        header_title = "📅 *دستیاب وقت*"
        choose_prompt = "براہ کرم نیچے دیے گئے وقت کا انتخاب کریں:"
        list_title = "وقت منتخب کریں ▼"

    header_prefix = f"{details_header}\n\n" if details_header else ""
    response_text = (
        f"{header_prefix}"
        f"{header_title}\n"
        f"*{doc_name}*\n"
        f"*{dept_name}*\n"
        f"*{formatted_date_str}*\n\n"
        f"{choose_prompt}"
    )
    slot_buttons = [{"id": f"btn_slot_{s}", "title": format_time_12h(s)} for s in slots_list]
    state["interactive_buttons"] = slot_buttons
    state["interactive_type"] = "list"
    state["list_button_title"] = list_title

    state_manager.save_conversation_state(conversation_code, state)
    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
    return {
        "response": response_text,
        "intent": intent,
        "language": current_lang,
        "interactive_buttons": slot_buttons,
        "interactive_type": "list",
        "list_button_title": list_title
    }


def build_verified_date_selection_response(conversation_code: str, state: dict, doc_id: int, doc_info: dict, failed_date: str = None, current_lang: str = "ENGLISH", intent: str = "BOOK_APPOINTMENT") -> dict:
    """
    Queries verified future dates for doc_id that have at least 1 available slot.
    Handles 0 dates, 1 date (auto-advances to slot selection), and >1 dates.
    """
    valid_dates = get_verified_doctor_available_dates(conversation_code, doc_id)

    details_header = language_service.format_doctor_profile_details(doc_info, current_lang)

    doc_name = doc_info.get("name", "Doctor")
    fail_prefix = f"Sorry, *{doc_name}* has no available slots on *{failed_date}*.\n\n" if failed_date else ""

    if not valid_dates:
        state["conversation_state"] = "DOCTOR_SELECTION_REQUIRED"
        state["entities"]["appointment_date"] = None
        state["entities"]["appointment_time"] = None
        resp = (
            f"{details_header}\n\n"
            f"{fail_prefix}"
            f"Sorry, *{doc_name}* has no available slots in the upcoming schedule.\n\n"
            f"📅 Please choose another doctor or contact our hospital desk for assistance."
        )
        buttons = []
        state["interactive_buttons"] = buttons
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, intent, state)
        return {"response": resp, "intent": intent, "language": current_lang, "interactive_buttons": buttons}

    if len(valid_dates) == 1:
        # Single available date -> Auto-advance directly!
        target_date = valid_dates[0]["date"]
        slots_list = valid_dates[0]["slots"]
        return build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, target_date, slots_list, details_header, current_lang, intent)

    # Multiple available dates -> Show verified date buttons with Choose Another Date
    state["conversation_state"] = "DATE_REQUIRED"
    state["entities"]["appointment_date"] = None
    state["entities"]["appointment_time"] = None
    date_buttons = [{"id": f"btn_date_{d['date']}", "title": d["title"][:24]} for d in valid_dates[:2]]
    date_buttons.append(language_service.get_translated_button("btn_date_custom", current_lang))

    lang_code = (current_lang or "ENGLISH").upper()
    if lang_code == "TAMIL":
        which_date = "எந்த தேதியில் அப்பாயிண்ட்மெண்ட் பதிவு செய்ய விரும்புகிறீர்கள்?"
        avail_hdr = f"📅 *{doc_name} மருத்துவரின் கிடைக்கும் தேதிகள்*:"
        slot_unit = "நேரங்கள் உள்ளன"
    elif lang_code == "HINDI":
        which_date = "आप किस तारीख को अपॉइंटमेंट बुक करना चाहते हैं?"
        avail_hdr = f"📅 *{doc_name} के लिए उपलब्ध तिथियां*:"
        slot_unit = "स्लॉट उपलब्ध"
    elif lang_code == "TELUGU":
        which_date = "మీరు ఏ తేదీన అపాయింట్‌మెంట్ బుక్ చేసుకోవాలనుకుంటున్నారు?"
        avail_hdr = f"📅 *{doc_name} అందుబాటులో ఉన్న తేదీలు*:"
        slot_unit = "స్లాట్‌లు అందుబాటులో ఉన్నాయి"
    elif lang_code == "MALAYALAM":
        which_date = "ഏത് തീയതിയിലാണ് അപ്പോയിന്റ്മെന്റ് വേണ്ടത്?"
        avail_hdr = f"📅 *{doc_name} ലഭ്യമായ തീയതികൾ*:"
        slot_unit = "ലഭ്യമായ സമയം"
    elif lang_code == "KANNADA":
        which_date = "ಯಾವ ದಿನಾಂಕದಂದು ಅಪಾಯಿಂಟ್‌ಮೆಂಟ್ ಕಾಯ್ದಿರಿಸಲು ಬಯಸುತ್ತೀರಿ?"
        avail_hdr = f"📅 *{doc_name} ರವರಿಗೆ ಲಭ್ಯವಿರುವ ದಿನಾಂಕಗಳು*:"
        slot_unit = "ಲಭ್ಯವಿರುವ ಸಮಯ"
    elif lang_code == "URDU":
        which_date = "آپ اپائنٹمنٹ کے لیے کون سی تاریخ پسند کریں گے؟"
        avail_hdr = f"📅 *{doc_name} کے لیے دستیاب تواریخ*:"
        slot_unit = "سلاٹس دستیاب"
    else:
        which_date = "Which date would you like to book your appointment?"
        avail_hdr = f"📅 *Available dates for {doc_name}*:"
        slot_unit = "slots available"

    date_list_text = "\n• ".join([f"*{d['title']}* ({d['count']} {slot_unit})" for d in valid_dates[:4]])
    resp = (
        f"{details_header}\n\n"
        f"{fail_prefix}"
        f"{which_date}\n\n"
        f"{avail_hdr}\n• {date_list_text}"
    )
    state["interactive_buttons"] = date_buttons
    state_manager.save_conversation_state(conversation_code, state)
    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, intent, state)
    return {"response": resp, "intent": intent, "language": current_lang, "interactive_buttons": date_buttons}

def resolve_or_create_child_patient(
    parent_patient_id: int,
    child_name: str,
    dob_str: str = None,
    gender: str = None,
    parent_phone: str = None,
    parent_whatsapp: str = None,
    email: str = None,
    relationship: str = "CHILD"
) -> int:
    """
    Creates or retrieves a separate patient record for a child/dependent,
    linking guardian_patient_id to parent_patient_id without overwriting parent data.
    """
    if not parent_patient_id or not child_name:
        return parent_patient_id

    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        parts = child_name.strip().split()
        first_name = parts[0].capitalize()
        last_name = " ".join(parts[1:]).capitalize() if len(parts) > 1 else "User"

        # Fetch parent details
        cur.execute("SELECT first_name, last_name, phone, whatsapp_number FROM patients WHERE id = %s;", (parent_patient_id,))
        p_row = cur.fetchone()
        if p_row:
            p_fn = (p_row[0] or "").strip().lower()
            p_ln = (p_row[1] or "").strip().lower()
            p_full = f"{p_fn} {p_ln}".strip()
            c_clean = child_name.strip().lower()
            if c_clean == p_full or c_clean == p_fn:
                return parent_patient_id
            parent_phone = parent_phone or p_row[2]
            parent_whatsapp = parent_whatsapp or p_row[3] or p_row[2]

        # 1. Search if child patient already exists under this guardian
        cur.execute("""
            SELECT id FROM patients
            WHERE guardian_patient_id = %s AND LOWER(first_name) = LOWER(%s) AND status = 'ACTIVE'
            LIMIT 1;
        """, (parent_patient_id, first_name))
        row = cur.fetchone()
        if row:
            if email:
                cur.execute("UPDATE patients SET email = %s WHERE id = %s;", (email, row[0]))
                conn.commit()
            return row[0]

        # 2. Generate unique canonical patient_code and ID
        child_id, patient_code = patient_service.get_next_canonical_patient_id(cur)

        # 3. Insert child patient record
        norm_dob = dob_str if (dob_str and len(dob_str) == 10 and "-" in dob_str) else "2015-01-01"
        rel_str = relationship.upper() if relationship else "CHILD"
        cur.execute("""
            INSERT INTO patients (
                id, patient_code, first_name, last_name, date_of_birth, gender,
                phone, whatsapp_number, email, guardian_patient_id, guardian_phone,
                relationship_to_contact, is_dependent, preferred_language, registration_date, status, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE, 'ENGLISH', CURRENT_DATE, 'ACTIVE', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            RETURNING id;
        """, (
            child_id, patient_code, first_name, last_name, norm_dob, gender or "Unknown",
            parent_phone, parent_whatsapp, email, parent_patient_id, parent_whatsapp,
            rel_str
        ))
        child_id = cur.fetchone()[0]
        conn.commit()
        cache_service.invalidate_cache("pat_phone_")
        print(f"[FAMILY_PATIENT] Created separate patient record ID {child_id} ({patient_code}) for dependent {first_name} {last_name} under guardian ID {parent_patient_id}")
        return child_id
    except Exception as e:
        conn.rollback()
        print(f"[ERROR] Failed to create child patient record: {e}")
        return parent_patient_id
    finally:
        cur.close()
        conn.close()


def format_doctor_working_schedule_response(doc_id: int) -> str:
    """
    Returns a human-friendly response showing the doctor's configured weekly working schedule
    from doctor_schedules. Used when user asks for availability without a specific date,
    or after a failed slot lookup on a particular date (so we don't repeat the failed date).
    """
    doc_info = resolve_doctor_details(doc_id)
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT day_of_week, start_time, end_time
            FROM doctor_schedules
            WHERE doctor_id = %s AND status = 'ACTIVE'
            ORDER BY
                CASE day_of_week
                    WHEN 'Monday'    THEN 1
                    WHEN 'Tuesday'   THEN 2
                    WHEN 'Wednesday' THEN 3
                    WHEN 'Thursday'  THEN 4
                    WHEN 'Friday'    THEN 5
                    WHEN 'Saturday'  THEN 6
                    WHEN 'Sunday'    THEN 7
                    ELSE 8
                END;
        """, (doc_id,))
        rows = cur.fetchall()
    finally:
        cur.close()
        conn.close()

    if not rows:
        return (
            f"*{doc_info['name']}* ({doc_info['department']}) does not have any scheduled working days "
            f"configured at this time. Please contact the hospital directly for availability.\n\n"
            f"📞 Helpline: +91 98765 43210"
        )

    # Build schedule lines
    schedule_lines = []
    for day, start, end in rows:
        start_fmt = format_time_12h(str(start)[:5]) if start else ""
        end_fmt   = format_time_12h(str(end)[:5])   if end   else ""
        if start_fmt and end_fmt:
            schedule_lines.append(f"• *{day.capitalize()}*: {start_fmt} – {end_fmt}")
        else:
            schedule_lines.append(f"• *{day.capitalize()}*")

    schedule_text = "\n".join(schedule_lines)
    working_day_names = [r[0].capitalize() for r in rows]
    days_summary = ", ".join(working_day_names)

    return (
        f"👨‍⚕️ *{doc_info['name']}* — {doc_info['department']}\n\n"
        f"📅 *Weekly Availability:*\n{schedule_text}\n\n"
        f"*{doc_info['name']}* is available on {days_summary}.\n\n"
        f"Which date would you like to check for available time slots? "
        f"You can say a day like *Monday*, *tomorrow*, or a specific date."
    )

def get_doctor_working_info_and_next_slots(doc_id: int, from_date_str: str) -> dict:
    """
    Returns doctor's working schedule details and the next available working date + slots.
    """
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        doc_info = resolve_doctor_details(doc_id)
        cur.execute("""
            SELECT DISTINCT day_of_week
            FROM doctor_schedules
            WHERE doctor_id = %s AND status = 'ACTIVE'
            ORDER BY day_of_week;
        """, (doc_id,))
        s_rows = cur.fetchall()
        working_days = [r[0].capitalize() for r in s_rows]
        working_days_str = ", ".join(working_days) if working_days else "Regular Working Days"
        
        try:
            from_date = datetime.datetime.strptime(from_date_str, "%Y-%m-%d").date()
        except Exception:
            from_date = datetime.date.today()
            
        day_name = from_date.strftime("%A")
        
        next_date = None
        next_slots = []
        for d_offset in range(1, 14):
            candidate_d = from_date + datetime.timedelta(days=d_offset)
            cand_str = candidate_d.strftime("%Y-%m-%d")
            res = tool_registry.tool_get_available_slots("SYSTEM", doc_id, cand_str)
            if res.get("success") and res.get("slots"):
                next_date = cand_str
                next_slots = res["slots"]
                break
                
        return {
            "doctor_name": doc_info["name"],
            "department_name": doc_info["department"],
            "day_name": day_name,
            "working_days_str": working_days_str,
            "next_date": next_date,
            "next_slots": next_slots
        }
    finally:
        cur.close()
        conn.close()

def log_message_to_db(conversation_code: str, sender_type: str, message_text: str, language: str, intent: str, metadata: dict = None, message_type: str = "TEXT"):
    """Inserts a conversation message into the messages table in a single query."""
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        valid_senders = ['PATIENT', 'AI_AGENT', 'SYSTEM', 'ADMIN', 'DOCTOR']
        db_sender = sender_type if sender_type in valid_senders else 'AI_AGENT'
        
        LANG_MAP = {
            'EN': 'ENGLISH', 'ENGLISH': 'ENGLISH',
            'TA': 'TAMIL', 'TAMIL': 'TAMIL',
            'HI': 'HINDI', 'HINDI': 'HINDI',
            'TE': 'TELUGU', 'TELUGU': 'TELUGU',
            'ML': 'MALAYALAM', 'MALAYALAM': 'MALAYALAM',
            'KN': 'KANNADA', 'KANNADA': 'KANNADA',
            'UR': 'URDU', 'URDU': 'URDU'
        }
        db_lang = LANG_MAP.get(str(language).upper(), 'ENGLISH') if language else 'ENGLISH'

        db_msg_type = (metadata or {}).get("message_type") or message_type or 'TEXT'
        if db_msg_type not in ['TEXT', 'VOICE', 'SYSTEM']:
            db_msg_type = 'TEXT'

        import json
        cur.execute("""
            INSERT INTO messages (conversation_id, sender_type, message_type, message_text, language, intent, metadata)
            SELECT id, %s, %s, %s, %s, %s, %s::jsonb
            FROM conversations
            WHERE conversation_code = %s;
            
            UPDATE conversations
            SET last_message_at = CURRENT_TIMESTAMP
            WHERE conversation_code = %s;
        """, (db_sender, db_msg_type, message_text, db_lang, intent, json.dumps(metadata, default=str) if metadata else None, conversation_code, conversation_code))
        conn.commit()
    except Exception as e:
        print("Failed to log message to DB:", str(e))
    finally:
        cur.close()
        conn.close()

def log_agent_action(conversation_code: str, action_type: str, details: dict = None):
    """Inserts an audit entry into agent_action_logs table in a single query."""
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        import json
        valid_actions = ('SEARCH_HOSPITAL_KNOWLEDGE', 'GET_DOCTOR_AVAILABILITY', 'GET_AVAILABLE_SLOTS', 'BOOK_APPOINTMENT', 'GET_APPOINTMENT_STATUS', 'CANCEL_APPOINTMENT', 'RESCHEDULE_APPOINTMENT', 'GET_PATIENT', 'GET_PRE_ADMISSION_STATUS', 'CREATE_ESCALATION')
        action_name = action_type if action_type in valid_actions else 'BOOK_APPOINTMENT'
        cur.execute("""
            INSERT INTO agent_action_logs (conversation_id, patient_id, action_name, intent, status, output_data)
            SELECT id, patient_id, %s, 'BOOK_APPOINTMENT', 'SUCCESS', %s
            FROM conversations
            WHERE conversation_code = %s;
        """, (action_name, json.dumps(details, default=str) if details else None, conversation_code))
        conn.commit()
    except Exception as e:
        pass
    finally:
        cur.close()
        conn.close()

def format_single_appointment_card(appt_data: dict) -> str:
    """Formats a rich WhatsApp card for an appointment."""
    b_id = appt_data.get("booking_id") or "N/A"
    p_name = appt_data.get("patient_name") or "Patient"
    doc_name = appt_data.get("doctor_name") or "Doctor"
    dept_name = appt_data.get("department_name") or appt_data.get("department") or "General"
    
    appt_date_raw = str(appt_data.get("appointment_date"))
    try:
        dt_obj = datetime.datetime.strptime(appt_date_raw, "%Y-%m-%d").date()
        formatted_date = dt_obj.strftime("%A, %d-%b-%Y")
    except Exception:
        formatted_date = appt_date_raw

    raw_time = str(appt_data.get("appointment_time") or "")
    formatted_time = format_time_12h(raw_time) if raw_time else "Scheduled"

    reason = appt_data.get("patient_reason") or appt_data.get("reason") or "General Consultation"
    status = str(appt_data.get("status") or "CONFIRMED").upper()
    status_icon = "✅" if status in ["CONFIRMED", "ACTIVE", "COMPLETED"] else ("❌" if status == "CANCELLED" else "🟡")

    fee_str = ""
    fee = appt_data.get("consultation_fee")
    if fee is not None:
        try:
            fee_float = float(fee)
            fee_str = f"\n💵 *Consultation Fee*: ₹{fee_float:.0f}" if fee_float.is_integer() else f"\n💵 *Consultation Fee*: ₹{fee_float:.2f}"
        except Exception:
            pass

    return (
        f"📋 *Appointment Details*\n\n"
        f"🆔 *Booking ID*: {b_id}\n"
        f"👤 *Patient Name*: {p_name}\n"
        f"👨‍⚕️ *Doctor*: {doc_name}\n"
        f"🏥 *Department*: {dept_name}\n"
        f"📅 *Date*: {formatted_date}\n"
        f"⏰ *Time*: {formatted_time}\n"
        f"📝 *Reason for Visit*: {reason}\n"
        f"📌 *Status*: {status_icon} {status}"
        f"{fee_str}"
    )


def fetch_appointment_details_by_booking_id(booking_id: str) -> dict:
    """Queries DB for appointment details by booking ID (case-insensitive)."""
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT 
                a.booking_id, a.appointment_date, a.appointment_time, a.status, a.patient_reason,
                p.first_name || ' ' || p.last_name AS patient_name,
                d.display_name AS doctor_name,
                dept.department_name,
                d.consultation_fee
            FROM appointments a
            JOIN patients p ON a.patient_id = p.id
            JOIN doctors d ON a.doctor_id = d.id
            JOIN departments dept ON a.department_id = dept.id
            WHERE LOWER(a.booking_id) = LOWER(%s);
        """, (booking_id.strip(),))
        row = cur.fetchone()
        if row:
            return {
                "booking_id": row[0],
                "appointment_date": row[1],
                "appointment_time": row[2],
                "status": row[3],
                "patient_reason": row[4],
                "patient_name": row[5].strip(),
                "doctor_name": row[6].replace("Dr. Dr.", "Dr.").strip(),
                "department_name": row[7],
                "consultation_fee": row[8]
            }
        return None
    finally:
        cur.close()
        conn.close()


def reject_unowned_booking(state: dict, booking_id: str, lang: str) -> str:
    """Reply for a booking that is unknown or someone else's (same text for both) and forget it."""
    state["entities"]["booking_id"] = None
    state["entities"]["reason"] = None
    for key in ("pending_stage", "previous_question", "booking_stage", "conversation_state"):
        state[key] = None
    state["intent"] = "GREETING"
    state["interactive_buttons"] = language_service.get_main_menu_buttons(lang)
    return f"Could not find an appointment with Booking ID *{booking_id}*. Please check the ID and try again."


def sender_owns_booking(conversation_code: str, state: dict, booking_ref) -> bool:
    """
    True only if this booking (booking ID or appointments.id) belongs to the person chatting:
    the patient's or guardian's phone is the conversation's WhatsApp number. Conversations without
    a real number (web chat) are matched on the patients already identified in the conversation.
    Unknown bookings and lookup errors count as "not owned", so callers answer "could not find".
    """
    ref = str(booking_ref or "").strip()
    if not ref:
        return False
    try:
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT whatsapp_number, patient_id, channel FROM conversations WHERE conversation_code = %s;", (conversation_code,))
            conv_phone, conv_patient_id, channel = cur.fetchone() or (None, None, None)
            cur.execute("""
                SELECT a.patient_id, p.phone, p.whatsapp_number, p.guardian_phone, g.phone, g.whatsapp_number
                FROM appointments a
                JOIN patients p ON a.patient_id = p.id
                LEFT JOIN patients g ON p.guardian_patient_id = g.id
                WHERE LOWER(a.booking_id) = LOWER(%s) OR a.id::text = %s;
            """, (ref, ref))
            rows = cur.fetchall()
        finally:
            cur.close()
            conn.close()
    except Exception as e:
        print(f"[BOOKING_OWNER_CHECK_ERR] {e}")
        return False

    placeholder = normalize_phone("919999999999")
    phone = normalize_phone(conv_phone) if conv_phone else ""
    if (not phone or phone == placeholder) and str(conversation_code).startswith("WA_"):
        phone = normalize_phone(extract_whatsapp_number(conversation_code))
    if phone and phone != placeholder:
        known_ids = {conv_patient_id} if channel == "MOBILE_APP" else set()  # the app sets its patient itself
    else:
        phone = ""
        known_ids = {state.get(k) for k in ("selected_patient_id", "patient_id", "primary_patient_id", "dependent_patient_id")}
    known_ids = {str(i) for i in known_ids if i}

    def owned(row):
        return str(row[0]) in known_ids or bool(phone and any(n and normalize_phone(n) == phone for n in row[1:]))

    return bool(rows) and all(owned(r) for r in rows)


def fetch_patient_appointments(patient_id: int = None, whatsapp_number: str = None, time_filter: str = "ALL") -> list:
    """Queries DB for appointments for a specific patient_id or whatsapp_number."""
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        base_query = """
            SELECT 
                a.booking_id, a.appointment_date, a.appointment_time, a.status, a.patient_reason,
                p.first_name || ' ' || p.last_name AS patient_name,
                d.display_name AS doctor_name,
                dept.department_name,
                d.consultation_fee,
                p.patient_code
            FROM appointments a
            JOIN patients p ON a.patient_id = p.id
            JOIN doctors d ON a.doctor_id = d.id
            JOIN departments dept ON a.department_id = dept.id
        """
        params = []
        if patient_id and int(patient_id) > 0:
            base_query += " WHERE a.patient_id = %s"
            params.append(patient_id)
        elif whatsapp_number:
            base_query += " WHERE (p.whatsapp_number = %s OR p.phone = %s OR p.guardian_phone = %s)"
            params.extend([whatsapp_number, whatsapp_number, whatsapp_number])
        else:
            return []

        tf_norm = (time_filter or "ALL").upper()
        if tf_norm == "UPCOMING":
            base_query += " AND a.appointment_date >= CURRENT_DATE ORDER BY a.appointment_date ASC, a.appointment_time ASC;"
        elif tf_norm == "PAST":
            base_query += " AND a.appointment_date < CURRENT_DATE ORDER BY a.appointment_date DESC, a.appointment_time DESC;"
        elif tf_norm == "NEXT":
            base_query += " AND a.appointment_date >= CURRENT_DATE ORDER BY a.appointment_date ASC, a.appointment_time ASC LIMIT 1;"
        else:
            base_query += " ORDER BY a.appointment_date DESC, a.appointment_time DESC;"

        cur.execute(base_query, tuple(params))
        rows = cur.fetchall()
        appts = []
        for r in rows:
            raw_time = r[2]
            formatted_time = raw_time.strftime("%H:%M") if hasattr(raw_time, "strftime") else str(raw_time)
            appts.append({
                "booking_id": r[0],
                "appointment_date": str(r[1]),
                "appointment_time": formatted_time,
                "status": r[3],
                "patient_reason": r[4] or "General Consultation",
                "patient_name": (r[5] or "").strip(),
                "doctor_name": (r[6] or "").replace("Dr. Dr.", "Dr.").strip(),
                "department_name": r[7],
                "consultation_fee": r[8],
                "patient_code": r[9]
            })
        return appts
    finally:
        cur.close()
        conn.close()


_DOCTOR_CACHE = {}

def resolve_doctor_details(doctor_id: int) -> dict:
    """
    Helper to query doctor name, department, and profile details from the database.
    The profile is cached in memory; the consultation fee is always read fresh because it
    drives payment amounts and reschedule refunds/balances.
    """
    if doctor_id in _DOCTOR_CACHE:
        cached = dict(_DOCTOR_CACHE[doctor_id])
        current_fee = appointment_payments.get_doctor_fee(doctor_id)
        if current_fee is not None:
            cached["consultation_fee"] = float(current_fee)
        return cached

    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT d.display_name, dept.department_name, d.specialization, d.qualification, d.experience_years, d.consultation_fee, d.department_id
            FROM doctors d
            JOIN departments dept ON d.department_id = dept.id
            WHERE d.id = %s;
        """, (doctor_id,))
        row = cur.fetchone()
        if row:
            doc_name = row[0].replace("Dr. Dr.", "Dr.").strip() if row[0] else "Doctor"
            res = {
                "name": doc_name,
                "department": row[1],
                "specialization": row[2] or row[1],
                "qualification": row[3] or "",
                "experience_years": row[4] if row[4] is not None else 0,
                "consultation_fee": float(row[5]) if row[5] is not None else 0.0,
                "department_id": row[6]
            }
            _DOCTOR_CACHE[doctor_id] = res
            return res
        res = {"name": "Doctor", "department": "General Medicine", "specialization": "General Medicine", "qualification": "", "experience_years": 0, "consultation_fee": 0.0, "department_id": None}
        return res
    finally:
        cur.close()
        conn.close()

def resolve_patient_info(patient_id=None, booking_id=None, state=None, conversation_code=None) -> dict:
    """
    Helper to query and resolve real patient name, patient_code / patient_id from the database.
    Checks booking_id, patient_id, state overrides, and conversation history.
    Returns: {"name": str, "patient_code": str, "patient_id": int/None}
    """
    p_name = ""
    p_code = ""
    resolved_pat_id = patient_id

    # 1. Try to resolve patient_id & patient_name & patient_code from booking_id via appointments + patients JOIN
    b_id = booking_id or (state and state.get("modifying_booking_id")) or (state and state.get("selected_booking_id"))
    if b_id:
        try:
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            cur.execute("""
                SELECT a.patient_id, p.first_name, p.last_name, p.patient_code
                FROM appointments a
                JOIN patients p ON a.patient_id = p.id
                WHERE a.booking_id = %s OR a.id::text = %s 
                LIMIT 1;
            """, (str(b_id), str(b_id)))
            row = cur.fetchone()
            if row:
                resolved_pat_id = row[0]
                full_name = f"{row[1]} {row[2] or ''}".strip()
                if full_name and full_name != "Patient":
                    p_name = full_name
                if row[3]:
                    p_code = row[3]
                elif resolved_pat_id:
                    p_code = f"PAT-{resolved_pat_id}"
            cur.close()
            conn.close()
        except Exception:
            pass

    # 2. Try to resolve patient_id from state (selected_patient_id takes highest priority)
    if not resolved_pat_id and state:
        resolved_pat_id = state.get("selected_patient_id") or state.get("dependent_patient_id") or state.get("booking_patient_id") or state.get("patient_id")

    # 3. Query patients table if patient_id is known
    if resolved_pat_id:
        try:
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            cur.execute("SELECT first_name, last_name, patient_code FROM patients WHERE id = %s;", (resolved_pat_id,))
            row = cur.fetchone()
            if row:
                full_name = f"{row[0]} {row[1] or ''}".strip()
                if full_name and full_name != "Patient":
                    p_name = full_name
                if row[2]:
                    p_code = row[2]
                else:
                    p_code = f"PAT-{resolved_pat_id}"
            cur.close()
            conn.close()
        except Exception:
            pass

    # 4. Check state overrides for patient name
    if (not p_name or p_name == "Patient") and state:
        state_name = state.get("entities", {}).get("patient_name_override") or state.get("dependent_name") or state.get("patient_name") or state.get("full_name") or state.get("actual_patient_name")
        if state_name and state_name.strip() and state_name.strip() != "Patient":
            p_name = state_name.strip()

    if not p_code and state:
        p_code = state.get("patient_code") or state.get("dependent_patient_code") or ""

    # 5. Query conversation table if conversation_code is present
    conv_code = conversation_code or (state and state.get("conversation_code"))
    if (not p_name or p_name == "Patient" or not p_code) and conv_code:
        try:
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            cur.execute("""
                SELECT p.first_name, p.last_name, p.patient_code, p.id
                FROM conversations c
                JOIN patients p ON c.patient_id = p.id
                WHERE c.conversation_code = %s;
            """, (str(conv_code),))
            row = cur.fetchone()
            if row:
                if not p_name or p_name == "Patient":
                    p_name = f"{row[0]} {row[1] or ''}".strip()
                if not p_code:
                    p_code = row[2] or f"PAT-{row[3]}"
                if not resolved_pat_id:
                    resolved_pat_id = row[3]
            cur.close()
            conn.close()
        except Exception:
            pass

    p_name = p_name.strip() if p_name and p_name.strip() else "Patient"

    return {
        "name": p_name,
        "patient_code": p_code,
        "patient_id": resolved_pat_id
    }

def get_doctors_by_department(department_id: int) -> list:
    """Returns list of active doctors in a department: [{id, name, department}]"""
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT d.id, d.display_name, dept.department_name
            FROM doctors d
            JOIN departments dept ON d.department_id = dept.id
            WHERE d.department_id = %s AND d.status = 'ACTIVE'
            ORDER BY d.display_name;
        """, (department_id,))
        rows = cur.fetchall()
        return [{"id": r[0], "name": r[1], "department": r[2]} for r in rows]
    finally:
        cur.close()
        conn.close()

def format_doctor_availability_response(department_id: int, date_str: str, conversation_code: str) -> str:
    """
    Fetches all doctors in the department and shows their available slots for
    the given date, excluding already-booked appointments.
    Returns a human-friendly multi-line response string.
    """
    try:
        import pytz
        ist = pytz.timezone('Asia/Kolkata')
    except ImportError:
        from zoneinfo import ZoneInfo
        ist = ZoneInfo('Asia/Kolkata')
    now_ist = datetime.datetime.now(ist)
    today_str = now_ist.strftime("%Y-%m-%d")
    curr_time_str = now_ist.strftime("%H:%M")

    dept_name = "Medical"
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT department_name FROM departments WHERE id = %s;", (department_id,))
        r = cur.fetchone()
        if r:
            dept_name = r[0]
    finally:
        cur.close()
        conn.close()

    doctors = get_doctors_by_department(department_id)
    dt_obj = datetime.datetime.strptime(date_str, "%Y-%m-%d")
    day_name = dt_obj.strftime("%A, %d %b %Y")

    lines = [f"🏥 *{dept_name} Department* — Doctor Availability"]
    lines.append(f"📅 *{day_name}*\n")

    any_available = False
    for doc in doctors:
        slots_res = tool_registry.tool_get_available_slots(conversation_code, doc["id"], date_str)
        slots = slots_res.get("slots", []) if slots_res.get("success") else []
        if date_str == today_str:
            slots = [s for s in slots if s > curr_time_str]

        lines.append(f"👨‍⚕️ *{doc['name']}*")
        if slots:
            any_available = True
            shown = slots[:8]
            slot_str = "  ·  ".join(shown)
            if len(slots) > 8:
                slot_str += f"  ·  (+{len(slots)-8} more)"
            lines.append(f"   ✅ Available: {slot_str}")
        else:
            lines.append("   ❌ No slots available this day")
        lines.append("")

    if not any_available:
        lines.append("_No available slots found for this department on the selected date._")

    lines.append("Would you like to *book an appointment* with any of these doctors?")
    return "\n".join(lines)


def extract_patient_id_from_text(text: str) -> Optional[str]:
    """Helper to extract a Patient ID like P1001, P9989, PAT1234, or numeric ID from text."""
    if not text:
        return None
    clean = text.strip()
    match = re.search(r"\b(P\d{3,6}|PAT\d{4,6}|\d{3,6})\b", clean, re.IGNORECASE)
    if match:
        val = match.group(1).upper()
        if val.isdigit():
            val = f"P{val}"
        return val
    return None


def render_registration_confirmation_card(conversation_code: str, state: dict, current_lang: str) -> dict:
    """Renders the draft registration confirmation card with [Confirm] and [Edit] buttons."""
    reg_fields = state.get("registration_fields") or {}
    fn = reg_fields.get("first_name") or ""
    ln = reg_fields.get("last_name") or ""
    full_name = f"{fn} {ln}".strip() or "Patient"

    dob = reg_fields.get("date_of_birth") or ""
    try:
        dob_obj = datetime.datetime.strptime(str(dob), "%Y-%m-%d").date()
        formatted_dob = dob_obj.strftime("%d-%b-%Y")
    except Exception:
        formatted_dob = dob or "Not provided"

    gen = reg_fields.get("gender") or "Not provided"
    ph = reg_fields.get("phone") or extract_whatsapp_number(conversation_code, state)
    bg = reg_fields.get("blood_group")
    email = reg_fields.get("email")

    bg_line = f"\n🩸 Blood Group: {bg}" if bg else ""
    email_line = f"\n📧 Email: {email}" if email else "\n📧 Email: Not provided"
    reason = reg_fields.get("reason_for_visit")
    reason_line = f"\n📝 Reason: {reason}" if reason else ""

    response_text = (
        f"Thank you! 😊\n\n"
        f"I understood your details as:\n\n"
        f"👤 Name: {full_name}\n"
        f"🎂 Date of Birth: {formatted_dob}\n"
        f"👨 Gender: {gen}\n"
        f"📱 Phone: {ph}"
        f"{bg_line}"
        f"{email_line}"
        f"{reason_line}\n\n"
        f"Please confirm your details."
    )

    buttons = [
        {"id": "btn_confirm_reg", "title": "Confirm"},
        {"id": "btn_edit_reg", "title": "Edit"}
    ]
    state["interactive_buttons"] = buttons
    state["reg_confirmation_pending"] = True
    state["patient_identification_stage"] = "REGISTRATION_CONFIRMATION"
    state["registration_stage"] = "REGISTRATION_CONFIRMATION"

    state_manager.save_conversation_state(conversation_code, state)
    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, "REGISTER_PATIENT", state)
    return {
        "success": True,
        "conversation_id": conversation_code,
        "language": current_lang,
        "intent": "REGISTER_PATIENT",
        "response": response_text,
        "interactive_buttons": buttons
    }


def handle_registration_confirmation(conversation_code: str, state: dict, current_lang: str) -> dict:
    """
    Executes registration confirmation:
    1. Validates required fields in registration draft
    2. Performs duplicate patient check by phone
    3. Persists patient to PostgreSQL DB inside a single atomic transaction
    4. Reloads patient from PostgreSQL DB
    5. Sets selected_patient_id and clears draft/workflow state
    6. Returns single success message with Main Menu buttons
    """
    main_menu_buttons = [
        language_service.get_translated_button("btn_cat_doctors", current_lang),
        language_service.get_translated_button("btn_cat_health", current_lang),
        language_service.get_translated_button("btn_book_appt", current_lang),
        language_service.get_translated_button("btn_doctor_avail", current_lang),
        language_service.get_translated_button("btn_my_appts", current_lang),
        language_service.get_translated_button("btn_hosp_info", current_lang),
        language_service.get_translated_button("btn_patient_help", current_lang),
        language_service.get_translated_button("btn_emergency", current_lang)
    ]

    existing_pid = state.get("selected_patient_id") or state.get("patient_id")
    if state.get("registration_completed") and existing_pid:
        conn_check = db_config.get_db_connection()
        cur_check = conn_check.cursor()
        try:
            cur_check.execute("SELECT id, patient_code, first_name, last_name FROM patients WHERE id = %s;", (existing_pid,))
            r_check = cur_check.fetchone()
            if r_check:
                p_id_ex, p_code_ex, fn_ex, ln_ex = r_check
                full_name_ex = format_patient_full_name(fn_ex, ln_ex)
                resp = language_service.get_patient_identification_prompt("REGISTRATION_SUCCESS_PROMPT", current_lang, name=full_name_ex, patient_code=p_code_ex)
                state["patient_identification_stage"] = "COMPLETED"
                state["registration_stage"] = "COMPLETED"
                state["conversation_state"] = "COMPLETED"
                state["registration_completed"] = True
                state["intent"] = "PATIENT_IDENTIFICATION"
                state["reg_confirmation_pending"] = False
                state["active_workflow"] = None
                state_manager.save_conversation_state(conversation_code, state)
                return {
                    "success": True,
                    "conversation_id": conversation_code,
                    "language": current_lang,
                    "intent": "PATIENT_IDENTIFICATION",
                    "response": resp,
                    "interactive_buttons": main_menu_buttons
                }
        finally:
            cur_check.close()
            conn_check.close()

    reg_fields = state.get("registration_fields") or {}
    whatsapp_val = extract_whatsapp_number(conversation_code, state)
    raw_phone = reg_fields.get("phone") or whatsapp_val
    reg_phone = to_canonical_e164(raw_phone) or raw_phone
    wa_phone = to_canonical_e164(whatsapp_val) or whatsapp_val

    if not reg_fields.get("first_name") or not reg_fields.get("date_of_birth") or not reg_fields.get("gender"):
        state["reg_confirmation_pending"] = False
        state["patient_identification_stage"] = "REGISTRATION"
        return handle_unknown_patient_identification_flow(conversation_code, state, "", current_lang)

    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        # Step 1: Duplicate check - only match if the EXACT same person (name, DOB, and phone) already exists.
        # A phone number match alone NEVER treats a new patient as an existing patient.
        # Different family members sharing the same phone number are registered as separate patients.
        raw_dob = reg_fields.get("date_of_birth") or "2000-01-01"
        norm_dob_tuple = date_normalizer.parse_and_normalize_date(str(raw_dob))
        norm_dob = norm_dob_tuple[0] if norm_dob_tuple and norm_dob_tuple[0] else "2000-01-01"

        identical_pat = patient_service.find_identical_registered_patient(
            cur, reg_fields.get("first_name"), reg_fields.get("last_name") or "", norm_dob, reg_phone
        )
        if identical_pat and not sender_owns_patient(cur, conversation_code, identical_pat[0]):
            identical_pat = None  # someone else's record: register separately, never link to it
        if identical_pat:
            pat_id, p_code = identical_pat
            cur.execute("SELECT first_name, last_name FROM patients WHERE id = %s;", (pat_id,))
            id_row = cur.fetchone()
            full_name = format_patient_full_name(id_row[0] if id_row else reg_fields.get("first_name"), id_row[1] if id_row else reg_fields.get("last_name"))

            cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (pat_id, conversation_code))
            if wa_phone and wa_phone not in ("919999999999", "+919999999999"):
                cur.execute("UPDATE patients SET whatsapp_number = %s WHERE id = %s;", (wa_phone, pat_id))
            conn.commit()

            state["patient_id"] = pat_id
            state["selected_patient_id"] = pat_id
            state.setdefault("entities", {})["patient_id"] = pat_id
            state["patient_identification_stage"] = "COMPLETED"
            state["registration_stage"] = "COMPLETED"
            state["conversation_state"] = "COMPLETED"
            state["registration_completed"] = True
            state["intent"] = "PATIENT_IDENTIFICATION"
            state["reg_confirmation_pending"] = False
            state["active_workflow"] = None
            state["registration_fields"] = { "first_name": None, "last_name": None, "date_of_birth": None, "gender": None, "phone": None }

            resp = language_service.get_patient_identification_prompt("REGISTRATION_SUCCESS_PROMPT", current_lang, name=full_name, patient_code=p_code)
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_IDENTIFICATION", state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": "PATIENT_IDENTIFICATION",
                "response": resp,
                "interactive_buttons": main_menu_buttons
            }
        else:
            # Step 2: Atomic insertion of new patient with canonical UHID (MER-PAT-...)
            new_pat_id, next_code = patient_service.get_next_canonical_patient_id(cur)

            cur.execute("""
                INSERT INTO patients (
                    id, patient_code, first_name, last_name, date_of_birth, gender,
                    phone, whatsapp_number, email, preferred_language, registration_date, status,
                    created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, CURRENT_DATE, 'ACTIVE',
                    CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                ) RETURNING id, patient_code;
            """, (
                new_pat_id,
                next_code,
                reg_fields["first_name"] or "Patient",
                reg_fields.get("last_name") or ".",
                norm_dob,
                reg_fields["gender"] or "Male",
                reg_phone,
                wa_phone,
                reg_fields.get("email"),
                current_lang or "ENGLISH"
            ))
            res_row = cur.fetchone()
            new_pat_id, next_code = res_row[0], res_row[1]
            cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (new_pat_id, conversation_code))
            conn.commit()

            cache_service.invalidate_cache("pat_phone_")
            norm_ph = normalize_phone(reg_phone)
            if norm_ph:
                cache_service.invalidate_cache(f"pat_phone_{norm_ph}")
            norm_wa = normalize_phone(whatsapp_val)
            if norm_wa:
                cache_service.invalidate_cache(f"pat_phone_{norm_wa}")

            # Step 3: Reload patient record from PostgreSQL DB
            cur.execute("SELECT id, patient_code, first_name, last_name FROM patients WHERE id = %s;", (new_pat_id,))
            reloaded = cur.fetchone()
            if reloaded:
                new_pat_id, next_code, db_fn, db_ln = reloaded

            state["patient_id"] = new_pat_id
            state["selected_patient_id"] = new_pat_id
            state.setdefault("entities", {})["patient_id"] = new_pat_id
            state["patient_identification_stage"] = "COMPLETED"
            state["registration_stage"] = "COMPLETED"
            state["conversation_state"] = "COMPLETED"
            state["registration_completed"] = True
            state["intent"] = "PATIENT_IDENTIFICATION"
            state["reg_confirmation_pending"] = False
            state["active_workflow"] = None
            state["registration_fields"] = { "first_name": None, "last_name": None, "date_of_birth": None, "gender": None, "phone": None }

            full_name = format_patient_full_name(reg_fields.get("first_name"), reg_fields.get("last_name"))
            resp = language_service.get_patient_identification_prompt("REGISTRATION_SUCCESS_PROMPT", current_lang, name=full_name, patient_code=next_code)
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_IDENTIFICATION", state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": "PATIENT_IDENTIFICATION",
                "response": resp,
                "interactive_buttons": main_menu_buttons
            }
    except Exception as e:
        conn.rollback()
        print(f"[PATIENT_REGISTRATION] Error persisting patient: {e}")
        resp = f"Registration failed: {str(e)}"
        return {"success": False, "conversation_id": conversation_code, "language": current_lang, "intent": "REGISTER_PATIENT", "response": resp, "interactive_buttons": []}
    finally:
        cur.close()
        conn.close()


def verified_sender_phone(cur, conversation_code: str) -> str:
    """
    Normalized phone the sender really controls, or "" if there is none (web chat).
    WhatsApp: the number in the session code, because flows can overwrite conversations.whatsapp_number
    with a typed phone. Mobile app: the signed-in number stored on the conversation.
    """
    if str(conversation_code).startswith("WA_"):
        raw = extract_whatsapp_number(conversation_code)
    else:
        cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s AND channel = 'MOBILE_APP';", (conversation_code,))
        raw = (cur.fetchone() or (None,))[0]
    phone = normalize_phone(raw)
    return "" if phone == normalize_phone("919999999999") else phone


def sender_owns_patient(cur, conversation_code: str, patient_id) -> bool:
    """True only if the sender's verified number is this active patient's phone, WhatsApp or guardian phone."""
    sender = verified_sender_phone(cur, conversation_code)
    if not sender or not str(patient_id or "").isdigit():
        return False
    cur.execute("SELECT phone, whatsapp_number, guardian_phone FROM patients WHERE id = %s AND status = 'ACTIVE';", (int(patient_id),))
    return any(n and normalize_phone(n) == sender for n in (cur.fetchone() or ()))


def selected_guardian_child(conversation_code: str, state: dict, listed_patients: list):
    """
    ID of the selected patient when it is missing from the sender's phone list but linked to them by
    guardian phone, else None. Without this, the next step would silently switch back to the guardian.
    """
    selected = state.get("selected_patient_id")
    if not selected or not listed_patients or any(p["id"] == selected for p in listed_patients):
        return None
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        return selected if sender_owns_patient(cur, conversation_code, selected) else None
    finally:
        cur.close()
        conn.close()


def find_senders_patient(conversation_code: str, message_text: str) -> Optional[tuple]:
    """
    (id, first_name, last_name) of the patient the sender means, or None. Only records whose phone,
    WhatsApp number or guardian phone is the sender's number are considered; a patient ID or phone
    number typed in the message narrows that list. The sender's own record comes before a child's.
    """
    text = (message_text or "").lower()
    typed_id = re.search(r"\b(mer-pat-\d+|pat-?\d+|p\d+)\b", text)
    typed_phone = re.search(r"\b(\d{10,12})\b", text)
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        sender = verified_sender_phone(cur, conversation_code)
        if not sender:
            return None
        last10 = "RIGHT(REGEXP_REPLACE(COALESCE({}, ''), '[^0-9]', '', 'g'), 10) = %s"
        cur.execute(f"""
            SELECT id, first_name, last_name, patient_code, phone, whatsapp_number, guardian_phone
            FROM patients
            WHERE ({last10.format('phone')} OR {last10.format('whatsapp_number')} OR {last10.format('guardian_phone')})
              AND status = 'ACTIVE'
            ORDER BY id ASC;
        """, (sender[-10:],) * 3)
        rows = cur.fetchall()
    finally:
        cur.close()
        conn.close()

    def has_phone(numbers, phone):
        return any(n and normalize_phone(n) == phone for n in numbers)

    rows = [r for r in rows if has_phone(r[4:7], sender)]
    if typed_id:
        code = typed_id.group(1).replace("-", "")  # PAT123456 is the same ID as PAT-123456
        rows = [r for r in rows if (r[3] or "").lower().replace("-", "") == code]
    elif typed_phone:
        rows = [r for r in rows if has_phone(r[4:7], normalize_phone(typed_phone.group(1)))]
    rows.sort(key=lambda r: not has_phone(r[4:6], sender))
    return rows[0][:3] if rows else None


def handle_unknown_patient_identification_flow(
    conversation_code: str,
    state: dict,
    message_text: str,
    current_lang: str,
    btn_id: Optional[str] = None
) -> dict:
    """
    Handles patient identification gate & registration flow for unknown/new WhatsApp numbers and registration workflows.
    Stages:
      - AWAITING_PATIENT_TYPE: Ask 'First-time Visitor' vs 'Existing Patient'
      - AWAITING_PATIENT_ID: Prompt for Patient ID, accept it only from a phone already on that record, show confirmation + Main Menu
      - REGISTRATION: Collect registration fields (name, dob, gender, phone, email, blood_group)
      - REGISTRATION_CONFIRMATION: Render draft confirmation card with [Confirm] and [Edit] buttons
      - REGISTRATION_EDIT: Render field selection buttons ([Name], [DOB], [Gender], [Phone], [Email], [Back])
    """
    whatsapp_val = extract_whatsapp_number(conversation_code, state)
    stage = state.get("patient_identification_stage") or state.get("registration_stage")
    msg_raw = (message_text or "").strip()
    msg_lower = msg_raw.lower()

    main_menu_buttons = [
        language_service.get_translated_button("btn_cat_doctors", current_lang),
        language_service.get_translated_button("btn_cat_health", current_lang),
        language_service.get_translated_button("btn_book_appt", current_lang),
        language_service.get_translated_button("btn_doctor_avail", current_lang),
        language_service.get_translated_button("btn_my_appts", current_lang),
        language_service.get_translated_button("btn_hosp_info", current_lang),
        language_service.get_translated_button("btn_patient_help", current_lang),
        language_service.get_translated_button("btn_emergency", current_lang)
    ]

    # Priority Gate: Check if user is triggering Existing Patient flow ("I already registered")
    is_existing_trigger = btn_id == "btn_existing_patient" or any(kw in msg_lower for kw in [
        "existing patient", "existing", "already registered", "i already registered", "i have registered", "already a patient"
    ])

    if is_existing_trigger:
        state["patient_identification_stage"] = "AWAITING_PATIENT_ID"
        state["registration_stage"] = None
        state["reg_confirmation_pending"] = False
        state["registration_edit_field"] = None
        state.pop("registration_name", None)
        if "registration_fields" in state and isinstance(state["registration_fields"], dict):
            state["registration_fields"]["first_name"] = None
            state["registration_fields"]["last_name"] = None
        prompt_text = language_service.get_patient_identification_prompt("ENTER_PATIENT_ID_PROMPT", current_lang)
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", prompt_text, current_lang, "PATIENT_IDENTIFICATION", state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": "PATIENT_IDENTIFICATION",
            "response": prompt_text,
            "interactive_buttons": []
        }

    # Explicit First-Time Visitor trigger
    is_explicit_reg = btn_id in ("btn_first_time", "btn_first_time_visitor") or any(kw in msg_lower for kw in [
        "first-time visitor", "first time visitor", "first time", "first-time", "new patient"
    ])

    if is_explicit_reg:
        stage = "REGISTRATION"
        state["patient_identification_stage"] = "REGISTRATION"
        state["registration_stage"] = "REGISTRATION"
        state["reg_confirmation_pending"] = False
        state["registration_edit_field"] = None
        # Start fresh registration fields
        state["registration_fields"] = {
            "first_name": None, "last_name": None, "date_of_birth": None, "gender": None, "phone": None, "reason_for_visit": None, "email": None, "blood_group": None
        }

    # Check if patient exists for whatsapp_val before entering registration or identification gate (unless explicitly registering, in registration flow, or already identified)
    if whatsapp_val and whatsapp_val != "919999999999" and not is_explicit_reg and stage not in ["REGISTRATION", "REGISTRATION_CONFIRMATION", "REGISTRATION_EDIT", "COMPLETED"] and not state.get("reg_confirmation_pending"):
        all_pats = patient_id_service.get_all_patients_by_phone(whatsapp_val)
        if len(all_pats) == 1:
            p_data = all_pats[0]
            pat_id = p_data["id"]
            full_name = format_patient_full_name(p_data.get("first_name"), p_data.get("last_name"), p_data.get("full_name"))
            state["patient_id"] = pat_id
            state["selected_patient_id"] = pat_id
            state["entities"]["patient_id"] = pat_id
            state["patient_identification_stage"] = "COMPLETED"
            state["interactive_buttons"] = main_menu_buttons

            resp = f"Welcome back, {full_name}! 👋\n\nHow can I help you today?"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_IDENTIFICATION", state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": "PATIENT_IDENTIFICATION",
                "response": resp,
                "interactive_buttons": main_menu_buttons,
                "has_welcome_image": True,
                "welcome_image": "/welcome_banner.jpg"
            }
        elif len(all_pats) > 1:
            sel_pid = state.get("selected_patient_id")
            if sel_pid and any(p["id"] == sel_pid for p in all_pats):
                p_data = [p for p in all_pats if p["id"] == sel_pid][0]
                pat_id = p_data["id"]
                full_name = format_patient_full_name(p_data.get("first_name"), p_data.get("last_name"), p_data.get("full_name"))
                state["patient_id"] = pat_id
                state["entities"]["patient_id"] = pat_id
                state["patient_identification_stage"] = "COMPLETED"
                state["interactive_buttons"] = main_menu_buttons

                resp = f"Welcome back, {full_name}! 👋\n\nHow can I help you today?"
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_IDENTIFICATION", state)
                return {
                    "success": True,
                    "conversation_id": conversation_code,
                    "language": current_lang,
                    "intent": "PATIENT_IDENTIFICATION",
                    "response": resp,
                    "interactive_buttons": main_menu_buttons,
                    "has_welcome_image": True,
                    "welcome_image": "/welcome_banner.jpg"
                }
            else:
                return prompt_patient_selection(conversation_code, state, current_lang, action_intent=state.get("pending_action_intent") or state.get("intent") or "PATIENT_PROFILE")

    # Leaving an unfinished registration (e.g. a WhatsApp registration form that was not
    # submitted): Main Menu / cancel returns the unregistered patient to the start choice
    # instead of re-asking for the next registration field.
    is_leave_request = btn_id == "btn_main_menu" or (
        not btn_id and msg_lower.strip(" .!") in ("main menu", "menu", "cancel", "exit")
    )
    if is_leave_request and stage in ("REGISTRATION", "REGISTRATION_EDIT") and not state.get("reg_confirmation_pending"):
        state["registration_fields"] = {
            "first_name": None, "last_name": None, "date_of_birth": None, "gender": None, "phone": None,
            "reason_for_visit": None, "email": None, "blood_group": None
        }
        state["registration_stage"] = None
        state["registration_edit_field"] = None
        state["registration_name"] = None
        state["registration_dob"] = None
        state["registration_gender"] = None
        clear_stale_registration_state(state)
        # A registered number (e.g. leaving a family-member registration) returns to its own
        # profiles / main menu, never to "existing patient or first-time?".
        registered = patient_id_service.get_all_patients_by_phone(whatsapp_val or "") if whatsapp_val else []
        if registered:
            if len(registered) == 1:
                p_data = registered[0]
                state["patient_id"] = p_data["id"]
                state["selected_patient_id"] = p_data["id"]
                state.setdefault("entities", {})["patient_id"] = p_data["id"]
                state["patient_identification_stage"] = "COMPLETED"
                full_name = format_patient_full_name(p_data.get("first_name"), p_data.get("last_name"), p_data.get("full_name"))
                resp = f"Welcome back, {full_name}! 👋\n\nHow can I help you today?"
                state["interactive_buttons"] = main_menu_buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_IDENTIFICATION", state)
                return {"success": True, "conversation_id": conversation_code, "language": current_lang,
                        "intent": "PATIENT_IDENTIFICATION", "response": resp, "interactive_buttons": main_menu_buttons}
            return prompt_patient_selection(conversation_code, state, current_lang)
        state["patient_identification_stage"] = "AWAITING_PATIENT_TYPE"
        prompt_text = language_service.get_patient_identification_prompt("PATIENT_IDENTIFICATION_PROMPT", current_lang)
        state["interactive_buttons"] = [
            language_service.get_translated_button("btn_first_time", current_lang),
            language_service.get_translated_button("btn_existing_patient", current_lang)
        ]
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", prompt_text, current_lang, "PATIENT_IDENTIFICATION", state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": "PATIENT_IDENTIFICATION",
            "response": prompt_text,
            "interactive_buttons": state["interactive_buttons"]
        }

    # Handle Language Buttons
    if btn_id and btn_id.startswith("btn_lang_"):
        lang_code_map = {
            "btn_lang_en": "ENGLISH", "btn_lang_ta": "TAMIL", "btn_lang_hi": "HINDI",
            "btn_lang_te": "TELUGU", "btn_lang_ml": "MALAYALAM", "btn_lang_kn": "KANNADA", "btn_lang_ur": "URDU"
        }
        current_lang = lang_code_map.get(btn_id, "ENGLISH")
        state["language"] = current_lang
        lang_msg = language_service.translate_response("LANGUAGE_CHANGED", current_lang)
        # First-time visitor in WhatsApp flow mode: language chosen -> welcome + registration form.
        if registration_flow_service.registration_mode() == "flow" and \
                not patient_id_service.get_all_patients_by_phone(whatsapp_val or "") and \
                registration_flow_service.flow_available(conversation_code, current_lang):
            return start_new_patient_registration(conversation_code, state, current_lang,
                                                  body_key="REG_FLOW_WELCOME_BODY", body_prefix=lang_msg)
        prompt_text = language_service.get_patient_identification_prompt("PATIENT_IDENTIFICATION_PROMPT", current_lang)
        full_resp = f"{lang_msg}\n\n{prompt_text}"
        state["interactive_buttons"] = [
            language_service.get_translated_button("btn_first_time", current_lang),
            language_service.get_translated_button("btn_existing_patient", current_lang)
        ]
        state["patient_identification_stage"] = "AWAITING_PATIENT_TYPE"
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", full_resp, current_lang, "PATIENT_IDENTIFICATION", state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": "PATIENT_IDENTIFICATION",
            "response": full_resp,
            "interactive_buttons": state["interactive_buttons"]
        }
    elif btn_id == "btn_retry_patient_id":
        stage = "AWAITING_PATIENT_ID"
        state["patient_identification_stage"] = "AWAITING_PATIENT_ID"
        prompt_text = language_service.get_patient_identification_prompt("ENTER_PATIENT_ID_PROMPT", current_lang)
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", prompt_text, current_lang, "PATIENT_IDENTIFICATION", state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": "PATIENT_IDENTIFICATION",
            "response": prompt_text,
            "interactive_buttons": []
        }

    # Stage: AWAITING_PATIENT_ID
    if stage == "AWAITING_PATIENT_ID":
        extracted_pid = extract_patient_id_from_text(msg_raw)
        if not extracted_pid and msg_raw:
            extracted_pid = msg_raw.upper().replace(" ", "")

        if extracted_pid:
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                numeric_part = extracted_pid.lstrip("P").lstrip("AT")
                cur.execute("""
                    SELECT id, patient_code, first_name, last_name, date_of_birth, gender, phone, whatsapp_number, guardian_phone
                    FROM patients
                    WHERE (UPPER(patient_code) = %s OR id::text = %s OR UPPER(patient_code) = %s) AND status = 'ACTIVE';
                """, (extracted_pid.upper(), numeric_part, f"P{numeric_part}"))
                matches = cur.fetchall()
                # Knowing an ID is not proof of identity: someone else's ID gets the "not found" reply.
                sender = verified_sender_phone(cur, conversation_code)
                row = next((r for r in matches if sender and any(n and normalize_phone(n) == sender for n in r[6:9])), None)

                if row:
                    pat_id, p_code, fn, ln, dob, gen = row[:6]
                    full_name = f"{fn or ''} {ln or ''}".strip() or "Patient"
                    str_dob = str(dob) if dob else "Not recorded"
                    str_gen = gen or "Not recorded"

                    cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (pat_id, conversation_code))
                    conn.commit()

                    state["patient_id"] = pat_id
                    state["selected_patient_id"] = pat_id
                    state["entities"]["patient_id"] = pat_id
                    state["patient_identification_stage"] = "COMPLETED"
                    state["interactive_buttons"] = main_menu_buttons

                    resp = language_service.get_patient_identification_prompt(
                        "PATIENT_FOUND_PROMPT", current_lang, patient_code=p_code, name=full_name, dob=str_dob, gender=str_gen
                    )
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_IDENTIFICATION", state)
                    return {
                        "success": True,
                        "conversation_id": conversation_code,
                        "language": current_lang,
                        "intent": "PATIENT_IDENTIFICATION",
                        "response": resp,
                        "interactive_buttons": main_menu_buttons
                    }
                else:
                    resp = language_service.get_patient_identification_prompt("PATIENT_ID_NOT_FOUND_PROMPT", current_lang)
                    state["interactive_buttons"] = [
                        language_service.get_translated_button("btn_retry_patient_id", current_lang),
                        language_service.get_translated_button("btn_first_time", current_lang)
                    ]
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_IDENTIFICATION", state)
                    return {
                        "success": True,
                        "conversation_id": conversation_code,
                        "language": current_lang,
                        "intent": "PATIENT_IDENTIFICATION",
                        "response": resp,
                        "interactive_buttons": state["interactive_buttons"]
                    }
            except Exception as e:
                conn.rollback()
                print(f"[PATIENT_ID_GATE] Error looking up patient ID {extracted_pid}: {e}")
            finally:
                cur.close()
                conn.close()

    # REGISTRATION CONFIRMATION & EDIT HANDLERS
    reg_fields = state.setdefault("registration_fields", {
        "first_name": None, "last_name": None, "date_of_birth": None, "gender": None, "phone": None, "reason_for_visit": None, "email": None, "blood_group": None
    })
    if not isinstance(reg_fields, dict):
        reg_fields = { "first_name": None, "last_name": None, "date_of_birth": None, "gender": None, "phone": None, "reason_for_visit": None, "email": None, "blood_group": None }
        state["registration_fields"] = reg_fields

    if not reg_fields.get("phone"):
        can_wa = to_canonical_e164(whatsapp_val) if whatsapp_val and whatsapp_val != "919999999999" else None
        reg_fields["phone"] = can_wa or (whatsapp_val if whatsapp_val != "919999999999" else None)

    # Action: CONFIRM REGISTRATION (btn_confirm_reg or text 'confirm')
    if btn_id == "btn_confirm_reg" or (state.get("reg_confirmation_pending") and msg_lower in ["confirm", "yes", "correct", "ok"]):
        return handle_registration_confirmation(conversation_code, state, current_lang)

    # Action: EDIT REGISTRATION (btn_edit_reg or text 'edit')
    if btn_id == "btn_edit_reg" or (state.get("reg_confirmation_pending") and msg_lower in ["edit", "change", "modify"]):
        state["patient_identification_stage"] = "REGISTRATION_EDIT"
        state["registration_stage"] = "REGISTRATION_EDIT"
        state["reg_confirmation_pending"] = False
        state["registration_edit_field"] = None

        resp = "What would you like to change?"
        buttons = [
            {"id": "btn_edit_reg_name", "title": "Name"},
            {"id": "btn_edit_reg_dob", "title": "DOB"},
            {"id": "btn_edit_reg_gender", "title": "Gender"},
            {"id": "btn_edit_reg_phone", "title": "Phone"},
            {"id": "btn_edit_reg_email", "title": "Email"},
            {"id": "btn_back_reg_confirm", "title": "Back"}
        ]
        state["interactive_buttons"] = buttons
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "REGISTER_PATIENT", state)
        return {
            "success": True, "conversation_id": conversation_code, "language": current_lang,
            "intent": "REGISTER_PATIENT", "response": resp, "interactive_buttons": buttons
        }

    # Action: Select Field to Edit
    if btn_id and btn_id.startswith("btn_edit_reg_"):
        field_target = btn_id.replace("btn_edit_reg_", "")
        state["patient_identification_stage"] = "REGISTRATION_EDIT"
        state["registration_stage"] = "REGISTRATION_EDIT"
        state["registration_edit_field"] = field_target

        if field_target == "name":
            resp = "Please enter your full name."
            buttons = []
        elif field_target == "dob":
            resp = "Please enter your Date of Birth (e.g., 20-Jan-2001 or 20/01/2001):"
            buttons = []
        elif field_target == "gender":
            resp = "Please select your gender:"
            buttons = [
                language_service.get_translated_button("btn_g_male", current_lang),
                language_service.get_translated_button("btn_g_female", current_lang),
                language_service.get_translated_button("btn_g_other", current_lang)
            ]
        elif field_target == "phone":
            resp = "Please enter your phone number with country code (e.g. +91 98765 43210):"
            buttons = []
        elif field_target == "email":
            resp = "Please enter your email address:"
            buttons = []
        else:
            resp = "What would you like to change?"
            buttons = [
                {"id": "btn_edit_reg_name", "title": "Name"},
                {"id": "btn_edit_reg_dob", "title": "DOB"},
                {"id": "btn_edit_reg_gender", "title": "Gender"},
                {"id": "btn_edit_reg_phone", "title": "Phone"},
                {"id": "btn_edit_reg_email", "title": "Email"},
                {"id": "btn_back_reg_confirm", "title": "Back"}
            ]

        state["interactive_buttons"] = buttons
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "REGISTER_PATIENT", state)
        return {
            "success": True, "conversation_id": conversation_code, "language": current_lang,
            "intent": "REGISTER_PATIENT", "response": resp, "interactive_buttons": buttons
        }

    if btn_id == "btn_back_reg_confirm":
        state["patient_identification_stage"] = "REGISTRATION_CONFIRMATION"
        state["registration_stage"] = "REGISTRATION_CONFIRMATION"
        state["reg_confirmation_pending"] = True
        state["registration_edit_field"] = None
        return render_registration_confirmation_card(conversation_code, state, current_lang)

    # State: REGISTRATION_EDIT (User submits update for active field)
    if stage == "REGISTRATION_EDIT" and state.get("registration_edit_field"):
        edit_field = state.get("registration_edit_field")
        if edit_field == "name":
            clean_n = msg_raw.strip()
            if entity_extractor.is_valid_person_name(clean_n):
                parts = clean_n.split(None, 1)
                reg_fields["first_name"] = parts[0].capitalize()
                reg_fields["last_name"] = parts[1].capitalize() if len(parts) > 1 else None
                state["registration_edit_field"] = None
                state["patient_identification_stage"] = "REGISTRATION_CONFIRMATION"
                state["registration_stage"] = "REGISTRATION_CONFIRMATION"
                state["reg_confirmation_pending"] = True
                return render_registration_confirmation_card(conversation_code, state, current_lang)
            else:
                resp = "Please provide a valid person name."
                state_manager.save_conversation_state(conversation_code, state)
                return {"success": True, "conversation_id": conversation_code, "language": current_lang, "intent": "REGISTER_PATIENT", "response": resp, "interactive_buttons": []}

        elif edit_field == "dob":
            dob_res = date_normalizer.parse_and_normalize_date(msg_raw)
            if dob_res and dob_res[0]:
                reg_fields["date_of_birth"] = dob_res[0]
                state["registration_edit_field"] = None
                state["patient_identification_stage"] = "REGISTRATION_CONFIRMATION"
                state["registration_stage"] = "REGISTRATION_CONFIRMATION"
                state["reg_confirmation_pending"] = True
                return render_registration_confirmation_card(conversation_code, state, current_lang)
            else:
                resp = "Please enter a valid Date of Birth (e.g., 20-Jan-2001 or 20/01/2001)."
                state_manager.save_conversation_state(conversation_code, state)
                return {"success": True, "conversation_id": conversation_code, "language": current_lang, "intent": "REGISTER_PATIENT", "response": resp, "interactive_buttons": []}

        elif edit_field == "gender":
            if btn_id in ["btn_g_male", "btn_gender_male"] or "male" in msg_lower:
                reg_fields["gender"] = "Male"
            elif btn_id in ["btn_g_female", "btn_gender_female"] or "female" in msg_lower:
                reg_fields["gender"] = "Female"
            elif btn_id in ["btn_g_other", "btn_gender_other"] or "other" in msg_lower:
                reg_fields["gender"] = "Other"

            if reg_fields.get("gender"):
                state["registration_edit_field"] = None
                state["patient_identification_stage"] = "REGISTRATION_CONFIRMATION"
                state["registration_stage"] = "REGISTRATION_CONFIRMATION"
                state["reg_confirmation_pending"] = True
                return render_registration_confirmation_card(conversation_code, state, current_lang)
            else:
                resp = "Please select a valid gender."
                btns = [
                    language_service.get_translated_button("btn_g_male", current_lang),
                    language_service.get_translated_button("btn_g_female", current_lang),
                    language_service.get_translated_button("btn_g_other", current_lang)
                ]
                return {"success": True, "conversation_id": conversation_code, "language": current_lang, "intent": "REGISTER_PATIENT", "response": resp, "interactive_buttons": btns}

        elif edit_field == "phone":
            e164_cand, _, is_v = parse_and_normalize_phone(msg_raw)
            if is_v and e164_cand:
                reg_fields["phone"] = e164_cand
                state["registration_edit_field"] = None
                state["patient_identification_stage"] = "REGISTRATION_CONFIRMATION"
                state["registration_stage"] = "REGISTRATION_CONFIRMATION"
                state["reg_confirmation_pending"] = True
                return render_registration_confirmation_card(conversation_code, state, current_lang)
            else:
                m = re.search(r"\b(\d{10,15})\b", msg_raw)
                if m:
                    reg_fields["phone"] = to_canonical_e164(m.group(1)) or m.group(1)
                    state["registration_edit_field"] = None
                    state["patient_identification_stage"] = "REGISTRATION_CONFIRMATION"
                    state["registration_stage"] = "REGISTRATION_CONFIRMATION"
                    state["reg_confirmation_pending"] = True
                    return render_registration_confirmation_card(conversation_code, state, current_lang)
                else:
                    resp = "Please enter a valid phone number with country code."
                    return {"success": True, "conversation_id": conversation_code, "language": current_lang, "intent": "REGISTER_PATIENT", "response": resp, "interactive_buttons": []}

        elif edit_field == "email":
            reg_fields["email"] = msg_raw.strip()
            state["registration_edit_field"] = None
            state["patient_identification_stage"] = "REGISTRATION_CONFIRMATION"
            state["registration_stage"] = "REGISTRATION_CONFIRMATION"
            state["reg_confirmation_pending"] = True
            return render_registration_confirmation_card(conversation_code, state, current_lang)

    # State: REGISTRATION Field Collection
    if stage in ["REGISTRATION", "AWAITING_NAME", "AWAITING_DOB", "AWAITING_GENDER"]:
        # 1. Parse Gender
        if btn_id in ["btn_g_male", "btn_gender_male"] or re.search(r"\b(male|man|boy|ஆண்|पुरुष|పురుషుడు|പുരുഷൻ|ಪುರುಷ|مرد)\b", msg_raw, re.IGNORECASE):
            reg_fields["gender"] = "Male"
        elif btn_id in ["btn_g_female", "btn_gender_female"] or re.search(r"\b(female|woman|girl|பெண்|महिला|స్త్రీ|സ്ത്രീ|മാതാവ്|മഹിಳೆ|عورت)\b", msg_raw, re.IGNORECASE):
            reg_fields["gender"] = "Female"
        elif btn_id in ["btn_g_other", "btn_gender_other"] or re.search(r"\b(other|மற்றவை|अन्य|ఇతర|മറ്റുള്ളവ|دیگر)\b", msg_raw, re.IGNORECASE):
            reg_fields["gender"] = "Other"

        # 2. Parse DOB
        if not reg_fields.get("date_of_birth") and msg_raw:
            dob_res = date_normalizer.parse_and_normalize_date(msg_raw)
            dob_extracted = dob_res[0] if dob_res and dob_res[0] else None
            if dob_extracted:
                reg_fields["date_of_birth"] = dob_extracted

        # 3. Parse Name (reject workflow control phrases & buttons)
        if msg_raw and not btn_id:
            is_workflow_cmd = any(kw in msg_lower for kw in [
                "already registered", "existing patient", "first time", "new patient",
                "confirm", "edit", "cancel", "back", "main menu", "switch patient",
                "my profile", "book appointment", "help", "emergency", "doctor"
            ])
            if not is_workflow_cmd and not reg_fields.get("first_name"):
                clean_name_text = msg_raw
                if reg_fields.get("date_of_birth"):
                    clean_name_text = re.sub(r"\b\d{1,4}[-/\.]\d{1,2}[-/\.]\d{1,4}\b", "", clean_name_text)
                clean_name_text = re.sub(r"\b(male|female|other|man|woman|boy|girl)\b", "", clean_name_text, flags=re.IGNORECASE).strip(" ,.-")

                if clean_name_text:
                    p_name_is = re.search(r"^(?:my\s+name\s+is|i\s+am|iam|name[:\s]+)\s+([a-zA-Z\s\.]+)", clean_name_text, re.IGNORECASE)
                    if p_name_is and entity_extractor.is_valid_person_name(p_name_is.group(1).strip()):
                        n_parts = p_name_is.group(1).strip().split(None, 1)
                        reg_fields["first_name"] = n_parts[0].capitalize()
                        reg_fields["last_name"] = n_parts[1].capitalize() if len(n_parts) > 1 else None
                    elif entity_extractor.is_valid_person_name(clean_name_text):
                        n_parts = clean_name_text.split(None, 1)
                        reg_fields["first_name"] = n_parts[0].capitalize()
                        reg_fields["last_name"] = n_parts[1].capitalize() if len(n_parts) > 1 else None

        # Prompt for missing fields sequentially
        if not reg_fields.get("first_name"):
            resp = "Please provide your name."
            if current_lang == "TAMIL": resp = "தயவுசெய்து உங்கள் பெயரை வழங்கவும்."
            elif current_lang == "HINDI": resp = "कृपया अपना नाम प्रदान करें।"
            elif current_lang == "TELUGU": resp = "దయచేసి మీ పేరును అందించండి."
            elif current_lang == "MALAYALAM": resp = "ദയവായി നിങ്ങളുടെ പേര് നൽകുക."
            elif current_lang == "KANNADA": resp = "ದಯವಿಟ್ಟು ನಿಮ್ಮ ಹೆಸರನ್ನು ನೀಡಿ."
            elif current_lang == "URDU": resp = "براہ کرم اپنا نام فراہم کریں۔"

            state["patient_identification_stage"] = "REGISTRATION"
            state["registration_stage"] = "REGISTRATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "REGISTER_PATIENT", state)
            # A freshly started registration goes through the single registration starter
            # (WhatsApp form in flow mode). This chat prompt continues only a chat registration.
            if is_explicit_reg and not state.get("registration_chat_fallback"):
                return start_new_patient_registration(conversation_code, state, current_lang)
            return {"success": True, "conversation_id": conversation_code, "language": current_lang, "intent": "REGISTER_PATIENT", "response": resp, "interactive_buttons": []}

        if not reg_fields.get("date_of_birth"):
            resp = "Please provide your date of birth."
            if current_lang == "TAMIL": resp = "தயவுசெய்து உங்கள் பிறந்த தேதியை வழங்கவும்."
            elif current_lang == "HINDI": resp = "कृपया अपनी जन्म तिथि प्रदान करें।"
            elif current_lang == "TELUGU": resp = "దయచేసి మీ పుట్టిన తేదీని అందించండి."
            elif current_lang == "MALAYALAM": resp = "ദയവായി നിങ്ങളുടെ ജനനത്തീയതി നൽകുക."
            elif current_lang == "KANNADA": resp = "ದಯವಿಟ್ಟು ನಿಮ್ಮ ಹುಟ್ಟಿದ ದಿನಾಂಕವನ್ನು ನೀಡಿ."
            elif current_lang == "URDU": resp = "براہ کرم اپنی تاریخ پیدائش فراہم کریں۔"

            state["patient_identification_stage"] = "REGISTRATION"
            state["registration_stage"] = "REGISTRATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "REGISTER_PATIENT", state)
            return {"success": True, "conversation_id": conversation_code, "language": current_lang, "intent": "REGISTER_PATIENT", "response": resp, "interactive_buttons": []}

        if not reg_fields.get("gender"):
            resp = "Please select your gender."
            if current_lang == "TAMIL": resp = "தயவுசெய்து உங்கள் பாலினத்தைத் தேர்ந்தெடுக்கவும்."
            elif current_lang == "HINDI": resp = "कृपया अपना लिंग चुनें।"
            elif current_lang == "TELUGU": resp = "దయచేసి మీ లింగాన్ని ఎంచుకోండి."
            elif current_lang == "MALAYALAM": resp = "ദയവായി നിങ്ങളുടെ ലിംഗഭേദം തിരഞ്ഞെടുക്കുക."
            elif current_lang == "KANNADA": resp = "ದಯವಿಟ್ಟು ನಿಮ್ಮ ಲಿಂಗವನ್ನು ಆಯ್ಕೆಮಾಡಿ."
            elif current_lang == "URDU": resp = "براہ کرم اپنا جنس منتخب کریں۔"

            state["patient_identification_stage"] = "REGISTRATION"
            state["registration_stage"] = "REGISTRATION"
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_g_male", current_lang),
                language_service.get_translated_button("btn_g_female", current_lang),
                language_service.get_translated_button("btn_g_other", current_lang)
            ]
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "REGISTER_PATIENT", state)
            return {"success": True, "conversation_id": conversation_code, "language": current_lang, "intent": "REGISTER_PATIENT", "response": resp, "interactive_buttons": state["interactive_buttons"]}

        # ALL REQUIRED FIELDS COLLECTED! Render Confirmation Card!
        state["patient_identification_stage"] = "REGISTRATION_CONFIRMATION"
        state["registration_stage"] = "REGISTRATION_CONFIRMATION"
        state["reg_confirmation_pending"] = True
        return render_registration_confirmation_card(conversation_code, state, current_lang)

    # Default / Initial Unknown Patient Gate Prompt (stage is None or AWAITING_PATIENT_TYPE)
    # Check if message text already contains Patient ID
    extracted_pid = extract_patient_id_from_text(msg_raw)
    if extracted_pid and not any(kw in msg_raw.lower() for kw in ["book", "doctor", "report", "cancel"]):
        state["patient_identification_stage"] = "AWAITING_PATIENT_ID"
        return handle_unknown_patient_identification_flow(conversation_code, state, message_text, current_lang, btn_id)

    # Check if initial message contains registration info e.g. "I am a new patient. Name John, DOB 15/08/2004..."
    if any(kw in msg_raw.lower() for kw in ["first-time", "first time", "new patient", "register"]) and not any(kw in msg_raw.lower() for kw in ["existing", "patient id"]):
        state["patient_identification_stage"] = "REGISTRATION"
        return handle_unknown_patient_identification_flow(conversation_code, state, message_text, current_lang, btn_id)

    # Initial Gate Prompt: Ask "Are you an existing patient or a first-time visitor?"
    state["patient_identification_stage"] = "AWAITING_PATIENT_TYPE"
    prompt_text = language_service.get_patient_identification_prompt("PATIENT_IDENTIFICATION_PROMPT", current_lang)
    state["interactive_buttons"] = [
        language_service.get_translated_button("btn_first_time", current_lang),
        language_service.get_translated_button("btn_existing_patient", current_lang)
    ]
    state_manager.save_conversation_state(conversation_code, state)
    log_message_to_db(conversation_code, "AI_AGENT", prompt_text, current_lang, "PATIENT_IDENTIFICATION", state)
    return {
        "success": True,
        "conversation_id": conversation_code,
        "language": current_lang,
        "intent": "PATIENT_IDENTIFICATION",
        "response": prompt_text,
        "interactive_buttons": state["interactive_buttons"]
    }


def resolve_reason_for_visit(llm_route: Optional[dict], message_text: Optional[str] = None) -> Optional[str]:
    """
    Concise "Reason for Visit" for this turn: the router's extracted reason (LLM structured
    medical_reason, or rule-based symptoms when the LLM is unavailable); otherwise the
    patient's own words only when they already form a short complaint (e.g. "knee pain").
    Never returns a full sentence; returns None so callers keep their existing default.
    """
    route = llm_route or {}
    return (
        reason_for_visit.clean_reason_for_visit(route.get("medical_reason"))
        or reason_for_visit.clean_reason_for_visit(route.get("symptoms"))
        or reason_for_visit.clean_reason_for_visit(message_text)
    )


def discard_pending_booking(state: dict) -> tuple:
    """
    Abandons the appointment draft awaiting confirmation (Cancel on the confirmation card)
    and releases the conversation from the confirmation stage.
    Returns (response_text, interactive_buttons).
    """
    state["confirmation_pending"] = False
    state["confirmation_details"] = {}
    state["intent"] = "GREETING"
    if state.get("conversation_state") == "CONFIRMATION_PENDING":
        state["conversation_state"] = "ACTIVE"
    if state.get("booking_stage") == conversation_stages.Stage.AWAITING_CONFIRMATION.value:
        state["booking_stage"] = None
    buttons = [
        {"id": "btn_book_appt", "title": "Book Appointment"},
        {"id": "btn_hosp_info", "title": "Hospital Information"}
    ]
    state["interactive_buttons"] = buttons
    return "Appointment booking cancelled. How else can I help you today?", buttons


def ensure_patient_selected(conversation_code: str, state: dict, current_lang: str, action_intent: str) -> tuple:
    """
    Validates patient selection for multi-patient WhatsApp contact numbers.
    Returns (is_selected: bool, response_dict: dict or None).
    If is_selected is False, response_dict contains the interactive patient selection prompt.
    """
    w_num = extract_whatsapp_number(conversation_code, state)
    all_pats = patient_id_service.get_all_patients_by_phone(w_num)
    if not all_pats or state.get("active_workflow") == "REGISTRATION" or state.get("conversation_state") == "REGISTER_NEW_PATIENT" or state.get("registration_stage") in ["AWAITING_NAME", "AWAITING_DOB", "AWAITING_GENDER"]:
        return True, None

    # Rule 0: a child linked only by guardian phone stays selected
    child_id = selected_guardian_child(conversation_code, state, all_pats)
    if child_id:
        state["patient_id"] = child_id
        state.setdefault("entities", {})["patient_id"] = child_id
        return True, None

    # Rule 1: Single Patient -> auto-select
    if len(all_pats) == 1:
        p_id = all_pats[0]["id"]
        state["patient_id"] = p_id
        state["selected_patient_id"] = p_id
        state.setdefault("entities", {})["patient_id"] = p_id
        return True, None

    # Rule 2: Multiple Patients -> check if valid selected_patient_id exists
    sel_pid = state.get("selected_patient_id") or state.get("patient_id")
    if sel_pid:
        matched = next((p for p in all_pats if str(p["id"]) == str(sel_pid) or str(p.get("patient_code")) == str(sel_pid)), None)
        if matched:
            state["selected_patient_id"] = matched["id"]
            state["patient_id"] = matched["id"]
            state.setdefault("entities", {})["patient_id"] = matched["id"]
            return True, None

    # Not selected yet -> prompt patient selection screen
    prompt_res = prompt_patient_selection(conversation_code, state, current_lang, action_intent=action_intent)
    return False, prompt_res


def handle_switch_patient_flow(conversation_code: str, state: dict, current_lang: str) -> dict:
    """
    Handles Switch Patient workflow:
    1. Fetches all linked patients for current WhatsApp number.
    2. Deduplicates by patient_id.
    3. Validates ownership against current WhatsApp number.
    4. If multiple: renders patient profile selection list with structured IDs.
    5. If 1: selects patient and displays profile card.
    6. If 0: prompts new patient registration flow.
    7. Clears stale transient context.
    """
    state["profile_update_field"] = None
    state["profile_update_stage"] = None
    state["payment_context"] = None
    state["bill_id"] = None
    state["bill_patient_id"] = None
    state["bill_patient_name"] = None
    state["bill_patient_code"] = None
    state["bill_reference"] = None
    state["bill_total_amount"] = None
    state["bill_paid_amount"] = None
    state["bill_outstanding_amount"] = None
    state["dependent_patient_id"] = None
    state["dependent_name"] = None
    state["booking_patient_id"] = None
    state["modifying_booking_id"] = None
    state["selected_xray_id"] = None
    state["selected_discharge_id"] = None
    state["selected_report_id"] = None
    if isinstance(state.get("entities"), dict):
        state["entities"]["patient_id"] = None
        state["entities"]["patient_name_override"] = None

    w_num = extract_whatsapp_number(conversation_code, state)
    all_pats = patient_id_service.get_all_patients_by_phone(w_num)

    if len(all_pats) > 1:
        state["selected_patient_id"] = None
        state["patient_id"] = None
        return prompt_patient_selection(conversation_code, state, current_lang, action_intent="PATIENT_PROFILE")
    elif len(all_pats) == 1:
        p_id = all_pats[0]["id"]
        state["selected_patient_id"] = p_id
        state["patient_id"] = p_id
        state.setdefault("entities", {})["patient_id"] = p_id
        state["patient_identification_stage"] = "COMPLETED"
        return build_patient_profile_response(conversation_code, state, current_lang)
    else:
        return start_new_patient_registration(conversation_code, state, current_lang)


def start_new_patient_registration(conversation_code: str, state: dict, current_lang: str,
                                   reset_identity: bool = False, offer_form: bool = True,
                                   body_key: str = "REG_FLOW_BODY", body_prefix: Optional[str] = None) -> dict:
    """
    The single way new-patient registration starts.

    WhatsApp + REGISTRATION_MODE=flow (with a Flow for the language): the reply carries
    "registration_flow" and the WhatsApp sender delivers the native registration form. The
    chat registration states are NOT entered, so a patient who ignores the form is never
    trapped: any later message or menu action works normally.

    Otherwise (chat mode, web chat, Flow not configured, or offer_form=False after a failed
    send): the conversational registration starts exactly as before.
    """
    if offer_form and registration_flow_service.flow_available(conversation_code, current_lang):
        for key, value in (("registration_stage", None), ("registration_edit_field", None),
                           ("active_workflow", None), ("reg_confirmation_pending", False)):
            state[key] = value
        if state.get("patient_identification_stage") in ("REGISTRATION", "REGISTRATION_EDIT", "AWAITING_PATIENT_TYPE"):
            state["patient_identification_stage"] = None
        if state.get("conversation_state") == "REGISTER_NEW_PATIENT":
            state["conversation_state"] = "ACTIVE"
        state["registration_chat_fallback"] = False
        state["registration_form_offered"] = True
        body = language_service.translate_response(body_key, current_lang)
        if body_prefix:
            body = f"{body_prefix}\n\n{body}"
        state["interactive_buttons"] = []
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", body, current_lang, "PATIENT_REGISTRATION", state)
        return {
            "response": body,
            "intent": "PATIENT_REGISTRATION",
            "language": current_lang,
            "interactive_buttons": [],
            "registration_flow": {"body_key": body_key, "body_prefix": body_prefix},
        }

    if offer_form and registration_flow_service.registration_mode() == "flow" and str(conversation_code).startswith("WA_"):
        registration_flow_service.log_chat_fallback("registration Flow not available", current_lang, conversation_code)

    state["conversation_state"] = "REGISTER_NEW_PATIENT"
    state["active_workflow"] = "REGISTRATION"
    state["registration_stage"] = "AWAITING_NAME"
    state["patient_identification_stage"] = "REGISTRATION"
    state["intent"] = "PATIENT_REGISTRATION"
    state["registration_chat_fallback"] = registration_flow_service.registration_mode() == "flow"
    if reset_identity:
        state["patient_id"] = None
        state["selected_patient_id"] = None
        state["registration_name"] = None
        state["registration_dob"] = None
        state["registration_gender"] = None
    resp = language_service.translate_response("NEW_PATIENT_PROMPT", language=current_lang)
    state["interactive_buttons"] = []
    state_manager.save_conversation_state(conversation_code, state)
    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_REGISTRATION", state)
    return {
        "response": resp,
        "intent": "PATIENT_REGISTRATION",
        "language": current_lang,
        "interactive_buttons": [],
        "registration_flow": False,
    }


def clear_stale_registration_state(state: dict) -> None:
    """Ends an unfinished registration / identification step (draft fields are discarded)."""
    state["patient_identification_stage"] = None
    state["registration_stage"] = None
    state["registration_edit_field"] = None
    state["reg_confirmation_pending"] = False
    state["registration_chat_fallback"] = False
    state["registration_form_offered"] = False
    if state.get("active_workflow") == "REGISTRATION":
        state["active_workflow"] = None
    if state.get("conversation_state") == "REGISTER_NEW_PATIENT":
        state["conversation_state"] = "ACTIVE"
    if state.get("intent") in ("PATIENT_REGISTRATION", "REGISTER_PATIENT", "NEW_PATIENT_REGISTRATION"):
        state["intent"] = "GREETING"


def already_registered_response(conversation_code: str, state: dict, current_lang: str) -> dict:
    """Reply for a registered WhatsApp number that asks to register: no form, main menu instead."""
    resp = language_service.translate_response("REG_ALREADY_REGISTERED", current_lang)
    buttons = language_service.get_main_menu_buttons(current_lang)
    state["interactive_buttons"] = buttons
    state_manager.save_conversation_state(conversation_code, state)
    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_IDENTIFICATION", state)
    return {"response": resp, "intent": "PATIENT_IDENTIFICATION", "language": current_lang, "interactive_buttons": buttons}


# Buttons an unregistered visitor may use without a patient record (answered normally).
_GENERAL_INFO_BUTTONS = {
    "btn_hosp_info", "btn_visiting_hours", "btn_other_services", "btn_cat_doctors", "btn_doctor_avail",
    "btn_cat_staff", "btn_talk_staff_exec", "btn_emergency", "btn_cat_voice_lang", "btn_change_language",
}
# Intents that need a patient record; an unregistered visitor gets the form with a "register first" note.
_RECORD_INTENTS = {
    "BOOK_APPOINTMENT", "APPOINTMENT_STATUS", "CANCEL_APPOINTMENT", "RESCHEDULE_APPOINTMENT",
    "SYMPTOM_GUIDANCE", "PATIENT_REPORTS", "APPOINTMENT_TIME", "APPOINTMENT_DATE", "DEPENDENT_PATIENT",
}
_REGISTRATION_BUTTONS = {"btn_first_time", "btn_first_time_visitor", "btn_new_patient", "btn_pre_reg", "btn_main_menu"}


def route_registration_entry(conversation_code: str, state: dict, message_text: str, btn_id: Optional[str],
                             interactive_id: Optional[str], current_lang: str, has_patient_record: bool):
    """
    Decides, before the existing patient-identification routing, how registration-related
    messages are handled in WhatsApp flow mode. Returns:
      - a reply dict (registration form, or "already registered"),
      - "PASSTHROUGH" (unregistered visitor asking a general question: answer it normally),
      - None (continue with the existing routing unchanged).
    """
    if registration_flow_service.registration_mode() != "flow" or not str(conversation_code).startswith("WA_"):
        return None
    text = (message_text or "").strip()
    typed = not interactive_id

    if has_patient_record:
        # Registered numbers never get the form for a typed request or the first-time buttons.
        # The explicit "New patient" button (registering a family member) keeps opening it.
        asks_registration = btn_id in ("btn_first_time", "btn_first_time_visitor") or (
            typed and intent_detector.is_registration_request(text)
        )
        return already_registered_response(conversation_code, state, current_lang) if asks_registration else None

    # Unregistered number
    chat_registration_active = state.get("registration_chat_fallback") and (
        state.get("patient_identification_stage") in ("REGISTRATION", "REGISTRATION_CONFIRMATION", "REGISTRATION_EDIT")
        or state.get("registration_stage") in ("AWAITING_NAME", "AWAITING_DOB", "AWAITING_GENDER", "REGISTRATION",
                                               "REGISTRATION_CONFIRMATION", "REGISTRATION_EDIT")
        or state.get("reg_confirmation_pending")
    )
    if chat_registration_active:
        return None  # conversational fallback already in progress
    if btn_id and btn_id.startswith(("btn_lang_", "btn_edit_reg", "btn_confirm_reg", "btn_g_")):
        return None
    if btn_id in ("btn_existing_patient", "btn_retry_patient_id") or \
            state.get("patient_identification_stage") == "AWAITING_PATIENT_ID" or \
            (typed and intent_detector.is_existing_patient_request(text)):
        return None  # existing identification by patient ID / registered number
    if btn_id in _GENERAL_INFO_BUTTONS or (typed and not btn_id and intent_detector.is_general_question(text)):
        return "PASSTHROUGH"
    if not registration_flow_service.flow_available(conversation_code, current_lang):
        registration_flow_service.log_chat_fallback("registration Flow not available", current_lang, conversation_code)
        return None

    needs_record = (btn_id and btn_id not in _REGISTRATION_BUTTONS) or (
        typed and intent_detector.detect_intent(text, None) in _RECORD_INTENTS
    )
    body_key = "REG_FLOW_GATE_BODY" if needs_record else "REG_FLOW_WELCOME_BODY"
    return start_new_patient_registration(conversation_code, state, current_lang, body_key=body_key)


def prompt_patient_selection(conversation_code: str, state: dict, current_lang: str, action_intent: str = "PATIENT_PROFILE", custom_prompt: str = None) -> dict:
    """
    Renders an interactive patient selection screen when multiple patient records
    are associated with a single WhatsApp contact number. Reuses active patient context if valid.
    """
    w_num = extract_whatsapp_number(conversation_code, state)
    patients = patient_id_service.get_all_patients_by_phone(w_num)
    if not patients:
        return build_patient_profile_response(conversation_code, state, current_lang)

    # 1. Reuse existing active patient selection if already valid for this phone number
    sel_pid = state.get("selected_patient_id") or state.get("patient_id")
    if sel_pid and any(str(p["id"]) == str(sel_pid) or str(p.get("patient_code")) == str(sel_pid) for p in patients):
        matching_pat = [p for p in patients if str(p["id"]) == str(sel_pid) or str(p.get("patient_code")) == str(sel_pid)][0]
        state["selected_patient_id"] = matching_pat["id"]
        state["patient_id"] = matching_pat["id"]
        state.setdefault("entities", {})["patient_id"] = matching_pat["id"]
        state["patient_identification_stage"] = "COMPLETED"
        if action_intent in ["BOOK_APPOINTMENT", "DEPENDENT_BOOKING", "APPOINTMENT_CONFIRMATION"]:
            state["booking_stage"] = "AWAITING_SYMPTOM"
            state["previous_question"] = "ask_booking_symptom"
            state["active_workflow"] = "BOOKING"
            state["intent"] = "BOOK_APPOINTMENT"
            p_full_name = format_patient_full_name(matching_pat.get("first_name"), matching_pat.get("last_name"), matching_pat.get("full_name"))
            p_code = str(matching_pat.get("patient_code") or f"MER-PAT-{str(matching_pat['id']).zfill(7)}").strip().strip("`")
            resp = f"Booking for: *{p_full_name}* (`{p_code}`)\n\n" + language_service.translate_response("ASK_BOOKING_REASON", current_lang)
            state["interactive_buttons"] = []
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
            return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": []}
        elif action_intent == "MY_APPOINTMENTS":
            return build_my_appointments_response(conversation_code, state, current_lang)
        elif action_intent == "PATIENT_DOCUMENTS":
            return process_agent_message(conversation_code, matching_pat.get("patient_code"), "btn_my_documents", current_lang, "btn_my_documents")
        elif action_intent == "PATIENT_REPORTS":
            return process_agent_message(conversation_code, matching_pat.get("patient_code"), "btn_my_reports", current_lang, "btn_my_reports")
        elif action_intent in ("BILLING_AND_PAYMENTS", "BILLING"):
            return process_agent_message(conversation_code, matching_pat.get("patient_code"), "btn_my_bill", current_lang, "btn_my_bill")
        else:
            return build_patient_profile_response(conversation_code, state, current_lang)

    # 2. If only one patient record is linked to this phone, auto-select it directly
    if len(patients) == 1:
        single_p = patients[0]
        state["selected_patient_id"] = single_p["id"]
        state["patient_id"] = single_p["id"]
        state.setdefault("entities", {})["patient_id"] = single_p["id"]
        state["patient_identification_stage"] = "COMPLETED"
        state_manager.save_conversation_state(conversation_code, state)
        if action_intent in ["BOOK_APPOINTMENT", "DEPENDENT_BOOKING", "APPOINTMENT_CONFIRMATION"]:
            state["booking_stage"] = "AWAITING_SYMPTOM"
            state["previous_question"] = "ask_booking_symptom"
            state["active_workflow"] = "BOOKING"
            state["intent"] = "BOOK_APPOINTMENT"
            p_full_name = format_patient_full_name(single_p.get("first_name"), single_p.get("last_name"), single_p.get("full_name"))
            p_code = str(single_p.get("patient_code") or f"MER-PAT-{str(single_p['id']).zfill(7)}").strip().strip("`")
            resp = f"Booking for: *{p_full_name}* (`{p_code}`)\n\n" + language_service.translate_response("ASK_BOOKING_REASON", current_lang)
            state["interactive_buttons"] = []
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
            return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": []}
        elif action_intent == "MY_APPOINTMENTS":
            return build_my_appointments_response(conversation_code, state, current_lang)
        elif action_intent == "PATIENT_DOCUMENTS":
            return process_agent_message(conversation_code, single_p.get("patient_code"), "btn_my_documents", current_lang, "btn_my_documents")
        elif action_intent == "PATIENT_REPORTS":
            return process_agent_message(conversation_code, single_p.get("patient_code"), "btn_my_reports", current_lang, "btn_my_reports")
        elif action_intent in ("BILLING_AND_PAYMENTS", "BILLING"):
            return process_agent_message(conversation_code, single_p.get("patient_code"), "btn_my_bill", current_lang, "btn_my_bill")
        else:
            return build_patient_profile_response(conversation_code, state, current_lang)

    state["pending_stage"] = "AWAITING_PATIENT_SELECTION"
    state["pending_action_intent"] = action_intent

    # Format text prompt listing matching profiles with complete Name and Patient Code:
    patient_lines = []
    for idx, p in enumerate(patients[:9], 1):
        p_code = str(p.get("patient_code") or f"MER-PAT-{str(p['id']).zfill(7)}").strip().strip("`")
        full_n = format_patient_full_name(p.get("first_name"), p.get("last_name"), p.get("full_name"))
        patient_lines.append(f"*{idx}. {full_n}* - `{p_code}`")

    pat_list_text = "\n".join(patient_lines)

    if custom_prompt:
        header = custom_prompt
    elif current_lang == "TAMIL":
        header = "👤 *நோயாளியின் சுயவிவரங்கள்*\n\nஇந்த வாட்ஸ்அப் எண்ணுடன் பல நோயாளி சுயவிவரங்கள் இணைக்கப்பட்டுள்ளன:\n\n"
    elif current_lang == "HINDI":
        header = "👤 *मरीजों की प्रोफ़ाइल*\n\nइस व्हाट्सएप नंबर से कई मरीजों की प्रोफ़ाइल जुड़ी हुई हैं:\n\n"
    else:
        header = "👤 *Patient Profiles*\n\nMultiple patient profiles are registered under this WhatsApp number:\n\n"

    resp = f"{header}{pat_list_text}\n\nPlease select a profile below to continue:"

    # Format reply buttons with primary patient name (<= 20 chars) and unique titles
    buttons = []
    seen_titles = {}
    for p in patients[:9]:
        full_n = format_patient_full_name(p.get("first_name"), p.get("last_name"), p.get("full_name"))
        base_title = full_n[:20].strip() if full_n else f"Patient {p['id']}"
        if base_title in seen_titles:
            seen_titles[base_title] += 1
            suffix = f" ({seen_titles[base_title]})"
            final_title = base_title[:20 - len(suffix)] + suffix
        else:
            seen_titles[base_title] = 1
            final_title = base_title

        buttons.append({"id": f"btn_select_pat_{p['id']}", "title": final_title})

    state["interactive_buttons"] = buttons
    state_manager.save_conversation_state(conversation_code, state)
    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, action_intent, state)

    return {
        "success": True,
        "conversation_id": conversation_code,
        "language": current_lang,
        "intent": action_intent,
        "response": resp,
        "interactive_buttons": buttons
    }


def build_billing_response(conversation_code: str, state: dict, current_lang: str) -> dict:
    """
    Authoritative billing response for WhatsApp Patient Desk.
    Uses canonical patient_360_service.get_patient_unified_billing_statement
    to surface accurate totals, categories (inpatient, outpatient, pharmacy, lab/x-ray),
    and payment options without duplicate records.
    """
    is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="BILLING_AND_PAYMENTS")
    if not is_sel:
        return p_res

    pat_id = state.get("selected_patient_id") or state.get("patient_id")
    stmt = patient_360_service.get_patient_unified_billing_statement(pat_id) if pat_id else None

    if not stmt or not stmt.get("records"):
        p_name = stmt["patient"]["name"] if stmt and stmt.get("patient") else "Patient"
        p_code = stmt["patient"]["patient_code"] if stmt and stmt.get("patient") else ""
        resp = (
            f"💳 *Hospital Bill & Payments*\n\n"
            f"Patient: *{p_name}* (`{p_code}`)\n"
            "No hospital billing records found for this patient profile.\n"
            "Outstanding Balance: ₹0\n\n"
            "All hospital dues are fully settled."
        )
        buttons = [
            language_service.get_translated_button("btn_payment_history", current_lang),
            {"id": "btn_switch_patient", "title": "Switch Patient"},
            language_service.get_translated_button("btn_main_menu", current_lang)
        ]
        state["interactive_buttons"] = buttons
        state["intent"] = "BILLING_AND_PAYMENTS"
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
        return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}

    p_info = stmt["patient"]
    p_name = p_info["name"]
    p_code = p_info["patient_code"]
    summ = stmt["summary"]

    tot_str = f"₹{int(summ['total_billed']):,}" if float(summ['total_billed']).is_integer() else f"₹{summ['total_billed']:,.2f}"
    paid_str = f"₹{int(summ['total_paid']):,}" if float(summ['total_paid']).is_integer() else f"₹{summ['total_paid']:,.2f}"
    out_val = summ["outstanding_balance"]
    out_str = f"₹{int(out_val):,}" if float(out_val).is_integer() else f"₹{out_val:,.2f}"

    lines = [
        f"💳 *Hospital Bill & Payments*",
        f"Patient: *{p_name}* (`{p_code}`)",
        f"Account Status: *{'Settled / Cleared' if out_val <= 0 else 'Pending Balance'}*",
        "",
        f"• Total Billed: *{tot_str}*",
        f"• Total Paid: *{paid_str}*",
        f"• *Outstanding Balance Due:* *{out_str}*",
        ""
    ]

    cat_lines = []
    if summ.get("hospital_accommodation", 0) > 0:
        h_str = f"₹{int(summ['hospital_accommodation']):,}" if float(summ['hospital_accommodation']).is_integer() else f"₹{summ['hospital_accommodation']:,.2f}"
        cat_lines.append(f"  - Inpatient Care: {h_str}")
    if summ.get("consultations", 0) > 0:
        c_str = f"₹{int(summ['consultations']):,}" if float(summ['consultations']).is_integer() else f"₹{summ['consultations']:,.2f}"
        cat_lines.append(f"  - Consultations / OPD: {c_str}")
    if summ.get("pharmacy", 0) > 0:
        ph_str = f"₹{int(summ['pharmacy']):,}" if float(summ['pharmacy']).is_integer() else f"₹{summ['pharmacy']:,.2f}"
        cat_lines.append(f"  - Pharmacy & Meds: {ph_str}")
    if summ.get("diagnostic", 0) > 0:
        d_str = f"₹{int(summ['diagnostic']):,}" if float(summ['diagnostic']).is_integer() else f"₹{summ['diagnostic']:,.2f}"
        cat_lines.append(f"  - Lab & Radiology: {d_str}")

    if cat_lines:
        lines.append("*Billing Breakdown:*")
        lines.extend(cat_lines)
        lines.append("")

    if out_val > 0:
        lines.append("Select *Make Payment* to pay the verified outstanding amount:")
        buttons = [
            language_service.get_translated_button("btn_pay_bill", current_lang),
            language_service.get_translated_button("btn_view_bill", current_lang),
            language_service.get_translated_button("btn_payment_history", current_lang),
            {"id": "btn_switch_patient", "title": "Switch Patient"},
            language_service.get_translated_button("btn_main_menu", current_lang)
        ]
    else:
        lines.append("✅ *All hospital bills and charges for this account are fully settled.*")
        buttons = [
            language_service.get_translated_button("btn_view_bill", current_lang),
            language_service.get_translated_button("btn_payment_history", current_lang),
            {"id": "btn_switch_patient", "title": "Switch Patient"},
            language_service.get_translated_button("btn_main_menu", current_lang)
        ]

    resp = "\n".join(lines)
    state["interactive_buttons"] = buttons
    state["intent"] = "BILLING_AND_PAYMENTS"
    state["bill_outstanding_amount"] = out_val
    state["bill_patient_id"] = pat_id
    state["bill_patient_name"] = p_name
    state["bill_patient_code"] = p_code
    state_manager.save_conversation_state(conversation_code, state)
    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
    return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}


def build_patient_profile_response(conversation_code: str, state: dict, current_lang: str) -> dict:
    """
    Fetches ground truth patient record from PostgreSQL database,
    formats clean Patient Profile Details, and returns response payload.
    """
    w_num = extract_whatsapp_number(conversation_code, state)
    all_pats = patient_id_service.get_all_patients_by_phone(w_num)

    if len(all_pats) > 1 and not state.get("selected_patient_id"):
        return prompt_patient_selection(conversation_code, state, current_lang, action_intent="PATIENT_PROFILE")

    pat_id = state.get("selected_patient_id") or state.get("patient_id")
    p_data = None

    if pat_id:
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("""
                SELECT id, patient_code, first_name, last_name, phone, whatsapp_number, date_of_birth, gender 
                FROM patients 
                WHERE (CAST(id AS TEXT) = %s OR patient_code = %s) AND (status IS NULL OR status = 'ACTIVE');
            """, (str(pat_id), str(pat_id)))
            row = cur.fetchone()
            if row:
                p_data = {
                    "id": row[0],
                    "patient_code": row[1],
                    "first_name": row[2],
                    "last_name": row[3],
                    "phone": row[4],
                    "whatsapp_number": row[5],
                    "date_of_birth": row[6],
                    "gender": row[7]
                }
        finally:
            cur.close()
            conn.close()

    if not p_data and all_pats and len(all_pats) >= 1:
        p_data = all_pats[0]
        state["patient_id"] = p_data["id"]
        state["selected_patient_id"] = p_data["id"]
        state.setdefault("entities", {})["patient_id"] = p_data["id"]

    if p_data:
        p_code = p_data.get("patient_code") or f"MER-PAT-{str(p_data.get('id')).zfill(7)}"
        full_n = format_patient_full_name(p_data.get("first_name"), p_data.get("last_name"), p_data.get("full_name"))
        dob_str = str(p_data.get("date_of_birth")) if p_data.get("date_of_birth") else "Not recorded"
        g_str = p_data.get("gender") or "Not recorded"
        ph_str = p_data.get("phone") or p_data.get("whatsapp_number") or w_num

        p_info = {
            "patient_code": p_code,
            "name": full_n,
            "phone": ph_str,
            "dob": dob_str,
            "gender": g_str
        }
        resp = language_service.format_patient_profile_card(p_info, current_lang)
    else:
        reg_res = start_new_patient_registration(conversation_code, state, current_lang)
        resp, buttons = reg_res["response"], reg_res["interactive_buttons"]
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": "PATIENT_REGISTRATION",
            "registration_flow": reg_res["registration_flow"],
            "response": resp,
            "interactive_buttons": buttons
        }

    buttons = [
        language_service.get_translated_button("btn_change_profile", current_lang),
        language_service.get_translated_button("btn_my_appts", current_lang),
        language_service.get_translated_button("btn_my_reports", current_lang)
    ]
    if len(all_pats) > 1:
        buttons.append(language_service.get_translated_button("btn_switch_patient", current_lang))
    buttons.append(language_service.get_translated_button("btn_main_menu", current_lang))

    state["interactive_buttons"] = buttons
    state["intent"] = "PATIENT_PROFILE"
    state_manager.save_conversation_state(conversation_code, state)
    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_PROFILE", state)
    return {
        "success": True,
        "conversation_id": conversation_code,
        "language": current_lang,
        "intent": "PATIENT_PROFILE",
        "response": resp,
        "interactive_buttons": buttons
    }


def handle_profile_update_flow(conversation_code: str, state: dict, message_text: str, current_lang: str, btn_id: str = None) -> dict:
    """
    Handles targeted field updates for an existing patient profile (Name, DOB, Gender, Phone).
    Updates ONLY the selected field in PostgreSQL, re-reads updated ground truth, and displays refreshed profile.
    """
    msg_raw = (message_text or "").strip()
    msg_lwr = msg_raw.lower()

    if btn_id in ("btn_back_profile", "btn_view_profile") or msg_lwr in ["back", "cancel", "back to profile", "main menu"]:
        state["profile_update_stage"] = None
        state["profile_update_field"] = None
        return build_patient_profile_response(conversation_code, state, current_lang)

    field = state.get("profile_update_field")
    pat_id = state.get("selected_patient_id") or state.get("patient_id")

    if not pat_id:
        w_num = conversation_code.replace("WA_", "").split("_")[0]
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT patient_id, whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
            r = cur.fetchone()
            if r:
                if r[0]:
                    pat_id = r[0]
                elif r[1] and r[1] != "919999999999":
                    w_num = r[1]
        finally:
            cur.close()
            conn.close()

        if not pat_id and w_num and w_num != "919999999999":
            lookup = patient_id_service.identify_patient_by_phone(w_num)
            if lookup.get("found"):
                p_data = lookup.get("patient") or (lookup.get("patients")[0] if lookup.get("patients") else None)
                if p_data:
                    pat_id = p_data["id"]
                    state["patient_id"] = pat_id
                    state["entities"]["patient_id"] = pat_id

    if not pat_id:
        state["profile_update_stage"] = None
        state["profile_update_field"] = None
        resp_err = "No active patient profile was found to update."
        return {
            "success": False,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": "PATIENT_PROFILE",
            "response": resp_err,
            "interactive_buttons": [language_service.get_translated_button("btn_main_menu", current_lang)]
        }

    # 1. Update Name ONLY
    if field == "NAME":
        name_clean = msg_raw
        prefixes = [
            r"^change\s+(my\s+)?name\s+to\s+",
            r"^update\s+(my\s+)?name\s+to\s+",
            r"^set\s+(my\s+)?name\s+to\s+",
            r"^change\s+to\s+",
            r"^update\s+to\s+",
            r"^my\s+name\s+is\s+",
            r"^name\s+is\s+",
            r"^it\s+is\s+",
            r"^change\s+name\s+",
            r"^update\s+name\s+",
            r"^change\s+",
            r"^update\s+",
            r"^edit\s+name\s+to\s+",
            r"^edit\s+name\s+",
            r"^edit\s+"
        ]
        for p in prefixes:
            name_clean = re.sub(p, "", name_clean, flags=re.IGNORECASE).strip()

        # Check if name is valid (letters, spaces, hyphens, dots)
        is_plausible = bool(re.match(r"^[a-zA-Z\s\.\-']+$", name_clean)) and len(name_clean) >= 2 and len(name_clean.split()) <= 4
        if not name_clean or (not is_plausible and not entity_extractor.is_valid_person_name(name_clean)):
            resp = "Please enter your updated full name."
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": "PATIENT_PROFILE",
                "response": resp,
                "interactive_buttons": [language_service.get_translated_button("btn_back_profile", current_lang)]
            }

        n_parts = name_clean.split(None, 1)
        first_name = n_parts[0].capitalize()
        last_name = n_parts[1].title() if len(n_parts) > 1 else ""

        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("UPDATE patients SET first_name = %s, last_name = %s, updated_at = NOW() WHERE id = %s;", (first_name, last_name, pat_id))
            conn.commit()
        finally:
            cur.close()
            conn.close()

        log_agent_action(conversation_code, "PATIENT_PROFILE_NAME_UPDATED", {"patient_id": pat_id, "first_name": first_name, "last_name": last_name})

        # Re-fetch ground truth from PostgreSQL
        conn_read = db_config.get_db_connection()
        cur_read = conn_read.cursor()
        try:
            cur_read.execute("SELECT first_name, last_name FROM patients WHERE id = %s;", (pat_id,))
            r_db = cur_read.fetchone()
            if r_db:
                first_name = r_db[0] or first_name
                last_name = r_db[1] or ""
        finally:
            cur_read.close()
            conn_read.close()

        state["profile_update_stage"] = None
        state["profile_update_field"] = None

        full_name_clean = format_patient_full_name(first_name, last_name)
        state["patient_name"] = full_name_clean
        state.setdefault("entities", {})["patient_name"] = full_name_clean
        state_manager.save_conversation_state(conversation_code, state)

        confirm_msg = f"Your name has been updated successfully to {full_name_clean}.\n\n"

        res_profile = build_patient_profile_response(conversation_code, state, current_lang)
        res_profile["response"] = confirm_msg + res_profile["response"]
        return res_profile

    # 2. Update Date of Birth ONLY
    elif field == "DOB":
        dob_extracted = date_normalizer.parse_and_normalize_date(msg_raw)[0]
        if not dob_extracted:
            is_v, norm_d, _ = date_normalizer.validate_dob(msg_raw, allow_ambiguous=True)
            if is_v:
                dob_extracted = norm_d
        if not dob_extracted:
            resp = "Please enter a valid date of birth (e.g. DD/MM/YYYY or YYYY-MM-DD):"
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": "PATIENT_PROFILE",
                "response": resp,
                "interactive_buttons": [language_service.get_translated_button("btn_back_profile", current_lang)]
            }

        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("UPDATE patients SET date_of_birth = %s, updated_at = NOW() WHERE id = %s;", (dob_extracted, pat_id))
            conn.commit()
        finally:
            cur.close()
            conn.close()

        log_agent_action(conversation_code, "PATIENT_PROFILE_DOB_UPDATED", {"patient_id": pat_id, "date_of_birth": dob_extracted})

        state["profile_update_stage"] = None
        state["profile_update_field"] = None

        confirm_msg = "Your date of birth has been updated successfully.\n\n"
        res_profile = build_patient_profile_response(conversation_code, state, current_lang)
        res_profile["response"] = confirm_msg + res_profile["response"]
        return res_profile

    # 3. Update Gender ONLY
    elif field == "GENDER":
        g_val = None
        if btn_id == "btn_g_male" or msg_lwr in ["male", "man", "boy", "ஆண்", "पुरुष", "పురుషుడు", "പുരുഷൻ", "ಪುರುಷ", "مرد"]:
            g_val = "Male"
        elif btn_id == "btn_g_female" or msg_lwr in ["female", "woman", "girl", "பெண்", "महिला", "స్త్రీ", "സ്ത്രീ", "ಮಹಿಳೆ", "عورت"]:
            g_val = "Female"
        elif btn_id == "btn_g_other" or msg_lwr in ["other", "transgender", "மற்றவை", "अन्य", "ఇతర", "മറ്റുള്ളവ", "دیگر"]:
            g_val = "Other"

        if not g_val:
            resp = "Please select your gender:"
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": "PATIENT_PROFILE",
                "response": resp,
                "interactive_buttons": [
                    language_service.get_translated_button("btn_g_male", current_lang),
                    language_service.get_translated_button("btn_g_female", current_lang),
                    language_service.get_translated_button("btn_g_other", current_lang),
                    language_service.get_translated_button("btn_back_profile", current_lang)
                ]
            }

        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("UPDATE patients SET gender = %s, updated_at = NOW() WHERE id = %s;", (g_val, pat_id))
            conn.commit()
        finally:
            cur.close()
            conn.close()

        log_agent_action(conversation_code, "PATIENT_PROFILE_GENDER_UPDATED", {"patient_id": pat_id, "gender": g_val})

        state["profile_update_stage"] = None
        state["profile_update_field"] = None

        confirm_msg = "Your gender has been updated successfully.\n\n"
        res_profile = build_patient_profile_response(conversation_code, state, current_lang)
        res_profile["response"] = confirm_msg + res_profile["response"]
        return res_profile

    # 4. Update Phone Number ONLY
    elif field == "PHONE":
        norm_phone = normalize_phone(msg_raw)
        if not norm_phone or len(norm_phone) < 10:
            resp = "Please enter a valid 10-digit phone number:"
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": "PATIENT_PROFILE",
                "response": resp,
                "interactive_buttons": [language_service.get_translated_button("btn_back_profile", current_lang)]
            }

        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            if not sender_owns_patient(cur, conversation_code, pat_id):
                state["profile_update_stage"] = None
                state["profile_update_field"] = None
                return {
                    "success": False,
                    "conversation_id": conversation_code,
                    "language": current_lang,
                    "intent": "PATIENT_PROFILE",
                    "response": "No active patient profile was found to update.",
                    "interactive_buttons": [language_service.get_translated_button("btn_main_menu", current_lang)]
                }
            # The typed number is only a contact phone. An empty WhatsApp number gets the sender's verified
            # one, so replacing the phone does not cut the sender off from their own record.
            cur.execute("""
                UPDATE patients
                SET phone = %s, whatsapp_number = COALESCE(NULLIF(whatsapp_number, ''), %s), updated_at = NOW()
                WHERE id = %s;
            """, (norm_phone, verified_sender_phone(cur, conversation_code), pat_id))
            conn.commit()
            cache_service.invalidate_cache("pat_phone_")
            cache_service.invalidate_cache(f"pat_phone_{norm_phone}")
        finally:
            cur.close()
            conn.close()

        log_agent_action(conversation_code, "PATIENT_PROFILE_PHONE_UPDATED", {"patient_id": pat_id, "phone": norm_phone})

        state["profile_update_stage"] = None
        state["profile_update_field"] = None

        confirm_msg = "Your phone number has been updated successfully.\n\n"
        res_profile = build_patient_profile_response(conversation_code, state, current_lang)
        res_profile["response"] = confirm_msg + res_profile["response"]
        return res_profile

def is_appointment_already_paid(state: dict, appointment_id_val=None, booking_id_val=None):
    """
    Idempotency check: Determines if a specific appointment has already been paid (payment_status = 'SUCCESS').
    Returns (is_paid: bool, booking_id: str, payment_reference: str)
    """
    if state.get("is_balance_payment") or state.get("modifying_booking_id"):
        return False, None, None

    target_booking_id = booking_id_val or appointment_id_val
    if not target_booking_id:
        c_stage = state.get("conversation_state")
        if c_stage in ["BOOKING_REASON_REQUIRED", "AWAITING_SYMPTOM", "CONFIRMATION_PENDING", "PAYMENT_METHOD_REQUIRED", "MOCK_PAYMENT_PROMPT"]:
            return False, None, None
        target_booking_id = state.get("booking_id") or state.get("entities", {}).get("booking_id") or state.get("appointment_id") or state.get("entities", {}).get("appointment_id")

    if not target_booking_id:
        return False, None, None

    target_booking_str = str(target_booking_id).strip()
    if not target_booking_str:
        return False, None, None

    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT p.payment_reference, p.payment_status, COALESCE(a.booking_id, CAST(p.appointment_id AS VARCHAR))
            FROM payments p
            JOIN appointments a ON p.appointment_id = a.id
            WHERE (a.booking_id = %s OR CAST(a.id AS VARCHAR) = %s)
              AND p.payment_status = 'SUCCESS'
            LIMIT 1;
        """, (target_booking_str, target_booking_str))
        row = cur.fetchone()
        if row:
            return True, row[2] or target_booking_str, row[0]
    except Exception as e:
        print(f"[CHECK_PAID_ERR] Error checking duplicate payment: {e}")
    finally:
        cur.close()
        conn.close()

    return False, None, None


def get_appointment_paid_amount(booking_id: str = None, appt_db_id: int = None, state: dict = None) -> float:
    """
    Net amount actually paid for an appointment (payments received minus refunds).
    Delegates to services.appointment_payments, the single source of truth.
    """
    if not booking_id and not appt_db_id and state:
        booking_id = state.get("modifying_booking_id") or state.get("booking_id") or state.get("selected_booking_id")
    if not appt_db_id and booking_id:
        appt_db_id = appointment_payments.resolve_appointment_db_id(booking_id)
    return float(appointment_payments.get_appointment_amount_paid(appt_db_id))


def calculate_appointment_balance(booking_id: str = None, doctor_id: int = None, state: dict = None) -> tuple:
    """
    Fee difference when an appointment moves to `doctor_id`:
    new_total_fee = consultation fee of the new doctor
    amount_already_paid = net amount paid for THIS appointment (single source of truth)
    balance_due = additional amount to collect (0 when the new fee is not higher)

    Returns tuple (new_total_fee: float, amount_already_paid: float, balance_due: float)
    """
    if not doctor_id and state:
        doctor_id = state.get("pending_modified_doctor_id") or state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")

    doc_info = resolve_doctor_details(doctor_id) if doctor_id else None
    if doc_info and doc_info.get("consultation_fee"):
        new_total_fee = doc_info["consultation_fee"]
    else:
        new_total_fee = 800.0

    target_b_id = booking_id or (state.get("modifying_booking_id") if state else None)
    amount_already_paid = 0.0
    if target_b_id:
        amount_already_paid = get_appointment_paid_amount(booking_id=target_b_id, state=state)
    elif state and state.get("original_paid_amount") is not None:
        amount_already_paid = state.get("original_paid_amount") or 0.0

    settlement = appointment_payments.compute_reschedule_settlement(amount_already_paid, new_total_fee)
    return float(settlement["new_fee"]), float(settlement["amount_paid"]), float(settlement["additional_due"])


def get_or_create_patient_bill(patient_id: int, bill_number: str = "INV-2026-8841", default_amount: float = 4850.0) -> tuple:
    """
    Ensures a bill record exists for the given patient or bill_number.
    Returns tuple (bill_id: int, bill_number: str, patient_amount: float, bill_status: str).
    """
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT bill_id, bill_number, patient_amount, net_amount, bill_status
            FROM bills
            WHERE bill_number = %s OR (patient_id = %s AND patient_id IS NOT NULL)
            ORDER BY CASE WHEN bill_number = %s THEN 0 ELSE 1 END, bill_id DESC
            LIMIT 1;
        """, (bill_number, patient_id, bill_number))
        row = cur.fetchone()
        if row:
            b_id, b_num, p_amt, n_amt, b_stat = row
            amt = float(p_amt if p_amt is not None else (n_amt or default_amount))
            return b_id, b_num or bill_number, amt, b_stat or "Unpaid"
        else:
            p_id_val = patient_id if patient_id else None
            cur.execute("""
                INSERT INTO bills (bill_number, patient_id, visit_id, bill_date, gross_amount, discount_amount, tax_amount, net_amount, insurance_amount, patient_amount, bill_status)
                VALUES (%s, %s, (SELECT visit_id FROM patient_visits WHERE patient_id = %s LIMIT 1), CURRENT_DATE, %s, 0.0, 0.0, %s, 0.0, %s, 'Unpaid')
                RETURNING bill_id, bill_number, patient_amount, bill_status;
            """, (bill_number, p_id_val, p_id_val, default_amount, default_amount, default_amount))
            inserted = cur.fetchone()
            conn.commit()
            return inserted[0], inserted[1], float(inserted[2]), inserted[3]
    except Exception as e:
        print(f"[GET_OR_CREATE_BILL_ERR] {e}")
        conn.rollback()
        return 1, bill_number, default_amount, "Unpaid"
    finally:
        cur.close()
        conn.close()


def calculate_bill_payments(bill_id: int, patient_id: int = None) -> float:
    """
    Net valid payments for a hospital bill (payments received minus refunds).
    Delegates to services.appointment_payments, the single source of truth.
    """
    if not bill_id:
        return 0.0
    return float(appointment_payments.get_bill_amount_paid(bill_id))


def handle_feedback_workflow(
    conversation_code: str,
    state: dict,
    message_text: str,
    current_lang: str,
    btn_id: Optional[str] = None,
    metadata: Optional[dict] = None
) -> dict:
    """
    Dedicated handler for the Feedback Agent workflow (AG-05).
    Maintains independent workflow state and handles text/voice feedback,
    sentiment analysis, rating extraction, and DB persistence.
    """
    msg_clean = (message_text or "").strip()
    msg_lwr = msg_clean.lower()
    wa_msg_id = (metadata or {}).get("whatsapp_message_id") if isinstance(metadata, dict) else None
    msg_type = (metadata or {}).get("message_type") or "TEXT"
    patient_id = state.get("selected_patient_id") or state.get("patient_id")

    # Emergency safety check first
    if msg_clean and feedback_agent.check_emergency_feedback(msg_clean):
        state["active_workflow"] = None
        state["pending_intent"] = None
        state["feedback_stage"] = None
        state["feedback_rating"] = None
        state["pending_feedback_text"] = None
        state["pending_feedback_source"] = None
        state["intent"] = "EMERGENCY"
        state_manager.save_conversation_state(conversation_code, state)
        resp = (
            "🚨 *Emergency Assistance*\n\n"
            "If this is an emergency, please seek immediate medical care.\n\n"
            "🚨 *Emergency Helpline:* 044 6666 9999\n"
            "📞 *General Enquiries:* 044 6666 9910\n"
            "📍 *Address:* #46D, Jawaharlal Nehru Road, 200 Feet Ring Road, Chennai – 600 099\n\n"
            "⚠️ *Important Safety Notice:*\n"
            "If this is a medical emergency, contact local emergency services (108 / 112) or go to the nearest Emergency Department."
        )
        buttons = [
            language_service.get_translated_button("btn_talk_staff_exec", current_lang),
            language_service.get_translated_button("btn_main_menu", current_lang)
        ]
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "EMERGENCY", state)
        return {"response": resp, "intent": "EMERGENCY", "language": current_lang, "interactive_buttons": buttons}

    current_stage = state.get("feedback_stage")

    # Handle Skip button / Skip command
    if btn_id == "btn_skip_feedback" or msg_lwr in ["skip", "dharir", "தவிர்"]:
        pending_text = state.get("pending_feedback_text")
        existing_rating = state.get("feedback_rating")
        pending_source = state.get("pending_feedback_source") or ("WHATSAPP_VOICE" if msg_type == "VOICE" else "WHATSAPP_TEXT")
        
        if pending_text or existing_rating is not None:
            text_to_save = pending_text or "Patient submitted rating."
            feedback_agent.store_patient_feedback(
                conversation_code=conversation_code,
                original_feedback=text_to_save,
                explicit_rating=existing_rating,
                source=pending_source,
                whatsapp_message_id=wa_msg_id,
                patient_id=patient_id
            )
            resp = "💬 *Thank you for your feedback!*\n\nYour feedback has been recorded."
        else:
            resp = "Thank you! You can share your feedback with us anytime."

        state["active_workflow"] = None
        state["pending_intent"] = None
        state["feedback_stage"] = None
        state["feedback_rating"] = None
        state["pending_feedback_text"] = None
        state["pending_feedback_source"] = None
        state_manager.save_conversation_state(conversation_code, state)
        buttons = [language_service.get_translated_button("btn_main_menu", current_lang)]
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "FEEDBACK", state)
        return {"response": resp, "intent": "FEEDBACK", "language": current_lang, "interactive_buttons": buttons}

    # Handle [Write Feedback] button
    if btn_id == "btn_write_feedback":
        state["active_workflow"] = "FEEDBACK"
        state["pending_intent"] = "FEEDBACK"
        state["feedback_stage"] = "FEEDBACK_TEXT"
        state_manager.save_conversation_state(conversation_code, state)
        resp = (
            "✍️ *Write Feedback*\n\n"
            "Please type your feedback about your experience at Hospital:"
        )
        buttons = [
            language_service.get_translated_button("btn_skip_feedback", current_lang),
            language_service.get_translated_button("btn_main_menu", current_lang)
        ]
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "FEEDBACK", state)
        return {"response": resp, "intent": "FEEDBACK", "language": current_lang, "interactive_buttons": buttons}

    # Handle [Voice Feedback] button
    if btn_id == "btn_voice_feedback":
        state["active_workflow"] = "FEEDBACK"
        state["pending_intent"] = "FEEDBACK"
        state["feedback_stage"] = "AWAITING_VOICE"
        state_manager.save_conversation_state(conversation_code, state)
        resp = (
            "🎤 *Voice Feedback*\n\n"
            "Please send a voice message with your feedback. Our system will transcribe and analyze your comments automatically."
        )
        buttons = [
            language_service.get_translated_button("btn_write_feedback", current_lang),
            language_service.get_translated_button("btn_skip_feedback", current_lang),
            language_service.get_translated_button("btn_main_menu", current_lang)
        ]
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "FEEDBACK", state)
        return {"response": resp, "intent": "FEEDBACK", "language": current_lang, "interactive_buttons": buttons}

    # Entrance into Feedback flow (via button tap or intent detection)
    if btn_id in ("btn_feedback", "btn_cat_feedback") or current_stage is None:
        state["active_workflow"] = "FEEDBACK"
        state["pending_intent"] = "FEEDBACK"
        state["feedback_stage"] = "AWAITING_TEXT_OR_VOICE"
        state["intent"] = "FEEDBACK"
        state["feedback_rating"] = None
        state["pending_feedback_text"] = None
        state["pending_feedback_source"] = None
        state_manager.save_conversation_state(conversation_code, state)

        resp = (
            "🗣️ *Patient Feedback*\n\n"
            "We value your feedback. Please tell us about your experience at Hospital.\n\n"
            "You can share your feedback by text or voice message."
        )
        if current_lang == "TAMIL":
            resp = "🗣️ *நோயாளி கருத்து*\n\nஉங்கள் கருத்து எமக்கு மிக முக்கியம். மெரிடியன் மருத்துவமனை அனுபவத்தைப் பற்றி பகிரவும்.\n\nஎழுத்து அல்லது குரல் செய்தி மூலம் உங்கள் கருத்தைப் பகிரலாம்."
        elif current_lang == "HINDI":
            resp = "🗣️ *रोगी प्रतिक्रिया*\n\nहम आपकी प्रतिक्रिया की सराहना करते हैं। कृपया मेरिडियन अस्पताल में अपने अनुभव के बारे में बताएं।\n\nआप पाठ या वॉयस संदेश द्वारा अपनी प्रतिक्रिया साझा कर सकते हैं।"

        buttons = [
            language_service.get_translated_button("btn_write_feedback", current_lang),
            language_service.get_translated_button("btn_voice_feedback", current_lang),
            language_service.get_translated_button("btn_skip_feedback", current_lang)
        ]
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "FEEDBACK", state)
        return {"response": resp, "intent": "FEEDBACK", "language": current_lang, "interactive_buttons": buttons}

    # Extract rating if provided
    ext_rating = feedback_agent.extract_rating_from_text(msg_clean)
    if btn_id and btn_id.startswith("btn_rating_"):
        try:
            ext_rating = int(btn_id.replace("btn_rating_", ""))
        except ValueError:
            pass

    # If stage is FEEDBACK_RATING or AWAITING_RATING and user provides rating
    if current_stage in ("FEEDBACK_RATING", "AWAITING_RATING"):
        if ext_rating is not None:
            pending_text = state.get("pending_feedback_text") or "Patient provided rating."
            source = state.get("pending_feedback_source") or ("WHATSAPP_VOICE" if msg_type == "VOICE" else "WHATSAPP_TEXT")

            analysis = feedback_agent.analyze_patient_feedback(pending_text, explicit_rating=ext_rating, language=current_lang)

            feedback_agent.store_patient_feedback(
                conversation_code=conversation_code,
                original_feedback=pending_text,
                explicit_rating=ext_rating,
                source=source,
                whatsapp_message_id=wa_msg_id,
                patient_id=patient_id,
                analysis_override=analysis
            )

            state["active_workflow"] = None
            state["pending_intent"] = None
            state["feedback_stage"] = None
            state["feedback_rating"] = None
            state["pending_feedback_text"] = None
            state["pending_feedback_source"] = None
            state_manager.save_conversation_state(conversation_code, state)

            resp = (
                "💬 *Thank you for your feedback!*\n\n"
                "We have received your feedback regarding Hospital. "
                "Our Quality and Patient Relations team will review your comments to continuously improve our care."
            )
            if current_lang == "TAMIL":
                resp = "💬 *உங்கள் கருத்துக்களுக்கு நன்றி!*\n\nமெரிடியன் மருத்துவமனை பற்றிய உங்கள் கருத்து பதிவு செய்யப்பட்டுள்ளது. எங்கள் பராமரிப்பு குழு உங்கள் கருத்துக்களை மதிப்பாய்வு செய்யும்."
            elif current_lang == "HINDI":
                resp = "💬 *आपकी प्रतिक्रिया के लिए धन्यवाद!*\n\nहमने आपकी प्रतिक्रिया दर्ज कर ली है। हमारी टीम आपके सुझावों की समीक्षा करेगी।"

            buttons = [language_service.get_translated_button("btn_main_menu", current_lang)]
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "FEEDBACK", state)
            return {"response": resp, "intent": "FEEDBACK", "language": current_lang, "interactive_buttons": buttons}

    # Text feedback or voice transcript received
    if msg_clean and not btn_id:
        existing_rating = ext_rating or state.get("feedback_rating")
        source = "WHATSAPP_VOICE" if msg_type == "VOICE" else "WHATSAPP_TEXT"

        # If explicit rating is already included in text or state, process single DB submission immediately
        if existing_rating is not None:
            analysis = feedback_agent.analyze_patient_feedback(msg_clean, explicit_rating=existing_rating, language=current_lang)
            feedback_agent.store_patient_feedback(
                conversation_code=conversation_code,
                original_feedback=msg_clean,
                explicit_rating=existing_rating,
                source=source,
                whatsapp_message_id=wa_msg_id,
                patient_id=patient_id,
                analysis_override=analysis
            )

            state["active_workflow"] = None
            state["pending_intent"] = None
            state["feedback_stage"] = None
            state["feedback_rating"] = None
            state["pending_feedback_text"] = None
            state["pending_feedback_source"] = None
            state_manager.save_conversation_state(conversation_code, state)

            resp = (
                "💬 *Thank you for your feedback!*\n\n"
                "We have received your feedback regarding Hospital. "
                "Our Quality and Patient Relations team will review your comments to continuously improve our care."
            )
            buttons = [language_service.get_translated_button("btn_main_menu", current_lang)]
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "FEEDBACK", state)
            return {"response": resp, "intent": "FEEDBACK", "language": current_lang, "interactive_buttons": buttons}

        # Otherwise, save pending text/source and move state to FEEDBACK_RATING (Step 4)
        state["pending_feedback_text"] = msg_clean
        state["pending_feedback_source"] = source
        state["active_workflow"] = "FEEDBACK"
        state["pending_intent"] = "FEEDBACK"
        state["feedback_stage"] = "FEEDBACK_RATING"
        state_manager.save_conversation_state(conversation_code, state)

        resp = (
            "⭐ *How would you rate your overall experience at Hospital?*\n\n"
            "Please select a rating from 1 to 10."
        )
        if current_lang == "TAMIL":
            resp = "⭐ *மெரிடியன் மருத்துவமனையில் உங்கள் ஒட்டுமொத்த அனுபவத்தை எவ்வாறு மதிப்பிடுவீர்கள்?*\n\nதயவுசெய்து 1 முதல் 10 வரை மதிப்பீட்டைத் தேர்ந்தெடுக்கவும்."
        elif current_lang == "HINDI":
            resp = "⭐ *आप मेरिडियन अस्पताल में अपने समग्र अनुभव को कैसे आंकेंगे?*\n\nकृपया 1 से 10 तक रेटिंग चुनें।"

        buttons = [{"id": f"btn_rating_{i}", "title": f"⭐ {i}"} for i in range(1, 11)]
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "FEEDBACK", state)
        return {"response": resp, "intent": "FEEDBACK", "language": current_lang, "interactive_buttons": buttons}

    # Fallback
    resp = "Please tell us about your experience or select an option below:"
    buttons = [
        language_service.get_translated_button("btn_write_feedback", current_lang),
        language_service.get_translated_button("btn_voice_feedback", current_lang),
        language_service.get_translated_button("btn_main_menu", current_lang)
    ]
    return {"response": resp, "intent": "FEEDBACK", "language": current_lang, "interactive_buttons": buttons}


# ─── Razorpay checkout (PAYMENT_MODE=razorpay) ────────────────────────────────
# These handlers only create, resend or cancel a payment link and read payment status.
# They never book an appointment or mark a payment SUCCESS: that happens only after a
# verified Razorpay webhook. In mock mode none of them run.

RAZORPAY_LINK_WORDING = "Your slot is not confirmed until payment is received. We'll message you here once it is."
RAZORPAY_STATUS_BUTTON = {"id": "btn_pay_status", "title": "Check status"}
RAZORPAY_CANCEL_BUTTON = {"id": "btn_pay_cancel", "title": "Cancel"}


RAZORPAY_DESK_ONLY_TEXT = "Online payment for this is coming soon. Please pay at the hospital desk."


def payment_prompt_wording(link_available: bool) -> tuple:
    """(title, closing note) of the prompt shown after a payment method is picked.
    link_available: False for bills and reschedule balances, which have no payment link yet."""
    if not payment_gateway_service.is_razorpay_enabled():
        return "Mock Payment", "This is a demo payment for the Hospital Patient Desk.\nNo real payment will be processed."
    if link_available:
        return "Payment", "Tap Pay to continue. You'll get a secure payment link next."
    return "Payment", RAZORPAY_DESK_ONLY_TEXT


def _razorpay_reply(conversation_code: str, state: dict, current_lang: str, resp: str, buttons: list, intent: str = "BOOK_APPOINTMENT") -> dict:
    """Saves the state, logs the reply and returns it in the usual shape."""
    state["interactive_buttons"] = buttons
    state_manager.save_conversation_state(conversation_code, state)
    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, intent, state)
    return {"response": resp, "intent": intent, "language": current_lang, "interactive_buttons": buttons}


def _razorpay_link_failed_reply(conversation_code: str, state: dict, current_lang: str) -> dict:
    return _razorpay_reply(
        conversation_code, state, current_lang,
        "We couldn't create a payment link right now. Your slot is not booked yet.",
        [{"id": "btn_pay_exec", "title": "Try again"}, dict(RAZORPAY_CANCEL_BUTTON)]
    )


RAZORPAY_PAID_CONFIRMING_TEXT = (
    "We've received your payment and are confirming your appointment. "
    "We'll message you here once it's confirmed."
)


def _razorpay_paid_waiting_reply(conversation_code: str, state: dict, current_lang: str) -> dict:
    """Razorpay has the money, but the booking has not been completed on our side."""
    return _razorpay_reply(
        conversation_code, state, current_lang,
        RAZORPAY_PAID_CONFIRMING_TEXT,
        [dict(RAZORPAY_STATUS_BUTTON)]
    )


RAZORPAY_PAID_STATUSES = ("SUCCESS", "PARTIALLY_REFUNDED", "REFUND_PENDING", "REFUNDED")
RAZORPAY_REFUND_TEXTS = {
    "REFUND_PENDING": "A full refund has been started. We'll message you here once it is processed.",
    "REFUNDED": "Your payment has been refunded in full. Your bank may take a few working days to show it."
}


def refund_heading(pending: bool) -> str:
    """How a chat reply names a refund: simulated, done, or on its way through Razorpay."""
    if not payment_gateway_service.is_razorpay_enabled():
        return "Mock Refund Processed"
    return "Refund Started" if pending else "Refund Processed"


def _razorpay_booking_failed_reply(conversation_code: str, state: dict, current_lang: str, row: dict) -> dict:
    """Paid, but the appointment could not be booked (payments.booking_status = FAILED)."""
    refund_text = RAZORPAY_REFUND_TEXTS.get(str(row.get("payment_status") or "").upper(),
                                            "The hospital will contact you to arrange a refund.")
    return _razorpay_reply(
        conversation_code, state, current_lang,
        "We received your payment, but the slot you chose is no longer available, so your appointment "
        f"could not be booked. {refund_text}",
        [{"id": "btn_book_appt", "title": "Book Appointment"}, language_service.get_translated_button("btn_main_menu", current_lang)]
    )


def _to_24h_time(time_value) -> str:
    """'10:30 AM' / '10:30:00' -> '10:30'. Unrecognised values are returned unchanged."""
    text = str(time_value or "").strip()
    for fmt in ("%I:%M %p", "%I:%M%p", "%H:%M:%S", "%H:%M"):
        try:
            return datetime.datetime.strptime(text.upper(), fmt).strftime("%H:%M")
        except ValueError:
            continue
    return text


def _build_checkout_context(conversation_code: str, state: dict, doc_id, doc_info: dict) -> dict:
    """Booking details the webhook needs to book after payment. Stored in payments only."""
    entities = state.get("entities") or {}
    app_for = entities.get("appointment_for") or state.get("booking_for")
    dep_name = state.get("dependent_name") or entities.get("patient_name_override")
    is_dependent = bool(dep_name and (app_for in ["CHILD", "FAMILY_MEMBER"] or state.get("dependent_name") is not None))
    dependent = None
    if is_dependent:
        dependent = {
            "patient_id": state.get("dependent_patient_id"),
            "name": dep_name,
            "date_of_birth": entities.get("date_of_birth") or state.get("dependent_dob"),
            "gender": entities.get("gender") or state.get("dependent_gender"),
            "email": entities.get("email"),
            "relationship": entities.get("relationship") or state.get("patient_relationship") or "CHILD"
        }
    return {
        "type": "NEW_APPOINTMENT",
        "conversation_code": conversation_code,
        "language": state.get("language") or "ENGLISH",
        "patient_id": state.get("patient_id") or state.get("selected_patient_id"),
        "dependent": dependent,
        "doctor_id": int(doc_id) if doc_id else None,
        "department_id": entities.get("department_id") or doc_info.get("department_id"),
        "appointment_date": str(entities.get("appointment_date") or ""),
        "appointment_time": _to_24h_time(entities.get("appointment_time")),
        "reason": entities.get("reason") or "General Consultation"
    }


def _is_same_booking(saved: Optional[dict], current: dict) -> bool:
    """True unless the row was saved for another patient, doctor, date or time."""
    if not saved:
        return True
    if any(saved.get(k) != current.get(k) for k in ("patient_id", "doctor_id", "appointment_date", "appointment_time")):
        return False
    return (saved.get("dependent") or {}).get("name") == (current.get("dependent") or {}).get("name")


def _razorpay_release_link(payment_id: int) -> str:
    """Cancels the payment's link at Razorpay. Returns 'RELEASED', 'PAID' or 'FAILED'."""
    try:
        payment_gateway_service.cancel_payment_link(payment_id)
        return "RELEASED"
    except payment_gateway_service.PaymentLinkAlreadyPaidError:
        return "PAID"
    except Exception as e:
        print(f"[RAZORPAY_CANCEL_ERR] payment={payment_id} error={type(e).__name__}")
        return "FAILED"


def razorpay_block_cancel(conversation_code: str, state: dict, current_lang: str) -> Optional[dict]:
    """
    Runs before a payment row is marked CANCELLED (Change Payment / Cancel). Cancels the
    row's payment link first. Returns a reply when the row must NOT be cancelled, else None.
    """
    pay_id = state.get("payment_id")
    if not pay_id:
        return None
    try:
        row = payment_gateway_service.get_checkout_payment(pay_id)
    except Exception as e:
        print(f"[RAZORPAY_CANCEL_ERR] payment={pay_id} lookup error={type(e).__name__}")
        outcome = "FAILED"
    else:
        if not row or not row.get("gateway_link_id"):
            return None
        if str(row.get("payment_status") or "").upper() in RAZORPAY_PAID_STATUSES:
            return _razorpay_success_reply(conversation_code, state, current_lang, row)
        outcome = _razorpay_release_link(pay_id)

    if outcome == "RELEASED":
        return None
    if outcome == "PAID":
        return _razorpay_paid_waiting_reply(conversation_code, state, current_lang)
    return _razorpay_reply(
        conversation_code, state, current_lang,
        "We couldn't cancel your payment link right now, so your payment has not been cancelled. Please try again in a moment.",
        [{"id": "btn_pay_cancel", "title": "Try cancel again"}, dict(RAZORPAY_STATUS_BUTTON)]
    )


def razorpay_row_is_locked(payment_id) -> bool:
    """True when a payment row has (or may have) a payment link and so must not be edited."""
    try:
        row = payment_gateway_service.get_checkout_payment(payment_id)
    except Exception as e:
        print(f"[RAZORPAY_LOOKUP_ERR] payment={payment_id} error={type(e).__name__}")
        return True
    return bool(row and row.get("gateway_link_id"))


def _razorpay_success_reply(conversation_code: str, state: dict, current_lang: str, row: dict) -> dict:
    """The normal confirmation text for a payment already marked SUCCESS, or how its refund is going. Read only."""
    appt = fetch_appointment_details_by_booking_id(row["booking_id"]) if row.get("booking_id") else None
    if not appt and str(row.get("booking_status") or "").upper() == "FAILED":
        return _razorpay_booking_failed_reply(conversation_code, state, current_lang, row)
    if str(row.get("payment_status") or "").upper() in RAZORPAY_REFUND_TEXTS:
        return _razorpay_reply(
            conversation_code, state, current_lang,
            RAZORPAY_REFUND_TEXTS[str(row["payment_status"]).upper()],
            [{"id": "btn_book_appt", "title": "Book Appointment"}, language_service.get_translated_button("btn_main_menu", current_lang)]
        )
    if not appt or str(appt.get("status") or "").upper() in ("CANCELLED", "RESCHEDULED"):
        return _razorpay_paid_waiting_reply(conversation_code, state, current_lang)
    resp = language_service.format_booking_success_card({
        "payment_reference": row.get("payment_reference"),
        "transaction_reference": row.get("gateway_payment_id"),
        "patient_name": appt.get("patient_name"),
        "patient_code": row.get("patient_code"),
        "reason": appt.get("patient_reason"),
        "department": appt.get("department_name"),
        "doctor": appt.get("doctor_name"),
        "date": str(appt.get("appointment_date") or ""),
        "time": format_time_12h(str(appt.get("appointment_time") or "")[:5]),
        "booking_id": appt.get("booking_id")
    }, current_lang)
    return _razorpay_reply(conversation_code, state, current_lang, resp, [
        language_service.get_translated_button("btn_my_appts", current_lang),
        language_service.get_translated_button("btn_my_reports", current_lang),
        language_service.get_translated_button("btn_hosp_info", current_lang)
    ])


def handle_razorpay_status(conversation_code: str, state: dict, current_lang: str) -> dict:
    """
    btn_pay_status: reports what our database says. While the payment is PENDING the link is
    also checked at Razorpay (read-only), so a payment whose webhook has not arrived yet is
    acknowledged. Never changes or confirms a payment.
    """
    pay_id = state.get("payment_id")
    try:
        status = payment_gateway_service.get_payment_status(pay_id) if pay_id else {}
        pay_status = str(status.get("payment_status") or "").upper()
        row = payment_gateway_service.get_checkout_payment(pay_id) if pay_status in RAZORPAY_PAID_STATUSES else None
    except payment_gateway_service.PaymentNotFoundError:
        pay_status, row = "", None
    except Exception as e:
        print(f"[RAZORPAY_STATUS_ERR] payment={pay_id} error={type(e).__name__}")
        return _razorpay_reply(
            conversation_code, state, current_lang,
            "We couldn't check your payment right now. Please try again in a moment.",
            [dict(RAZORPAY_STATUS_BUTTON), dict(RAZORPAY_CANCEL_BUTTON)]
        )

    if row:
        return _razorpay_success_reply(conversation_code, state, current_lang, row)
    if pay_status == "PENDING":
        if status.get("gateway_link_id") and payment_gateway_service.fetch_payment_link_status(pay_id) == "paid":
            return _razorpay_paid_waiting_reply(conversation_code, state, current_lang)
        return _razorpay_reply(
            conversation_code, state, current_lang,
            "We haven't received your payment yet. Once it's done, you'll get a confirmation here.",
            [{"id": "btn_pay_exec", "title": "Pay now"}, dict(RAZORPAY_STATUS_BUTTON), dict(RAZORPAY_CANCEL_BUTTON)]
        )
    return _razorpay_reply(
        conversation_code, state, current_lang,
        "There is no payment in progress.",
        [{"id": "btn_book_appt", "title": "Book Appointment"}, language_service.get_translated_button("btn_main_menu", current_lang)]
    )


def handle_razorpay_pay(conversation_code: str, state: dict, current_lang: str, btn_id: str) -> dict:
    """
    btn_pay_exec / btn_pay_desk in razorpay mode. For a new appointment: saves the booking
    details on the PENDING payment, creates (or reuses) its payment link and returns it.
    The slot is not held and nothing is booked here.
    """
    # Hospital bills and reschedule balances cannot be paid online yet. The context is kept
    # so that pressing Pay again cannot be mistaken for a new appointment.
    is_bill = state.get("payment_context") == "BILL_PAYMENT"
    if is_bill or state.get("is_balance_payment") or state.get("modifying_booking_id"):
        return _razorpay_reply(
            conversation_code, state, current_lang,
            RAZORPAY_DESK_ONLY_TEXT,
            [language_service.get_translated_button("btn_main_menu", current_lang)],
            intent="BILLING_AND_PAYMENTS" if is_bill else "RESCHEDULE_APPOINTMENT"
        )

    if btn_id == "btn_pay_desk":
        # The mock flow books immediately here; without a payment nothing may be booked.
        return _razorpay_reply(
            conversation_code, state, current_lang,
            "Pay at the hospital desk is not available for WhatsApp bookings right now. Your slot is not booked yet. Please pay online to book it.",
            [{"id": "btn_pay_exec", "title": "Pay now"}, dict(RAZORPAY_CANCEL_BUTTON)]
        )

    pay_id = state.get("payment_id")
    try:
        row = payment_gateway_service.get_checkout_payment(pay_id) if pay_id else None
    except Exception as e:
        print(f"[RAZORPAY_LINK_ERR] payment={pay_id} lookup error={type(e).__name__}")
        return _razorpay_link_failed_reply(conversation_code, state, current_lang)
    row_status = str((row or {}).get("payment_status") or "").upper()
    if row_status == "SUCCESS" and row.get("gateway_link_id"):
        return _razorpay_success_reply(conversation_code, state, current_lang, row)

    entities = state.setdefault("entities", {})
    doc_id = state.get("selected_doctor_id") or entities.get("doctor_id")
    doc_info = resolve_doctor_details(int(doc_id)) if doc_id else {}
    context = _build_checkout_context(conversation_code, state, doc_id, doc_info)
    if not all(context[k] for k in ("patient_id", "doctor_id", "appointment_date", "appointment_time")):
        return _razorpay_reply(
            conversation_code, state, current_lang,
            "Some booking details are missing, so we can't take a payment yet. Please book your appointment again.",
            [{"id": "btn_book_appt", "title": "Book Appointment"}, language_service.get_translated_button("btn_main_menu", current_lang)]
        )
    appt_date, appt_time = context["appointment_date"], context["appointment_time"]
    has_open_link = bool(row_status == "PENDING" and row.get("gateway_link_id"))

    # The slot is not held, so check it on every press.
    res_slots = tool_registry.tool_get_available_slots(conversation_code, context["doctor_id"], appt_date)
    if not res_slots.get("success"):
        return _razorpay_link_failed_reply(conversation_code, state, current_lang)
    avail = res_slots.get("slots") or []
    if appt_time not in avail:
        prefix = f"Sorry, *{format_time_12h(appt_time)}* is no longer available on *{appt_date}*.\n\n"
        if has_open_link:
            # The patient must not pay for a slot that is gone.
            outcome = _razorpay_release_link(pay_id)
            if outcome == "PAID":
                return _razorpay_paid_waiting_reply(conversation_code, state, current_lang)
            if outcome == "RELEASED":
                try:
                    payment_gateway_service.mark_payment_cancelled(pay_id)
                except Exception as e:
                    print(f"[RAZORPAY_CANCEL_ERR] payment={pay_id} update error={type(e).__name__}")
            else:
                prefix += "Please don't use the earlier payment link.\n\n"
        state["payment_id"] = None
        state["payment_reference"] = None
        entities["appointment_time"] = None
        if avail:
            res_p = build_verified_slot_selection_response(conversation_code, state, context["doctor_id"], doc_info, appt_date, avail, current_lang=current_lang)
        else:
            res_p = build_verified_date_selection_response(conversation_code, state, context["doctor_id"], doc_info, failed_date=appt_date, current_lang=current_lang)
        res_p["response"] = prefix + res_p["response"]
        return res_p

    # A link belongs to one booking: when the details changed, close the old link first.
    needs_new_row = row_status != "PENDING" or bool(row.get("bill_id") or row.get("appointment_id"))
    if has_open_link and not needs_new_row and not _is_same_booking(row.get("checkout_context"), context):
        outcome = _razorpay_release_link(pay_id)
        if outcome == "PAID":
            return _razorpay_paid_waiting_reply(conversation_code, state, current_lang)
        if outcome == "FAILED":
            return _razorpay_link_failed_reply(conversation_code, state, current_lang)
        needs_new_row = True
        try:
            payment_gateway_service.mark_payment_cancelled(pay_id)
        except Exception as e:
            print(f"[RAZORPAY_CANCEL_ERR] payment={pay_id} update error={type(e).__name__}")

    def start_new_payment():
        created = payment_gateway_service.create_pending_payment(
            patient_id=state.get("selected_patient_id") or state.get("dependent_patient_id") or context["patient_id"],
            amount=doc_info.get("consultation_fee") or 800,
            payment_method=state.get("payment_method") or "UPI",
            checkout_context=context
        )
        state["payment_id"] = created["payment_id"]
        state["payment_reference"] = created["payment_reference"]
        return created["payment_id"]

    expired_notice = ""
    try:
        if needs_new_row:
            pay_id = start_new_payment()
        else:
            payment_gateway_service.save_checkout_context(pay_id, context)
        try:
            link = payment_gateway_service.create_payment_link_for_payment(pay_id)
        except payment_gateway_service.PaymentLinkExpiredError:
            payment_gateway_service.mark_link_expired(pay_id)
            pay_id = start_new_payment()
            expired_notice = "Your previous payment link has expired, so here is a new one.\n\n"
            link = payment_gateway_service.create_payment_link_for_payment(pay_id)
    except Exception as e:
        print(f"[RAZORPAY_LINK_ERR] payment={pay_id} error={type(e).__name__}")
        return _razorpay_link_failed_reply(conversation_code, state, current_lang)

    rupees, paise = divmod(link["amount_paise"], 100)
    amount_str = f"{rupees}.{paise:02d}" if paise else str(rupees)
    state["payment_status"] = "PENDING"
    state["payment_amount"] = link["amount_paise"] / 100
    state["conversation_state"] = "AWAITING_PAYMENT"
    resp = (
        f"{expired_notice}"
        f"💳 *Payment for your appointment*\n\n"
        f"Doctor: {doc_info.get('name', 'Doctor')}\n"
        f"Date: {appt_date}\n"
        f"Time: {format_time_12h(appt_time)}\n"
        f"Amount: ₹{amount_str}\n\n"
        f"{RAZORPAY_LINK_WORDING}"
    )
    follow_up_buttons = [dict(RAZORPAY_STATUS_BUTTON), dict(RAZORPAY_CANCEL_BUTTON)]
    reply = _razorpay_reply(conversation_code, state, current_lang, resp, follow_up_buttons)
    reply["payment_link"] = {
        "url": link["gateway_link_url"],
        "display_text": f"Pay Rs {amount_str}"[:20],
        "body": resp,
        "follow_up": {"text": "After paying, you can check the status here, or cancel.", "buttons": follow_up_buttons}
    }
    return reply


def process_agent_message(conversation_code: str, patient_code: str, message_text: str, language_override: str = None, interactive_id: str = None, metadata: Optional[dict] = None) -> dict:
    """
    Core NLP Orchestration:
    1. Loads or initializes state.
    2. Runs medical safety checks.
    3. Handles language preferences.
    4. Detects intent and extracts entities.
    5. Dispatches tools or queries missing slots.
    6. Logs the conversational steps and returns the response payload.
    """
    # 1. Load conversation state
    state = state_manager.get_conversation_state(conversation_code)

    # Structured interactive button tap handler (Fix 3)
    if interactive_id:
        if interactive_id.startswith("PATIENT_PROFILE_SELECT:"):
            pid_val = interactive_id.split("PATIENT_PROFILE_SELECT:")[1].strip()
            btn_id = f"btn_select_pat_{pid_val}"
        else:
            btn_id = interactive_id
    elif message_text and message_text.strip().startswith("PATIENT_PROFILE_SELECT:"):
        pid_val = message_text.strip().split("PATIENT_PROFILE_SELECT:")[1].strip()
        btn_id = f"btn_select_pat_{pid_val}"
    elif message_text and message_text.strip().startswith("btn_"):
        btn_id = message_text.strip()
    else:
        btn_id = None

    # Priority Active Feedback Workflow Gate:
    # If the user is in an active feedback workflow or tapped a feedback button, consume message immediately
    # without running generic keyword matching (e.g. matching "billing" or "appointment" in feedback text).
    is_active_feedback = (
        state.get("active_workflow") == "FEEDBACK" or
        state.get("pending_intent") == "FEEDBACK" or
        state.get("feedback_stage") in ["FEEDBACK_TEXT", "AWAITING_TEXT", "AWAITING_VOICE", "AWAITING_TEXT_OR_VOICE", "FEEDBACK_RATING", "AWAITING_RATING"] or
        btn_id in ("btn_feedback", "btn_cat_feedback", "btn_write_feedback", "btn_voice_feedback", "btn_skip_feedback") or
        (btn_id and btn_id.startswith("btn_rating_"))
    )

    if is_active_feedback:
        m_lwr = (message_text or "").lower().strip()
        if btn_id in ("btn_main_menu", "btn_back_profile") or m_lwr in ["cancel", "exit", "main menu"]:
            state["active_workflow"] = None
            state["pending_intent"] = None
            state["feedback_stage"] = None
            state["feedback_rating"] = None
            state["pending_feedback_text"] = None
            state["pending_feedback_source"] = None
            state_manager.save_conversation_state(conversation_code, state)
        else:
            current_lang = language_override.upper() if language_override else state.get("language", "ENGLISH")
            return handle_feedback_workflow(conversation_code, state, message_text, current_lang, btn_id, metadata=metadata)
    interp_msg = None
    if not btn_id and message_text:
        ds_m = re.search(r"\bDS-(\d+)\b", message_text, re.IGNORECASE)
        if ds_m:
            try:
                btn_id = f"btn_discharge_{int(ds_m.group(1))}"
            except Exception:
                pass
        xray_m = re.search(r"\bXRAY-(\d+)\b", message_text, re.IGNORECASE)
        if xray_m:
            try:
                btn_id = f"btn_xray_{int(xray_m.group(1))}"
            except Exception:
                pass
        try:
            import agent.message_normalizer as message_normalizer
            interp_msg = message_normalizer.normalize_patient_message(message_text, state)
            norm_strip = interp_msg.normalized_message.strip().lower()
        except Exception:
            norm_strip = message_text.strip().lower()
        m_strip = message_text.strip().lower()

        state["raw_message"] = message_text
        state["normalized_message"] = norm_strip
        if interp_msg and interp_msg.duration:
            state["clinical_duration"] = interp_msg.duration

        # Adopt message_normalizer suggested button / intent if detected
        if interp_msg and interp_msg.suggested_intent:
            if interp_msg.suggested_intent == "CANCEL_APPOINTMENT":
                btn_id = "btn_cancel_appt"
            elif interp_msg.suggested_intent == "APPOINTMENT_STATUS":
                btn_id = "btn_my_appts"
            elif interp_msg.suggested_intent == "PATIENT_REPORTS":
                btn_id = "btn_my_reports"
            elif interp_msg.suggested_intent == "PATIENT_DOCUMENTS":
                btn_id = "btn_my_documents"
            elif interp_msg.suggested_intent == "PATIENT_DETAILS":
                btn_id = "btn_view_profile"
            elif interp_msg.suggested_intent == "SWITCH_PATIENT":
                btn_id = "btn_switch_patient"
            elif interp_msg.suggested_intent == "HOSPITAL_INFORMATION":
                btn_id = "btn_hosp_info"

        if not btn_id and (m_strip in ["new patient", "register new patient", "btn_new_patient"] or norm_strip in ["new patient", "register new patient"]):
            btn_id = "btn_new_patient"
        elif not btn_id and (m_strip in ["first-time visitor", "first-time", "first time visitor", "first time", "btn_first_time", "btn_first_time_visitor"] or norm_strip in ["first-time visitor", "first time"]):
            btn_id = "btn_first_time"
        elif not btn_id and (m_strip in ["existing patient", "existing", "btn_existing_patient"] or norm_strip in ["existing patient", "existing"]):
            btn_id = "btn_existing_patient"
        elif not btn_id and (m_strip in ["try again", "retry", "btn_retry_patient_id"] or norm_strip in ["try again", "retry"]):
            btn_id = "btn_retry_patient_id"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["switch patient", "switch profile", "change patient", "select patient", "select profile", "btn_switch_patient"]):
            btn_id = "btn_switch_patient"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["hospital information", "hospital info", "location", "timings", "visiting hours"]):
            btn_id = "btn_hosp_info"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["doctor availability", "doctor information", "doctor info", "doctors available", "find doctor", "available doctor", "doctor schedule"]):
            btn_id = "btn_doctor_avail"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["other services", "other hospital services"]):
            btn_id = "btn_other_services"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["show my x-ray", "show my xray", "my x-ray", "my xray", "x-ray", "xray", "show x-ray", "view x-ray", "x-ray image", "x-ray scan", "i need my x-ray", "send my x-ray"]):
            btn_id = "btn_cat_xrays"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["i need my radiology report", "radiology report", "x-ray report", "radiology", "imaging report"]):
            btn_id = "btn_cat_xrays"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["send my discharge summary", "discharge summary", "discharge document", "discharge papers", "discharge instructions", "my discharge summary"]):
            btn_id = "btn_cat_discharge"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["how much do i still owe", "how much do i owe", "outstanding balance", "my balance", "due amount", "what do i owe"]):
            btn_id = "btn_balance"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["show my previous payments", "payment history", "previous payments", "my payments", "past payments"]):
            btn_id = "btn_payment_history"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["i want my medical records", "medical records", "clinical records", "clinical notes", "my medical records"]):
            btn_id = "btn_clinical_records"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["insurance status", "insurance details", "my insurance", "tpa status", "insurance"]):
            btn_id = "btn_insurance"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["appointment details", "my appointment details", "view appointment details"]):
            btn_id = "btn_appt_details"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["documents / forms", "my documents", "documents", "hospital documents"]):
            btn_id = "btn_my_documents"
        elif not btn_id and (any(kw in m_strip or kw in norm_strip for kw in ["my appointment", "my appts", "appointment details", "check appointment", "view appointment", "show my appointment", "my appointment details", "upcoming appointment", "my bookings", "check my appt"]) or m_strip in ["my appointments", "my appt"] or norm_strip in ["my appointments", "my appt"]):
            btn_id = "btn_my_appts"
        elif not btn_id and (any(kw in m_strip or kw in norm_strip for kw in ["my report", "show my report", "get report", "view report", "lab report", "test report", "download report", "medical report"]) or m_strip in ["reports", "my reports"] or norm_strip in ["reports", "my reports", "show my reports"]):
            btn_id = "btn_my_reports"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["view bill", "show bill", "show my bill", "my bill", "pay bill", "hospital bill", "check bill"]):
            btn_id = "btn_view_bill"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["billing & payments", "billing and payments", "billing"]):
            btn_id = "btn_cat_billing"
        elif not btn_id and (m_strip in ["gpay", "google pay"] or norm_strip in ["gpay", "google pay"]):
            btn_id = "btn_pay_gpay"
        elif not btn_id and (m_strip in ["phonepe"] or norm_strip in ["phonepe"]):
            btn_id = "btn_pay_phonepe"
        elif not btn_id and (m_strip in ["paytm"] or norm_strip in ["paytm"]):
            btn_id = "btn_pay_paytm"
        elif not btn_id and (m_strip in ["upi"] or norm_strip in ["upi"]):
            btn_id = "btn_pay_upi"
        elif not btn_id and (m_strip in ["netbanking", "net banking"] or norm_strip in ["netbanking", "net banking"]):
            btn_id = "btn_pay_netbanking"
        elif not btn_id and (m_strip in ["change payment method", "change payment"] or norm_strip in ["change payment method", "change payment"]):
            btn_id = "btn_pay_change"
        elif not btn_id and (m_strip in ["cancel payment"] or norm_strip in ["cancel payment"]):
            btn_id = "btn_pay_cancel"
        elif not btn_id and (m_strip.startswith("pay ₹") or m_strip.startswith("pay rs") or m_strip.startswith("btn_pay_exec") or m_strip in ["pay", "pay now", "make payment", "pay fee", "confirm payment", "pay ₹800", "pay 800", "pay rs 800"] or norm_strip in ["pay", "pay now", "make payment"]):
            btn_id = "btn_pay_exec"
        elif not btn_id and (any(kw in m_strip or kw in norm_strip for kw in ["book appointment", "book an appointment", "want to book", "need an appointment", "schedule appointment", "make an appointment", "take an appointment", "appointment booking", "book appt", "fix an appointment", "reserve appointment", "consultation booking", "see a doctor"]) or m_strip in ["book appointment", "appointment", "booking"] or norm_strip in ["book appointment", "appointment", "booking"]):
            rule_ext_check = entity_extractor.extract_entities(message_text)
            has_entities_check = bool(
                rule_ext_check.get("reason") or
                rule_ext_check.get("doctor_id") or
                rule_ext_check.get("department_id") or
                rule_ext_check.get("appointment_date") or
                entity_extractor.is_date_or_time_expression(m_strip) or
                entity_extractor.is_date_or_time_expression(norm_strip)
            )
            if not has_entities_check:
                btn_id = "btn_book_appt"
        elif not btn_id and (any(kw in m_strip or kw in norm_strip for kw in ["confirm appointment", "confirm appt"]) or m_strip in ["confirm"] or norm_strip in ["confirm"]):
            btn_id = "btn_confirm_appt"
        elif not btn_id and any(kw in m_strip or kw in norm_strip for kw in ["cancel appointment", "cancel my appointment", "cancel appt", "cancel booking"]):
            btn_id = "btn_cancel_appt"
        elif not btn_id and (m_strip in ["yes, cancel", "yes cancel", "confirm cancel", "yes cancel appointment", "yes, cancel appointment", "cancel it"] or norm_strip in ["yes, cancel", "yes cancel", "confirm cancel", "yes cancel appointment"]):
            b_id_pending = state.get("entities", {}).get("booking_id") or state.get("selected_booking_id")
            if b_id_pending:
                btn_id = f"btn_exec_cancel_{b_id_pending}"
            else:
                btn_id = "btn_cancel_appt"
        elif m_strip in ["keep appointment", "keep my appointment", "dont cancel", "don't cancel"]:
            btn_id = "btn_my_appts"
        elif m_strip in ["confirm admission", "confirm pre-admission", "confirm preadmission"]:
            btn_id = "btn_confirm_admission"
        elif m_strip in ["cancel admission", "cancel pre-admission", "cancel preadmission"]:
            btn_id = "btn_cancel_admission"
        elif m_strip in ["need assistance", "admission assistance", "admission help"]:
            btn_id = "btn_admission_help"
        # Dynamic doctor / dependent / slot / date / payment / report / appt buttons
        elif m_strip in ["male", "btn_g_male", "ஆண்", "पुरुष", "పురుషుడు", "പുരുഷൻ", "ಪುರುಷ", "مرد"]:
            btn_id = "btn_g_male"
        elif m_strip in ["female", "btn_g_female", "பெண்", "महिला", "స్త్రీ", "സ്ത്രീ", "ಮಹಿಳೆ", "عورت"]:
            btn_id = "btn_g_female"
        elif m_strip in ["other", "btn_g_other", "மற்றவை", "अन्य", "ఇతర", "മറ്റുള്ളവ", "دیگر"]:
            btn_id = "btn_g_other"
        elif m_strip in ["today", "btn_date_today"]:
            btn_id = "btn_date_today"
        elif m_strip in ["tomorrow", "btn_date_tomorrow"]:
            btn_id = "btn_date_tomorrow"
        elif m_strip.startswith("btn_date_") or m_strip.startswith("btn_doc_") \
                or m_strip.startswith("btn_dep_") or m_strip.startswith("btn_slot_") \
                or m_strip.startswith("btn_pay_") or m_strip.startswith("btn_report_") \
                or m_strip.startswith("btn_appt_") or m_strip.startswith("btn_cancel_existing_") \
                or m_strip.startswith("btn_reschedule_existing_") or m_strip.startswith("btn_exec_cancel_") \
                or m_strip.startswith("btn_confirm_") or m_strip.startswith("btn_change_") or m_strip.startswith("btn_cancel_") \
                or m_strip.startswith("btn_xray_") or m_strip.startswith("btn_send_xray_image_") \
                or m_strip.startswith("btn_view_rad_report_") or m_strip.startswith("btn_discharge_") \
                or m_strip.startswith("btn_send_discharge_pdf_") or m_strip.startswith("btn_cat_"):
            # Pass structured IDs through unchanged
            btn_id = m_strip
        # Change-details field picker & profile buttons
        elif m_strip in ["my profile", "view profile", "show profile", "profile", "view my profile", "show my profile", "btn_my_profile", "btn_view_profile"]:
            btn_id = "btn_view_profile"
        elif m_strip in ["change profile", "update profile", "edit profile", "btn_change_profile"]:
            btn_id = "btn_change_profile"
        elif m_strip in ["change name", "update name", "change my name", "update my name", "edit name", "change patient name", "btn_update_name", "btn_change_name"]:
            btn_id = "btn_update_name"
        elif m_strip in ["change date of birth", "change dob", "update dob", "change my dob", "update my dob", "change my date of birth", "update my date of birth", "btn_update_dob", "btn_change_dob"]:
            btn_id = "btn_update_dob"
        elif m_strip in ["change gender", "update gender", "change my gender", "update my gender", "btn_update_gender", "btn_change_gender"]:
            btn_id = "btn_update_gender"
        elif m_strip in ["change phone number", "change phone", "update phone", "change my phone", "update my phone", "change mobile", "update mobile", "btn_update_phone", "btn_change_phone"]:
            btn_id = "btn_update_phone"
        elif m_strip in ["back to profile", "btn_back_profile", "back"]:
            btn_id = "btn_back_profile"
        elif m_strip in ["change patient name", "btn_chg_name"]:
            btn_id = "btn_chg_name"
        elif m_strip in ["change date", "btn_chg_date"]:
            btn_id = "btn_chg_date"
        elif m_strip in ["change time", "btn_chg_time"]:
            btn_id = "btn_chg_time"
        elif m_strip in ["change doctor", "btn_chg_doctor"]:
            btn_id = "btn_chg_doctor"
        elif m_strip in ["change reason", "btn_chg_reason"]:
            btn_id = "btn_chg_reason"

        # Check natural language date inputs if doctor is selected or date is requested
        if not btn_id and message_text:
            curr_stage = state.get("conversation_state") or state.get("booking_stage")
            curr_doc = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id") or state.get("doctor_id")
            if not curr_doc and state.get("selected_doctor_name"):
                try:
                    conn_d = db_config.get_db_connection()
                    cur_d = conn_d.cursor()
                    cur_d.execute("SELECT id FROM doctors WHERE display_name ILIKE %s AND status = 'ACTIVE';", (f"%{state['selected_doctor_name']}%",))
                    r_d = cur_d.fetchone()
                    if r_d:
                        curr_doc = r_d[0]
                    cur_d.close()
                    conn_d.close()
                except Exception:
                    pass
            if curr_doc or curr_stage in ["DATE_REQUIRED", "AWAITING_DATE", "DOCTOR_SELECTED", "DOCTOR_SELECTION_REQUIRED", "AWAITING_TIME", "AWAITING_DOCTOR"] or state.get("intent") == "BOOK_APPOINTMENT":
                try:
                    rule_ext_date = entity_extractor.extract_entities(message_text)
                    has_doc_or_reason_in_msg = bool(rule_ext_date.get("doctor_id") or rule_ext_date.get("reason"))
                    if not has_doc_or_reason_in_msg:
                        from agent.date_normalizer import parse_and_normalize_date
                        norm_d, is_amb, err = parse_and_normalize_date(message_text)
                        if norm_d:
                            btn_id = f"btn_date_{norm_d}"
                except Exception:
                    pass

        # Check against translated menu button titles for all 7 languages
        if not btn_id:
            for lang_code, btn_dict in language_service.MENU_BUTTON_TRANSLATIONS.items():
                for k, v in btn_dict.items():
                    if m_strip == v.lower() or m_strip == k.lower():
                        btn_id = k
                        break
                if btn_id:
                    break

        # Check text replies for matching patient name or patient code linked to sender's WhatsApp number
        is_in_registration = (
            state.get("registration_stage") not in ["COMPLETED"] and
            state.get("patient_identification_stage") not in ["COMPLETED"] and
            (
                state.get("active_workflow") == "REGISTRATION" or 
                state.get("conversation_state") == "REGISTER_NEW_PATIENT" or 
                state.get("registration_stage") in ["AWAITING_NAME", "AWAITING_DOB", "AWAITING_GENDER", "REGISTRATION", "REGISTRATION_CONFIRMATION", "REGISTRATION_EDIT"] or
                state.get("intent") in ["PATIENT_REGISTRATION", "NEW_PATIENT_REGISTRATION"]
            )
        )
        if not btn_id and message_text and not is_in_registration:
            m_txt = message_text.strip().lower()
            w_num = conversation_code.replace("WA_", "").split("_")[0]
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
                r = cur.fetchone()
                if r and r[0]:
                    w_num = r[0]
            finally:
                cur.close()
                conn.close()

            all_pats = patient_id_service.get_all_patients_by_phone(w_num)
            if all_pats:
                matched_pat = None
                for p in all_pats:
                    p_code = (p.get("patient_code") or f"P{p['id']}").lower()
                    f_name = (p.get("first_name") or "").lower()
                    full_n = p.get("full_name", "").lower()
                    if p_code in m_txt or (f_name and f_name in m_txt) or (full_n and full_n in m_txt):
                        matched_pat = p
                        break

                code_match = re.search(r"\b(P\d{3,10}|P_[A-Z0-9_-]*\d+[A-Z0-9_-]*)\b", message_text, re.IGNORECASE)
                if not matched_pat and code_match and re.fullmatch(r"P\d+", code_match.group(1), re.IGNORECASE):
                    # A child may be linked only by guardian phone, which the list above does not include.
                    child = find_senders_patient(conversation_code, code_match.group(1))
                    matched_pat = {"id": child[0]} if child else None
                if matched_pat:
                    btn_id = f"btn_select_pat_{matched_pat['id']}"
                elif code_match:
                    lang_to_use = language_override or state.get("language", "ENGLISH")
                    unlinked_code = code_match.group(1).upper()
                    resp = f"Access denied. Patient ID *{unlinked_code}* is not associated with this WhatsApp number."
                    buttons = [language_service.get_translated_button("btn_main_menu", lang_to_use)]
                    return {"success": False, "conversation_id": conversation_code, "language": lang_to_use, "response": resp, "interactive_buttons": buttons}

    lang_btn_map = {
        "btn_lang_en": "ENGLISH",
        "btn_lang_ta": "TAMIL",
        "btn_lang_hi": "HINDI",
        "btn_lang_te": "TELUGU",
        "btn_lang_ml": "MALAYALAM",
        "btn_lang_kn": "KANNADA",
        "btn_lang_ur": "URDU"
    }

    if btn_id and btn_id in lang_btn_map:
        current_lang = lang_btn_map[btn_id]
        state["language"] = current_lang
    elif language_override:
        current_lang = language_override.upper()
        state["language"] = current_lang
    else:
        shift = language_service.detect_language_shift(message_text) if message_text else None
        if shift:
            current_lang = shift
            state["language"] = current_lang
        elif message_text and not message_text.startswith("btn_"):
            detected_lang = language_service.detect_language(message_text, current_lang=state.get("language", "ENGLISH"))
            current_lang = detected_lang or state.get("language", "ENGLISH")
            state["language"] = current_lang
        else:
            current_lang = state.get("language", "ENGLISH")
            state["language"] = current_lang

    # Active profile field update gate
    if state.get("profile_update_stage") == "AWAITING_NEW_VALUE":
        return handle_profile_update_flow(conversation_code, state, message_text, current_lang, btn_id)
    elif state.get("profile_update_stage") == "SELECT_FIELD" or btn_id in ["btn_update_name", "btn_update_dob", "btn_update_gender", "btn_update_phone", "btn_change_name", "btn_change_dob", "btn_change_gender", "btn_change_phone"]:
        m_check = (message_text or "").lower().strip()
        is_explicit_edit_cmd = (
            btn_id in ["btn_update_name", "btn_update_dob", "btn_update_gender", "btn_update_phone", "btn_change_name", "btn_change_dob", "btn_change_gender", "btn_change_phone", "btn_change_profile", "btn_back_profile"] or
            (btn_id is None and any(kw in m_check for kw in ["name", "dob", "birth", "gender", "phone", "mobile", "back", "cancel"]))
        )

        if not is_explicit_edit_cmd and state.get("profile_update_stage") == "SELECT_FIELD":
            # Break out of stale SELECT_FIELD stage for new intents or actions
            state["profile_update_field"] = None
            state["profile_update_stage"] = None
        else:
            if btn_id in ["btn_update_name", "btn_change_name"] or ("name" in m_check and btn_id is None):
                state["profile_update_field"] = "NAME"
                state["profile_update_stage"] = "AWAITING_NEW_VALUE"
                resp = "Please enter your updated full name."
                chg_buttons = [language_service.get_translated_button("btn_back_profile", current_lang)]
            elif btn_id in ["btn_update_dob", "btn_change_dob"] or (any(w in m_check for w in ["dob", "birth", "date"]) and btn_id is None):
                state["profile_update_field"] = "DOB"
                state["profile_update_stage"] = "AWAITING_NEW_VALUE"
                resp = "Please enter your updated date of birth (e.g. DD/MM/YYYY or YYYY-MM-DD):"
                chg_buttons = [language_service.get_translated_button("btn_back_profile", current_lang)]
            elif btn_id in ["btn_update_gender", "btn_change_gender"] or ("gender" in m_check and btn_id is None):
                state["profile_update_field"] = "GENDER"
                state["profile_update_stage"] = "AWAITING_NEW_VALUE"
                resp = "Please select your gender:"
                chg_buttons = [
                    language_service.get_translated_button("btn_g_male", current_lang),
                    language_service.get_translated_button("btn_g_female", current_lang),
                    language_service.get_translated_button("btn_g_other", current_lang),
                    language_service.get_translated_button("btn_back_profile", current_lang)
                ]
            elif btn_id in ["btn_update_phone", "btn_change_phone"] or (any(w in m_check for w in ["phone", "mobile", "number"]) and btn_id is None):
                state["profile_update_field"] = "PHONE"
                state["profile_update_stage"] = "AWAITING_NEW_VALUE"
                resp = "Please enter your updated 10-digit phone number:"
                chg_buttons = [language_service.get_translated_button("btn_back_profile", current_lang)]
            elif btn_id in ["btn_back_profile"] or (m_check in ["back", "cancel"] and btn_id is None):
                state["profile_update_field"] = None
                state["profile_update_stage"] = None
                return build_patient_profile_response(conversation_code, state, current_lang)
            else:
                resp = "What would you like to update?"
                chg_buttons = [
                    language_service.get_translated_button("btn_update_name", current_lang),
                    language_service.get_translated_button("btn_update_dob", current_lang),
                    language_service.get_translated_button("btn_update_gender", current_lang),
                    language_service.get_translated_button("btn_update_phone", current_lang),
                    language_service.get_translated_button("btn_back_profile", current_lang)
                ]

            state["interactive_buttons"] = chg_buttons
            state["intent"] = "PATIENT_PROFILE"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_PROFILE", state)
            return {
                "response": resp,
                "intent": "PATIENT_PROFILE",
                "language": current_lang,
                "interactive_buttons": chg_buttons
            }



    # Restore patient_id for existing registered patients from DB / phone lookup if missing in state
    # Restore patient_id for existing registered patients from DB / phone lookup if missing in state
    wa_phone_lookup = None
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT patient_id, whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
        c_row = cur.fetchone()
        if c_row:
            if c_row[1] and c_row[1] != "919999999999":
                wa_phone_lookup = c_row[1]
    except Exception:
        if conn:
            conn.rollback()
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()

    if not wa_phone_lookup and conversation_code and conversation_code.startswith("WA_"):
        parts = conversation_code.split("_")
        if len(parts) >= 2 and parts[1].isdigit() and parts[1] != "919999999999":
            wa_phone_lookup = parts[1]

    all_pats = []
    if wa_phone_lookup:
        all_pats = patient_id_service.get_all_patients_by_phone(wa_phone_lookup)
        is_registering = (
            state.get("registration_stage") not in ["COMPLETED"] and
            state.get("patient_identification_stage") not in ["COMPLETED"] and
            (
                state.get("active_workflow") == "REGISTRATION" or 
                state.get("conversation_state") == "REGISTER_NEW_PATIENT" or 
                state.get("registration_stage") in ["AWAITING_NAME", "AWAITING_DOB", "AWAITING_GENDER", "REGISTRATION", "REGISTRATION_CONFIRMATION", "REGISTRATION_EDIT"] or
                state.get("intent") in ["PATIENT_REGISTRATION", "NEW_PATIENT_REGISTRATION"]
            )
        )
        chosen_child = None if is_registering else selected_guardian_child(conversation_code, state, all_pats)
        if (len(all_pats) == 1 or chosen_child) and not is_registering:
            p_id = chosen_child or all_pats[0]["id"]
            state["patient_id"] = p_id
            state["selected_patient_id"] = p_id
            state.setdefault("entities", {})["patient_id"] = p_id
            if state.get("patient_identification_stage") not in ["AWAITING_PATIENT_TYPE", "AWAITING_PATIENT_ID", "REGISTRATION"]:
                state["patient_identification_stage"] = "COMPLETED"
        elif len(all_pats) > 1 and not is_registering:
            sel_pid = state.get("selected_patient_id")
            if sel_pid and any(p["id"] == sel_pid for p in all_pats):
                state["patient_id"] = sel_pid
                state.setdefault("entities", {})["patient_id"] = sel_pid
                state["patient_identification_stage"] = "COMPLETED"
            else:
                state["patient_id"] = None
                state.setdefault("entities", {})["patient_id"] = None

        if all_pats:
            chosen = btn_id.replace("btn_select_pat_", "").strip() if btn_id and btn_id.startswith("btn_select_pat_") else None
            picked_own_profile = chosen is not None and any(
                str(p.get("id")) == chosen or str(p.get("patient_code") or "") == chosen for p in all_pats
            )
            # A registered number is never asked "existing patient or first-time?"; choosing one of
            # its own profiles completes identification. Either way, clear leftover registration /
            # identification markers so the request reaches the normal handlers instead of looping.
            if picked_own_profile or state.get("patient_identification_stage") == "AWAITING_PATIENT_TYPE":
                clear_stale_registration_state(state)

        # WhatsApp registration form routing (flow mode); None keeps the existing routing.
        reg_route = route_registration_entry(conversation_code, state, message_text, btn_id, interactive_id, current_lang, bool(all_pats))
        if isinstance(reg_route, dict):
            return reg_route

        is_reg_active = (
            state.get("patient_identification_stage") in ["AWAITING_PATIENT_TYPE", "AWAITING_PATIENT_ID", "REGISTRATION", "REGISTRATION_CONFIRMATION", "REGISTRATION_EDIT"] or
            state.get("registration_stage") in ["REGISTRATION", "REGISTRATION_CONFIRMATION", "REGISTRATION_EDIT"] or
            state.get("reg_confirmation_pending") or
            bool(state.get("registration_edit_field")) or
            (btn_id and (btn_id.startswith("btn_edit_reg") or btn_id in ["btn_confirm_reg", "btn_edit_reg", "btn_back_reg_confirm", "btn_first_time", "btn_existing_patient"]))
        )
        if (not all_pats or is_reg_active) and reg_route != "PASSTHROUGH":
            if state.get("patient_identification_stage") != "COMPLETED" or is_reg_active:
                return handle_unknown_patient_identification_flow(conversation_code, state, message_text, current_lang, btn_id)

    if btn_id:
        print(f"[BUTTON_ROUTING] Handling structured button tap: {btn_id}")
        if btn_id in ("btn_cat_appts", "btn_cat_appointments"):
            resp = "📅 *Appointments*\n\nHow can I help you with your appointments?"
            if current_lang == "TAMIL":
                resp = "📅 *அப்பாயிண்ட்மெண்ட்கள்*\n\nஉங்கள் அப்பாயிண்ட்மெண்ட்கள் குறித்து நான் எவ்வாறு உதவ வேண்டும்?"
            elif current_lang == "HINDI":
                resp = "📅 *अपॉइंटमेंट*\n\nमैं आपकी अपॉइंटमेंट में कैसे मदद कर सकता हूं?"
            elif current_lang == "TELUGU":
                resp = "📅 *అపాయింట్‌మెంట్‌లు*\n\nమీ అపాయింట్‌మెంట్‌ల విషయంలో ఎలా సహాయపడాలి?"
            elif current_lang == "MALAYALAM":
                resp = "📅 *അപ്പോയിന്റ്മെന്റുകൾ*\n\nഅപ്പോയിന്റ്മെന്റുകളിൽ എങ്ങനെ സഹായിക്കണം?"
            elif current_lang == "KANNADA":
                resp = "📅 *ಅಪಾಯಿಂಟ್‌ಮೆಂಟ್*\n\nನಿಮ್ಮ ಅಪಾಯಿಂಟ್‌ಮೆಂಟ್‌ನಲ್ಲಿ ಹೇಗೆ ಸಹಾಯ ಮಾಡಲಿ?"
            elif current_lang == "URDU":
                resp = "📅 *اپائنٹمنٹس*\n\nمیں آپ کی اپائنٹمنٹ میں کیسے مدد کر سکتا ہوں؟"

            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_book_appt", current_lang),
                language_service.get_translated_button("btn_my_appts", current_lang),
                language_service.get_translated_button("btn_reschedule_appt", current_lang),
                language_service.get_translated_button("btn_cancel_appt", current_lang),
                language_service.get_translated_button("btn_new_patient", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "APPOINTMENT_MENU"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "APPOINTMENT_MENU", state)
            return {
                "response": resp,
                "intent": "APPOINTMENT_MENU",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id == "btn_cat_doctors":
            resp = "👨‍⚕️ *Doctors & Services*\n\nWhat would you like to explore?"
            if current_lang == "TAMIL":
                resp = "👨‍⚕️ *மருத்துவர்கள் & சேவைகள்*\n\nஎதைத் தேட விரும்புகிறீர்கள்?"
            elif current_lang == "HINDI":
                resp = "👨‍⚕️ *डॉक्टर और सेवाएं*\n\nआप क्या खोजना चाहते हैं?"
            elif current_lang == "TELUGU":
                resp = "👨‍⚕️ *వైద్యులు & సేవలు*\n\nమీరు దేనిని వెతకాలనుకుంటున్నారు?"
            elif current_lang == "MALAYALAM":
                resp = "👨‍⚕️ *ഡോക്ടറും സേവനവും*\n\nഎന്താണ് അറിയേണ്ടത്?"
            elif current_lang == "KANNADA":
                resp = "👨‍⚕️ *ವೈದ್ಯರು & ಸೇವೆಗಳು*\n\nನೀವು ಏನನ್ನು ಹುಡುಕಲು ಬಯಸುತ್ತೀರಿ?"
            elif current_lang == "URDU":
                resp = "👨‍⚕️ *ڈاکٹرز اور خدمات*\n\nآپ کیا تلاش کرنا چاہتے ہیں؟"

            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_find_doctor", current_lang),
                language_service.get_translated_button("btn_departments", current_lang),
                language_service.get_translated_button("btn_hosp_info", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "DOCTORS_AND_SERVICES"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "DOCTORS_AND_SERVICES", state)
            return {
                "response": resp,
                "intent": "DOCTORS_AND_SERVICES",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id in ("btn_cat_inquiries", "btn_patient_help"):
            resp = "💬 *Patient Help & Inquiries*\n\nAsk questions about services, timings, locations and procedures, or select a topic below:"
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_hosp_info", current_lang),
                language_service.get_translated_button("btn_doctor_inq", current_lang),
                language_service.get_translated_button("btn_appt_inq", current_lang),
                language_service.get_translated_button("btn_reg_inq", current_lang),
                language_service.get_translated_button("btn_billing_inq", current_lang),
                language_service.get_translated_button("btn_preadm_inq", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "HOSPITAL_INFORMATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HOSPITAL_INFORMATION", state)
            return {
                "response": resp,
                "intent": "HOSPITAL_INFORMATION",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id == "btn_cat_health":
            resp = "📋 *My Health & Records*\n\nWhat would you like to access?"
            if current_lang == "TAMIL":
                resp = "📋 *என் சுகாதாரம் & பதிவுகள்*\n\nஎதைப் பார்க்க விரும்புகிறீர்கள்?"
            elif current_lang == "HINDI":
                resp = "📋 *स्वास्थ्य व रिकॉर्ड*\n\nआप क्या देखना चाहते हैं?"

            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_my_profile", current_lang),
                language_service.get_translated_button("btn_my_reports", current_lang),
                language_service.get_translated_button("btn_my_appts", current_lang),
                language_service.get_translated_button("btn_appt_details", current_lang),
                language_service.get_translated_button("btn_my_documents", current_lang),
                language_service.get_translated_button("btn_preadmission", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "MY_HEALTH_AND_RECORDS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "MY_HEALTH_AND_RECORDS", state)
            return {
                "response": resp,
                "intent": "MY_HEALTH_AND_RECORDS",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id == "btn_appt_details":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="APPOINTMENT_DETAILS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            appt_row = None
            try:
                cur.execute("""
                    SELECT a.id, a.appointment_code, a.appointment_date, a.appointment_time,
                           a.status, a.reason, d.display_name, dept.department_name, d.consultation_fee
                    FROM appointments a
                    LEFT JOIN doctors d ON a.doctor_id = d.id
                    LEFT JOIN departments dept ON a.department_id = dept.id
                    WHERE a.patient_id = %s
                    ORDER BY a.appointment_date DESC, a.appointment_time DESC
                    LIMIT 1;
                """, (pat_id,))
                appt_row = cur.fetchone()
            finally:
                cur.close()
                conn.close()

            if appt_row:
                a_id, a_code, a_date, a_time, a_status, a_reason, doc_n, dept_n, fee = appt_row
                t_str = format_time_12h(str(a_time))
                d_str = str(a_date)
                fee_str = f"₹{int(fee):,}" if fee else "₹800"
                resp = (
                    f"📅 *Appointment Details*\n\n"
                    f"Booking Reference: {a_code or f'APT{a_id}'}\n"
                    f"Doctor: {doc_n or 'Consultant Physician'}\n"
                    f"Department: {dept_n or 'General Medicine'}\n"
                    f"Date: {d_str}\n"
                    f"Time: {t_str}\n"
                    f"Consultation Fee: {fee_str}\n"
                    f"Status: {a_status or 'CONFIRMED'}\n"
                    f"Reason: {a_reason or 'General Consultation'}"
                )
                buttons = [
                    language_service.get_translated_button("btn_my_appts", current_lang),
                    language_service.get_translated_button("btn_reschedule_appt", current_lang),
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            else:
                resp = "You have no upcoming or recent appointments recorded for this profile."
                buttons = [
                    language_service.get_translated_button("btn_book_appt", current_lang),
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            state["interactive_buttons"] = buttons
            state["intent"] = "APPOINTMENT_DETAILS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "APPOINTMENT_DETAILS", state)
            return {"response": resp, "intent": "APPOINTMENT_DETAILS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id == "btn_cat_billing":
            state["payment_context"] = "BILL_PAYMENT"
            state["is_balance_payment"] = False
            state["modifying_booking_id"] = None
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="BILLING_AND_PAYMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            bill_info = patient_360_service.get_authoritative_patient_bill(pat_id) if pat_id else None
            out_str = "₹0"
            stat_str = "No Active Bill"
            if bill_info:
                outstanding = bill_info.get("outstanding_balance", 0.0)
                out_str = f"₹{int(outstanding):,}" if outstanding.is_integer() else f"₹{outstanding:,.2f}"
                stat_str = bill_info.get("bill_status", "Active")
                state["bill_id"] = bill_info.get("bill_id")
                state["bill_reference"] = bill_info.get("bill_number")
                state["bill_total_amount"] = bill_info.get("total_payable_amount")
                state["bill_paid_amount"] = bill_info.get("net_payments")
                state["bill_outstanding_amount"] = outstanding
                state["bill_patient_id"] = pat_id

            resp = (
                "💳 *Billing & Payments*\n\n"
                f"Outstanding Balance: {out_str}\n"
                f"Bill Status: {stat_str}\n\n"
                "Select an option below to view or manage billing:"
            )
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_view_bill", current_lang),
                language_service.get_translated_button("btn_balance", current_lang),
                language_service.get_translated_button("btn_pay_bill", current_lang),
                language_service.get_translated_button("btn_insurance", current_lang),
                language_service.get_translated_button("btn_payment_history", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "BILLING_AND_PAYMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
            return {
                "response": resp,
                "intent": "BILLING_AND_PAYMENTS",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id == "btn_cat_voice_lang":
            resp = "🎤 *Voice & Language*\n\nSelect an option below to talk to AI or change your preferred language:"
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_change_language", current_lang),
                language_service.get_translated_button("btn_talk_ai", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "VOICE_AND_LANGUAGE"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "VOICE_AND_LANGUAGE", state)
            return {
                "response": resp,
                "intent": "VOICE_AND_LANGUAGE",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id in ("btn_feedback", "btn_cat_feedback", "btn_write_feedback", "btn_voice_feedback", "btn_skip_feedback"):
            return handle_feedback_workflow(conversation_code, state, message_text, current_lang, btn_id, metadata=metadata)

        elif btn_id == "btn_cat_staff":
            resp = "🧑‍💼 *Talk to Hospital Staff*\n\nI can connect you with Hospital staff without making you repeat the information already shared."
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_talk_staff_exec", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "TALK_TO_STAFF_PROMPT"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "TALK_TO_STAFF_PROMPT", state)
            return {
                "response": resp,
                "intent": "TALK_TO_STAFF_PROMPT",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id in ("btn_cat_emergency", "btn_emergency"):
            resp = (
                "🚨 *Emergency Assistance*\n\n"
                "If this is an emergency, please seek immediate medical care.\n\n"
                "🚨 *Emergency Helpline:* 044 6666 9999\n"
                "📞 *General Enquiries:* 044 6666 9910\n"
                "📍 *Address:* #46D, Jawaharlal Nehru Road, 200 Feet Ring Road, Chennai – 600 099\n\n"
                "⚠️ *Important Safety Notice:*\n"
                "If this is a medical emergency, contact local emergency services (108 / 112) or go to the nearest Emergency Department."
            )
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_talk_staff_exec", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "EMERGENCY"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "EMERGENCY", state)
            return {
                "response": resp,
                "intent": "EMERGENCY",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id in ("btn_staff_appt", "btn_staff_billing", "btn_staff_reg", "btn_staff_general"):
            resp = language_service.get_talk_to_staff_contact_response(current_lang)
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "HUMAN_ESCALATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HUMAN_ESCALATION", state)
            return {
                "response": resp,
                "intent": "HUMAN_ESCALATION",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id in ["btn_cat_billing", "btn_billing"]:
            return build_billing_response(conversation_code, state, current_lang)

        elif btn_id == "btn_view_bill":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="BILLING_AND_PAYMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            stmt = patient_360_service.get_patient_unified_billing_statement(pat_id) if pat_id else None

            if not stmt or not stmt.get("records"):
                p_name = stmt["patient"]["name"] if stmt and stmt.get("patient") else "Patient"
                p_code = stmt["patient"]["patient_code"] if stmt and stmt.get("patient") else ""
                resp = (
                    f"💳 *Itemized Hospital Bills*\n\n"
                    f"Patient: *{p_name}* (`{p_code}`)\n"
                    "No itemized bills found on file for this patient profile.\n"
                    "All accounts are currently cleared."
                )
                buttons = [
                    {"id": "btn_cat_billing", "title": "Billing Menu"},
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            else:
                p_name = stmt["patient"]["name"]
                p_code = stmt["patient"]["patient_code"]
                summ = stmt["summary"]
                out_val = summ["outstanding_balance"]

                rec_lines = []
                for idx, r in enumerate(stmt["records"], 1):
                    b_num = r["bill_number"]
                    b_type = r["bill_type"]
                    tot = f"₹{int(r['total_amount']):,}" if float(r['total_amount']).is_integer() else f"₹{r['total_amount']:,.2f}"
                    paid = f"₹{int(r['paid_amount']):,}" if float(r['paid_amount']).is_integer() else f"₹{r['paid_amount']:,.2f}"
                    bal = f"₹{int(r['outstanding_balance']):,}" if float(r['outstanding_balance']).is_integer() else f"₹{r['outstanding_balance']:,.2f}"
                    stat = r["status"]
                    rec_lines.append(f"{idx}. *{b_num}* ({b_type})\n   {r['reason']}\n   Total: {tot} | Paid: {paid} | *Due: {bal}* [{stat}]")

                rec_list_str = "\n\n".join(rec_lines)
                resp = (
                    f"💳 *Itemized Hospital Bills & Dues*\n\n"
                    f"Patient: *{p_name}* (`{p_code}`)\n\n"
                    f"{rec_list_str}\n\n"
                    f"----------------------------------------\n"
                    f"Total Billed: ₹{summ['total_billed']:,.2f}\n"
                    f"Total Paid: ₹{summ['total_paid']:,.2f}\n"
                    f"*Total Outstanding Balance:* ₹{out_val:,.2f}"
                )
                if out_val > 0:
                    buttons = [
                        language_service.get_translated_button("btn_pay_bill", current_lang),
                        language_service.get_translated_button("btn_payment_history", current_lang),
                        {"id": "btn_cat_billing", "title": "Billing Menu"},
                        language_service.get_translated_button("btn_main_menu", current_lang)
                    ]
                else:
                    buttons = [
                        language_service.get_translated_button("btn_payment_history", current_lang),
                        {"id": "btn_cat_billing", "title": "Billing Menu"},
                        language_service.get_translated_button("btn_main_menu", current_lang)
                    ]

            state["interactive_buttons"] = buttons
            state["intent"] = "BILLING_AND_PAYMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
            return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id == "btn_pay_bill":
            state["payment_context"] = "BILL_PAYMENT"
            state["is_balance_payment"] = False
            state["modifying_booking_id"] = None
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="BILLING_AND_PAYMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            stmt = patient_360_service.get_patient_unified_billing_statement(pat_id) if pat_id else None

            out_val = stmt["summary"]["outstanding_balance"] if stmt else 0.0
            if not stmt or out_val <= 0:
                resp = (
                    "✅ *No Outstanding Dues*\n\n"
                    "There is no outstanding hospital balance to pay for this patient profile.\n"
                    "All bills have been settled in full."
                )
                buttons = [
                    {"id": "btn_cat_billing", "title": "Billing & Payments"},
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
                state["interactive_buttons"] = buttons
                state["intent"] = "BILLING_AND_PAYMENTS"
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
                return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}

            p_name = stmt["patient"]["name"]
            p_code = stmt["patient"]["patient_code"]
            total_amt = stmt["summary"]["total_billed"]
            paid_amt = stmt["summary"]["total_paid"]

            state["bill_total_amount"] = total_amt
            state["bill_paid_amount"] = paid_amt
            state["bill_outstanding_amount"] = out_val
            state["pending_bill_amount"] = out_val
            state["payment_amount"] = out_val
            state["bill_patient_id"] = pat_id
            state["bill_patient_name"] = p_name
            state["bill_patient_code"] = p_code

            out_str = f"₹{int(out_val):,}" if float(out_val).is_integer() else f"₹{out_val:,.2f}"

            resp = (
                f"💳 *Hospital Bill Payment*\n\n"
                f"Patient: {p_name} ({p_code})\n"
                f"Total Billed: ₹{total_amt:,.2f}\n"
                f"Total Paid: ₹{paid_amt:,.2f}\n"
                f"*Verified Outstanding Balance Due:* {out_str}\n\n"
                f"Select a payment method below to clear your verified balance:"
            )
            buttons = [
                {"id": "btn_pay_gpay", "title": "Google Pay"},
                {"id": "btn_pay_upi", "title": "UPI / PhonePe"},
                {"id": "btn_pay_netbanking", "title": "Net Banking"},
                {"id": "btn_cat_billing", "title": "Billing Menu"},
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["interactive_buttons"] = buttons
            state["intent"] = "BILLING_AND_PAYMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
            return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id == "btn_payment_history":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="BILLING_AND_PAYMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            txns = patient_360_service.get_patient_all_payment_history(pat_id) if pat_id else []

            if txns:
                lines = []
                for idx, t in enumerate(txns[:6], 1):
                    amt = t.get("amount", 0.0)
                    amt_str = f"₹{int(amt):,}" if isinstance(amt, (int, float)) and float(amt).is_integer() else f"₹{amt:,.2f}"
                    dt_str = str(t.get("date", ""))[:10]
                    ref = t.get("reference") or f"TXN{t.get('id')}"
                    p_type = t.get("type", "Payment")
                    stat = t.get("status", "SUCCESS")
                    mth = t.get("method", "ONLINE")
                    lines.append(f"{idx}. {ref} — {amt_str} ({p_type} via {mth})\n   Status: {stat} | Date: {dt_str}")

                txn_list = "\n".join(lines)
                resp = (
                    f"📜 *Payment & Transaction History*\n\n"
                    f"{txn_list}\n\n"
                    f"Authoritative receipts are issued under your patient registration."
                )
            else:
                resp = (
                    "📜 *Payment & Transaction History*\n\n"
                    "No prior payment records found for this patient profile.\n\n"
                    "If you recently paid at the hospital desk, please allow a few minutes for the ledger to update."
                )
            buttons = [
                language_service.get_translated_button("btn_view_bill", current_lang),
                {"id": "btn_cat_billing", "title": "Billing & Payments"},
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["interactive_buttons"] = buttons
            state["intent"] = "BILLING_AND_PAYMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
            return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id == "btn_insurance":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="BILLING_AND_PAYMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            ins_data = patient_360_service.get_patient_insurance_and_claims(pat_id) if pat_id else {}
            policies = ins_data.get("policies", [])
            claims = ins_data.get("claims", [])

            if policies:
                p_lines = []
                for p in policies:
                    prov = p.get("provider", "Health Insurance")
                    p_num = p.get("policy_number", "N/A")
                    cov = p.get("coverage_amount", 0.0)
                    cov_str = f"₹{int(cov):,}" if cov else "Standard"
                    p_stat = p.get("status", "ACTIVE")
                    p_lines.append(f"• {prov} — Policy: {p_num}\n  Coverage: {cov_str} | Status: {p_stat}")
                pol_str = "\n".join(p_lines)
            else:
                pol_str = "No active health insurance policy currently linked."

            if claims:
                c_lines = []
                for c in claims:
                    c_num = c.get("claim_number", "N/A")
                    c_amt = c.get("claim_amount", 0.0)
                    c_app = c.get("approved_amount", 0.0)
                    c_stat = c.get("claim_status", "SUBMITTED")
                    c_lines.append(f"• Claim #{c_num}: ₹{c_amt:,.0f} (Approved: ₹{c_app:,.0f}) | Status: {c_stat}")
                claim_str = "\n".join(c_lines)
            else:
                claim_str = "No pending or historical claims filed."

            resp = (
                f"🛡️ *Insurance & Cashless Desk*\n\n"
                f"*Linked Policies:*\n{pol_str}\n\n"
                f"*Claims Status:*\n{claim_str}\n\n"
                f"📞 *TPA & Insurance Helpline:* 044 6666 9910\n"
                f"📍 *Location:* Ground Floor, Main Block Counter 4\n"
                f"📧 *TPA Email:* insurance@hospital.com"
            )
            buttons = [
                {"id": "btn_cat_billing", "title": "Billing & Payments"},
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["interactive_buttons"] = buttons
            state["intent"] = "HOSPITAL_INFORMATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HOSPITAL_INFORMATION", state)
            return {"response": resp, "intent": "HOSPITAL_INFORMATION", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id in ("btn_my_documents", "btn_cat_documents"):
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_DOCUMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            disch_list = patient_360_service.get_patient_discharge_summaries(pat_id) if pat_id else []
            d_count = len(disch_list)

            resp = (
                "📑 *Patient Documents & Records*\n\n"
                "Hospital stores authorized electronic records in your Patient 360 folder.\n\n"
                f"• Inpatient Discharge Summaries: {d_count} record(s)\n"
                "• Clinical Diagnoses & Medication Orders\n"
                "• Outpatient Medical Reports\n\n"
                "Select a document type below to view or download:"
            )
            state["interactive_buttons"] = [
                {"id": "btn_cat_discharge", "title": f"Discharge Summaries ({d_count})"},
                {"id": "btn_clinical_records", "title": "Clinical Records"},
                language_service.get_translated_button("btn_my_reports", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "PATIENT_DOCUMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_DOCUMENTS", state)
            return {"response": resp, "intent": "PATIENT_DOCUMENTS", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_cat_discharge":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_DOCUMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            summaries = patient_360_service.get_patient_discharge_summaries(pat_id) if pat_id else []

            if not summaries:
                resp = (
                    "📑 *Discharge Summaries*\n\n"
                    "No inpatient discharge summaries or hospitalization records were found for this patient profile.\n\n"
                    "Discharge summaries are generated by your attending physician upon formal hospital discharge."
                )
                buttons = [
                    {"id": "btn_my_documents", "title": "My Documents"},
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            else:
                resp = (
                    f"📑 *Discharge Summaries ({len(summaries)} found)*\n\n"
                    "Select an admission record below to view or download the authorized summary:"
                )
                buttons = []
                for s in summaries[:5]:
                    s_id = s.get("summary_id") or s.get("id")
                    try:
                        ds_code = f"DS-{int(s_id):04d}"
                    except (ValueError, TypeError):
                        ds_code = f"DS-{s_id}"
                    stat_icon = "Signed" if (s.get("is_approved") or s.get("is_signed")) else "Pending"
                    buttons.append({
                        "id": f"btn_discharge_{s_id}",
                        "title": f"Discharge Summary – {ds_code}",
                        "description": f"Discharge Summary – {ds_code} ({stat_icon})"
                    })
                buttons.append({"id": "btn_my_documents", "title": "My Documents"})
                buttons.append(language_service.get_translated_button("btn_main_menu", current_lang))

            state["interactive_buttons"] = buttons
            state["intent"] = "PATIENT_DOCUMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_DOCUMENTS", state)
            return {"response": resp, "intent": "PATIENT_DOCUMENTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id and btn_id.startswith("btn_discharge_"):
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_DOCUMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            try:
                s_id = int(btn_id.replace("btn_discharge_", "").strip())
            except ValueError:
                s_id = None

            details = patient_360_service.get_discharge_summary_details(s_id, pat_id) if s_id and pat_id else None
            if not details:
                resp = "Access denied or discharge summary record not found for this patient profile."
                buttons = [
                    {"id": "btn_cat_discharge", "title": "Discharge Records"},
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            else:
                try:
                    ds_code = f"DS-{int(s_id):04d}"
                except (ValueError, TypeError):
                    ds_code = f"DS-{s_id}"
                state["selected_discharge_id"] = s_id
                state["selected_discharge_code"] = ds_code
                p_name = details.get("patient_name") or "Patient"
                p_code = details.get("patient_code") or f"P{pat_id}"
                adm_date = str(details.get("admission_date", "N/A"))[:10]
                dis_date = str(details.get("discharge_date", "N/A"))[:10]
                doc_name = details.get("doctor_name") or "Attending Physician"
                diag = details.get("diagnosis") or "Clinical assessment recorded"
                cond = details.get("condition_at_discharge") or "Stable"
                app_stat = details.get("approval_status") or "Approved"
                is_app = details.get("is_approved", True)

                if is_app:
                    status_text = f"✅ *Status: Final & Signed by {doc_name}*"
                    btn_download = {"id": f"btn_send_discharge_pdf_{s_id}", "title": "📄 Download PDF"}
                    buttons = [
                        btn_download,
                        {"id": "btn_cat_discharge", "title": "Discharge List"},
                        language_service.get_translated_button("btn_main_menu", current_lang)
                    ]
                else:
                    status_text = f"⏳ *Status: {app_stat} (Awaiting Doctor Signature)*\n⚠️ This document has not been finalized yet and cannot be issued as a signed summary."
                    buttons = [
                        {"id": "btn_cat_discharge", "title": "Discharge List"},
                        language_service.get_translated_button("btn_main_menu", current_lang)
                    ]

                resp = (
                    f"📋 *Inpatient Discharge Record — {ds_code}*\n\n"
                    f"Record ID: {ds_code}\n"
                    f"Patient: {p_name} ({p_code})\n"
                    f"Admission Date: {adm_date}\n"
                    f"Discharge Date: {dis_date}\n"
                    f"Attending Doctor: {doc_name}\n"
                    f"{status_text}\n\n"
                    f"*Primary Diagnosis:*\n{diag}\n\n"
                    f"*Condition at Discharge:* {cond}"
                )

            state["interactive_buttons"] = buttons
            state["intent"] = "PATIENT_DOCUMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_DOCUMENTS", state)
            return {"response": resp, "intent": "PATIENT_DOCUMENTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id and btn_id.startswith("btn_send_discharge_pdf_"):
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_DOCUMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            try:
                s_id = int(btn_id.replace("btn_send_discharge_pdf_", "").strip())
            except ValueError:
                s_id = None

            details = patient_360_service.get_discharge_summary_details(s_id, pat_id) if s_id and pat_id else None
            if not details:
                resp = "Discharge summary record not found or access denied."
                buttons = [{"id": "btn_cat_discharge", "title": "Discharge List"}, language_service.get_translated_button("btn_main_menu", current_lang)]
                return {"response": resp, "intent": "PATIENT_DOCUMENTS", "language": current_lang, "interactive_buttons": buttons}
            try:
                ds_code = f"DS-{int(s_id):04d}"
            except (ValueError, TypeError):
                ds_code = f"DS-{s_id}"

            if not details.get("is_approved"):
                resp = (
                    f"⏳ *Discharge Summary Pending Approval — {ds_code}*\n\n"
                    f"Record ID: {ds_code}\n"
                    f"This discharge summary is currently marked as *{details.get('approval_status')}*.\n"
                    f"Signed PDF documents can only be exported after formal physician approval."
                )
                buttons = [{"id": "btn_cat_discharge", "title": "Discharge List"}, language_service.get_translated_button("btn_main_menu", current_lang)]
                return {"response": resp, "intent": "PATIENT_DOCUMENTS", "language": current_lang, "interactive_buttons": buttons}

            pdf_path = patient_360_service.generate_discharge_summary_pdf(s_id, pat_id)
            if not pdf_path or not os.path.exists(pdf_path):
                resp = f"Error generating signed discharge summary PDF for {ds_code}. Please contact hospital reception."
                buttons = [{"id": "btn_cat_discharge", "title": "Discharge List"}, language_service.get_translated_button("btn_main_menu", current_lang)]
                return {"response": resp, "intent": "PATIENT_DOCUMENTS", "language": current_lang, "interactive_buttons": buttons}

            resp = (
                f"📄 *Official Discharge Summary PDF — {ds_code}*\n\n"
                f"Record ID: {ds_code}\n"
                f"Patient: {details.get('patient_name')} ({details.get('patient_code')})\n"
                f"Discharge Date: {str(details.get('discharge_date'))[:10]}\n"
                f"Status: Signed & Verified by {details.get('doctor_name')}\n\n"
                f"The authorized discharge summary document ({ds_code}) has been generated and dispatched below."
            )
            buttons = [
                {"id": "btn_cat_discharge", "title": "Discharge Records"},
                {"id": "btn_my_documents", "title": "My Documents"},
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["interactive_buttons"] = buttons
            state["intent"] = "PATIENT_DOCUMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_DOCUMENTS", state)
            return {
                "response": resp,
                "intent": "PATIENT_DOCUMENTS",
                "language": current_lang,
                "media_document": {"path": pdf_path, "filename": f"Discharge_Summary_{ds_code}.pdf", "caption": f"Discharge Summary — {ds_code}"},
                "interactive_buttons": buttons
            }

        elif btn_id == "btn_clinical_records":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_DOCUMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            c_data = patient_360_service.get_patient_clinical_records(pat_id) if pat_id else {}

            diags = c_data.get("diagnoses", [])
            meds = c_data.get("medications", [])
            encs = c_data.get("encounters", []) or c_data.get("admissions", [])

            if diags:
                diag_lines = [f"• {d.get('diagnosis') or d.get('name', 'Condition')} ({d.get('status') or d.get('type', 'Active')})" for d in diags[:4]]
                diag_str = "\n".join(diag_lines)
            else:
                diag_str = "No active chronic diagnoses recorded."

            if meds:
                med_lines = [f"• {m.get('medication_name') or m.get('name', 'Medication')} — {m.get('dosage', '')} ({m.get('instructions') or 'As directed'})" for m in meds[:5]]
                med_str = "\n".join(med_lines)
            else:
                med_str = "No active prescriptions on file."

            if encs:
                enc_lines = [f"• {e.get('type') or 'Inpatient Admission'} on {e.get('date') or e.get('admission_date', '')} ({e.get('status', 'Completed')})" for e in encs[:3]]
                enc_str = "\n".join(enc_lines)
            else:
                enc_str = "No recent outpatient/inpatient visits."

            resp = (
                f"🩺 *Clinical Records & Prescriptions*\n\n"
                f"*Active Diagnoses:*\n{diag_str}\n\n"
                f"*Current Medications:*\n{med_str}\n\n"
                f"*Recent Encounters:*\n{enc_str}\n\n"
                f"Records are verified and synchronized with Hospital Patient 360."
            )
            buttons = [
                language_service.get_translated_button("btn_my_reports", current_lang),
                {"id": "btn_my_documents", "title": "My Documents"},
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["interactive_buttons"] = buttons
            state["intent"] = "PATIENT_DOCUMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_DOCUMENTS", state)
            return {"response": resp, "intent": "PATIENT_DOCUMENTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id == "btn_preadmission":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PRE_ADMISSION")
            if not is_sel:
                return p_res
            resp = (
                "📋 *Pre-Admission Status*\n\n"
                "Status: No active pre-admission form required.\n\n"
                "If you are scheduled for elective surgery or inpatient admission, please bring your ID proof, doctor referral note, and insurance card."
            )
            state["interactive_buttons"] = [language_service.get_translated_button("btn_main_menu", current_lang)]
            state["intent"] = "MY_HEALTH_AND_RECORDS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "MY_HEALTH_AND_RECORDS", state)
            return {"response": resp, "intent": "MY_HEALTH_AND_RECORDS", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_visiting_hours":
            resp = (
                "🕒 *Visiting Hours & Guidelines*\n\n"
                "• OPD Consultations: 08:00 AM - 08:00 PM (Mon - Sat)\n"
                "• In-Patient Ward: 04:00 PM - 07:00 PM Daily\n"
                "• ICU Visiting Hours: 05:00 PM - 06:00 PM (1 Visitor at a time)\n"
                "• 24/7 Emergency & Casualty Service"
            )
            state["interactive_buttons"] = [language_service.get_translated_button("btn_cat_staff", current_lang), language_service.get_translated_button("btn_main_menu", current_lang)]
            state["intent"] = "HOSPITAL_INFORMATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HOSPITAL_INFORMATION", state)
            return {"response": resp, "intent": "HOSPITAL_INFORMATION", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_other_services":
            resp = (
                "🩺 *Hospital Services*\n\n"
                "• 24/7 Multi-Specialty OPD & Inpatient Care\n"
                "• Advanced Diagnostic Lab & 3T MRI Radiology\n"
                "• Emergency, Ambulance & Level-1 Trauma Care\n"
                "• 24/7 Pharmacy & Blood Bank Facilities"
            )
            state["interactive_buttons"] = [language_service.get_translated_button("btn_book_appt", current_lang), language_service.get_translated_button("btn_main_menu", current_lang)]
            state["intent"] = "DOCTORS_AND_SERVICES"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "DOCTORS_AND_SERVICES", state)
            return {"response": resp, "intent": "DOCTORS_AND_SERVICES", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_new_patient":
            return start_new_patient_registration(conversation_code, state, current_lang, reset_identity=True)

        elif btn_id == "btn_doctor_inq":
            resp = (
                "👨‍⚕️ *Doctor Information*\n\n"
                "Our hospital features world-class senior consultants across Cardiology, Orthopedics, Pediatrics, Neurology, Oncology, OPD & Surgery.\n\n"
                "Consultation hours: 08:00 AM – 08:00 PM (Mon–Sat)."
            )
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_find_doctor", current_lang),
                language_service.get_translated_button("btn_book_appt", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "HOSPITAL_INFORMATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HOSPITAL_INFORMATION", state)
            return {"response": resp, "intent": "HOSPITAL_INFORMATION", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_appt_inq":
            resp = (
                "📅 *Appointment Questions*\n\n"
                "Appointments can be booked online or via this assistant. Please bring your Patient ID card, doctor referral (if any), and insurance details on the day of your visit."
            )
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_book_appt", current_lang),
                language_service.get_translated_button("btn_my_appts", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "HOSPITAL_INFORMATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HOSPITAL_INFORMATION", state)
            return {"response": resp, "intent": "HOSPITAL_INFORMATION", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_reg_inq":
            resp = (
                "📑 *Registration & Documents*\n\n"
                "First-time visitors require a valid government photo ID (Aadhaar / Passport / Voter ID). Your digital patient record will be generated automatically upon registration."
            )
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_new_patient", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "HOSPITAL_INFORMATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HOSPITAL_INFORMATION", state)
            return {"response": resp, "intent": "HOSPITAL_INFORMATION", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_billing_inq":
            resp = (
                "💳 *Billing & Insurance Questions*\n\n"
                "We accept UPI, Credit/Debit cards, Net Banking, and Cash. Our Insurance Desk processes cashless authorizations with major insurance providers (Star, ICICI Lombard, HDFC ERGO, Care, etc.)."
            )
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_view_bill", current_lang),
                language_service.get_translated_button("btn_insurance", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "BILLING_AND_PAYMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
            return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_preadm_inq":
            resp = (
                "📋 *Pre-Admission Questions*\n\n"
                "For inpatient admission, please bring your doctor's admission order, ID proof, insurance card, and pre-admission assessment form completed prior to your admission date."
            )
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_preadmission", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "HOSPITAL_INFORMATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HOSPITAL_INFORMATION", state)
            return {"response": resp, "intent": "HOSPITAL_INFORMATION", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_balance":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="BILLING_AND_PAYMENTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            stmt = patient_360_service.get_patient_unified_billing_statement(pat_id) if pat_id else None

            out_val = stmt["summary"]["outstanding_balance"] if stmt else 0.0
            if not stmt or out_val <= 0:
                p_name = stmt["patient"]["name"] if stmt and stmt.get("patient") else "Patient"
                p_code = stmt["patient"]["patient_code"] if stmt and stmt.get("patient") else ""
                resp = (
                    "💰 *Outstanding Balance*\n\n"
                    f"Patient: {p_name} ({p_code})\n"
                    "Outstanding Balance: ₹0\n"
                    "Account Status: Active (Settled)\n\n"
                    "✅ All hospital bills for this account are fully cleared."
                )
                buttons = [
                    language_service.get_translated_button("btn_view_bill", current_lang),
                    language_service.get_translated_button("btn_payment_history", current_lang),
                    {"id": "btn_cat_billing", "title": "Billing Menu"},
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            else:
                p_name = stmt["patient"]["name"]
                p_code = stmt["patient"]["patient_code"]
                summ = stmt["summary"]
                out_str = f"₹{int(out_val):,}" if float(out_val).is_integer() else f"₹{out_val:,.2f}"
                tot_str = f"₹{int(summ['total_billed']):,}" if float(summ['total_billed']).is_integer() else f"₹{summ['total_billed']:,.2f}"
                paid_str = f"₹{int(summ['total_paid']):,}" if float(summ['total_paid']).is_integer() else f"₹{summ['total_paid']:,.2f}"

                resp = (
                    f"💰 *Authoritative Hospital Balance*\n\n"
                    f"Patient: {p_name} ({p_code})\n"
                    f"Total Billed: {tot_str}\n"
                    f"Amount Paid So Far: {paid_str}\n"
                    f"*Verified Outstanding Balance Due:* {out_str}\n\n"
                    f"Select Make Payment below to settle this balance:"
                )
                buttons = [
                    language_service.get_translated_button("btn_pay_bill", current_lang),
                    language_service.get_translated_button("btn_view_bill", current_lang),
                    language_service.get_translated_button("btn_payment_history", current_lang),
                    {"id": "btn_cat_billing", "title": "Billing Menu"},
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]

            state["interactive_buttons"] = buttons
            state["intent"] = "BILLING_AND_PAYMENTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
            return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id == "btn_emergency_route":
            resp = (
                "🚨 *Emergency Route*\n\n"
                "🚨 *Emergency Helpline:* 044 6666 9999\n"
                "📍 *Trauma Care Center:* Ground Floor, Emergency Block, Hospital, Chennai\n"
                "🚑 *Ambulance Service:* 044 6666 9999 / 108\n\n"
                "Our Emergency Response Team has been notified of your location query."
            )
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_talk_staff_exec", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "EMERGENCY"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "EMERGENCY", state)
            return {"response": resp, "intent": "EMERGENCY", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_talk_ai":
            resp = (
                "🎤 *Talk to AI Assistant*\n\n"
                "You can tap the microphone button on your input bar at any time to record a voice message in English, Tamil, Hindi, Telugu, Malayalam, Kannada, or Urdu.\n\n"
                "Our AI Assistant will listen, translate, and respond naturally."
            )
            state["interactive_buttons"] = [language_service.get_translated_button("btn_main_menu", current_lang)]
            state["intent"] = "VOICE_AND_LANGUAGE"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "VOICE_AND_LANGUAGE", state)
            return {"response": resp, "intent": "VOICE_AND_LANGUAGE", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id == "btn_change_language":
            resp = "🌐 *Select Your Language / மொழியைத் தேர்ந்தெடுக்கவும்*\n\nPlease select your preferred language:"
            state["interactive_buttons"] = [
                {"id": "btn_lang_en", "title": "English"},
                {"id": "btn_lang_ta", "title": "தமிழ் (Tamil)"},
                {"id": "btn_lang_hi", "title": "हिंदी (Hindi)"},
                {"id": "btn_lang_te", "title": "తెలుగు (Telugu)"},
                {"id": "btn_lang_ml", "title": "മലയാളം (Malayalam)"},
                {"id": "btn_lang_kn", "title": "ಕನ್ನಡ (Kannada)"},
                {"id": "btn_lang_ur", "title": "اردو (Urdu)"},
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "VOICE_AND_LANGUAGE"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "VOICE_AND_LANGUAGE", state)
            return {"response": resp, "intent": "VOICE_AND_LANGUAGE", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id and btn_id.startswith("btn_lang_"):
            lang_code_map = {
                "btn_lang_en": "ENGLISH",
                "btn_lang_ta": "TAMIL",
                "btn_lang_hi": "HINDI",
                "btn_lang_te": "TELUGU",
                "btn_lang_ml": "MALAYALAM",
                "btn_lang_kn": "KANNADA",
                "btn_lang_ur": "URDU"
            }
            new_lang = lang_code_map.get(btn_id, "ENGLISH")
            state["language"] = new_lang
            resp = language_service.translate_response("LANGUAGE_CHANGED", language=new_lang)
            state["interactive_buttons"] = language_service.get_main_menu_buttons(new_lang)
            state["intent"] = "GREETING"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, new_lang, "GREETING", state)
            return {"response": resp, "intent": "GREETING", "language": new_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id in ("btn_find_doctor", "btn_doctor_avail"):
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT id, department_name FROM departments WHERE status = 'ACTIVE' AND department_name NOT LIKE 'DummyDept%' ORDER BY id ASC LIMIT 5;")
                depts = cur.fetchall()
            finally:
                cur.close()
                conn.close()

            dept_btns = []
            for d_id, d_name in depts:
                dept_btns.append({"id": f"btn_dept_{d_id}", "title": str(d_name)[:24]})
            
            target_intent = "FIND_DOCTOR" if btn_id == "btn_find_doctor" else "DOCTOR_AVAILABILITY"
            prompt_header = "Find a Doctor" if target_intent == "FIND_DOCTOR" else "Doctor Availability"
            resp = f"🏥 *{prompt_header}*\n\nPlease select a department:"
            state["interactive_buttons"] = dept_btns
            state["intent"] = target_intent
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, target_intent, state)
            return {
                "response": resp,
                "intent": target_intent,
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id == "btn_departments":
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT department_name FROM departments WHERE status = 'ACTIVE' AND department_name NOT LIKE 'DummyDept%' ORDER BY department_name ASC;")
                rows = cur.fetchall()
                dept_list = [r[0] for r in rows]
            finally:
                cur.close()
                conn.close()

            dept_str = "\n".join([f"• {d}" for d in dept_list])
            resp = f"🏥 *Hospital Departments*\n\n{dept_str}\n\nWould you like to book an appointment with a specialist?"
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_book_appt", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["intent"] = "HOSPITAL_INFORMATION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HOSPITAL_INFORMATION", state)
            return {
                "response": resp,
                "intent": "HOSPITAL_INFORMATION",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        elif btn_id and btn_id.startswith("btn_select_pat_"):
            target_pid_str = btn_id.replace("btn_select_pat_", "").strip()
            target_pid = int(target_pid_str) if target_pid_str.isdigit() else target_pid_str
            
            w_num = extract_whatsapp_number(conversation_code, state)


            linked_pats = patient_id_service.get_all_patients_by_phone(w_num)
            valid_ids = [p["id"] for p in linked_pats] + [p.get("patient_code") for p in linked_pats if p.get("patient_code")]
            
            # Check DB directly if not found in cache/list due to phone formatting
            if target_pid not in valid_ids and str(target_pid) not in [str(x) for x in valid_ids]:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    p_cond = get_phone_query_condition()
                    p_params = get_phone_query_params(w_num)
                    cur.execute(f"SELECT id FROM patients WHERE (id = %s OR patient_code = %s) AND ({p_cond});", (target_pid if isinstance(target_pid, int) else 0, str(target_pid), *p_params))
                    if cur.fetchone() or sender_owns_patient(cur, conversation_code, target_pid):
                        valid_ids.append(target_pid)
                except Exception:
                    pass
                finally:
                    cur.close()
                    conn.close()

            if target_pid not in valid_ids and str(target_pid) not in [str(x) for x in valid_ids]:
                resp = "Access denied. Selected patient profile is not associated with this WhatsApp number."
                buttons = [language_service.get_translated_button("btn_main_menu", current_lang)]
                return {
                    "success": False,
                    "conversation_id": conversation_code,
                    "language": current_lang,
                    "response": resp,
                    "interactive_buttons": buttons
                }

            state["selected_patient_id"] = target_pid
            state["patient_id"] = target_pid
            state["patient_identification_stage"] = "COMPLETED"
            state["pending_stage"] = None

            # Reset downstream patient-specific context when selecting a profile
            state["payment_context"] = None
            state["bill_id"] = None
            state["bill_patient_id"] = None
            state["bill_patient_name"] = None
            state["bill_patient_code"] = None
            state["bill_reference"] = None
            state["bill_total_amount"] = None
            state["bill_paid_amount"] = None
            state["bill_outstanding_amount"] = None
            state["dependent_patient_id"] = None
            state["dependent_name"] = None
            state["booking_patient_id"] = None
            state["modifying_booking_id"] = None
            state["selected_xray_id"] = None
            state["selected_discharge_id"] = None
            state["selected_report_id"] = None
            if isinstance(state.get("entities"), dict):
                state["entities"]["patient_id"] = target_pid
                state["entities"]["patient_name_override"] = None

            conn = db_config.get_db_connection()
            cur = conn.cursor()
            p_info = None
            try:
                cur.execute(
                    "SELECT id, patient_code, first_name, last_name FROM patients WHERE id = %s OR patient_code = %s;",
                    (target_pid if isinstance(target_pid, int) else (int(target_pid) if str(target_pid).isdigit() else 0), str(target_pid))
                )
                r = cur.fetchone()
                if r:
                    target_pid = r[0]
                    state["selected_patient_id"] = r[0]
                    state["patient_id"] = r[0]
                    p_info = {
                        "id": r[0],
                        "patient_code": r[1],
                        "first_name": r[2],
                        "last_name": r[3],
                        "full_name": format_patient_full_name(r[2], r[3])
                    }
                    cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (r[0], conversation_code))
                    conn.commit()
            except Exception:
                conn.rollback()
            finally:
                cur.close()
                conn.close()

            if p_info:
                state["patient_name"] = p_info["full_name"]
                state.setdefault("entities", {})["patient_id"] = p_info["id"]
                state.setdefault("entities", {})["patient_name"] = p_info["full_name"]

            pending_action = state.get("pending_action_intent")
            state["pending_action_intent"] = None
            state_manager.save_conversation_state(conversation_code, state)

            if pending_action == "AG11_FOLLOWUP":
                pending_btn = state.get("pending_ag11_button_id")
                pending_txt = state.get("pending_ag11_text") or "Selected Patient"
                state["pending_ag11_button_id"] = None
                state["pending_ag11_text"] = None
                state_manager.save_conversation_state(conversation_code, state)

                try:
                    import services.ag11_followup_service as ag11_service
                    eval_res = ag11_service.evaluate_patient_response(
                        patient_id=p_info["id"],
                        raw_text=pending_txt,
                        button_id=pending_btn
                    )
                    if eval_res.get("handled"):
                        resp = eval_res.get("reply_message")
                    else:
                        resp = f"Selected profile: *{p_info['full_name']}* (`{p_info['patient_code']}`).\n\nHow is your recovery progressing today?"
                except Exception as ag11_err:
                    print(f"[AG11_SELECT_PAT_ERR] {ag11_err}")
                    resp = f"Selected profile: *{p_info['full_name']}* (`{p_info['patient_code']}`). Your care team has been updated."

                buttons = [
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
                state["interactive_buttons"] = buttons
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "AG11_FOLLOWUP", state)
                return {
                    "success": True,
                    "conversation_id": conversation_code,
                    "language": current_lang,
                    "intent": "AG11_FOLLOWUP",
                    "response": resp,
                    "interactive_buttons": buttons
                }

            elif pending_action == "BOOK_APPOINTMENT":
                state["booking_stage"] = "AWAITING_SYMPTOM"
                state["previous_question"] = "ask_booking_symptom"
                state["conversation_state"] = "BOOKING_REASON_REQUIRED"
                state["active_workflow"] = "BOOKING"
                state["intent"] = "BOOK_APPOINTMENT"
                state["payment_context"] = "APPOINTMENT_PAYMENT"
                state["interactive_buttons"] = [
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
                resp = f"Selected profile: *{p_info['full_name']}* (`{p_info['patient_code']}`).\n\nPlease describe the reason for your visit or symptoms to book an appointment:"
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
                return {
                    "success": True,
                    "conversation_id": conversation_code,
                    "language": current_lang,
                    "intent": "BOOK_APPOINTMENT",
                    "response": resp,
                    "interactive_buttons": state["interactive_buttons"]
                }
            elif pending_action in ("MY_APPOINTMENTS", "APPOINTMENT_STATUS"):
                return process_agent_message(conversation_code, patient_code, "my appointments", language_override=current_lang)
            elif pending_action == "PATIENT_DOCUMENTS":
                return process_agent_message(conversation_code, patient_code, "show my documents", language_override=current_lang)
            elif pending_action == "PATIENT_REPORTS":
                return process_agent_message(conversation_code, patient_code, "show my reports", language_override=current_lang)
            elif pending_action in ("CANCEL_APPOINTMENT", "CANCEL"):
                return process_agent_message(conversation_code, patient_code, "cancel appointment", language_override=current_lang)
            elif pending_action in ("RESCHEDULE_APPOINTMENT", "RESCHEDULE"):
                return process_agent_message(conversation_code, patient_code, "reschedule appointment", language_override=current_lang)
            elif pending_action in ("BILLING_AND_PAYMENTS", "BILLING", "PAYMENT"):
                return process_agent_message(conversation_code, patient_code, "show my bill", language_override=current_lang)
            elif pending_action == "PRE_ADMISSION":
                return process_agent_message(conversation_code, patient_code, "pre-admission", language_override=current_lang)
            elif pending_action in ("PROFILE_UPDATE", "PATIENT_DETAILS_UPDATE", "CHANGE_PROFILE"):
                return process_agent_message(conversation_code, patient_code, "change profile", language_override=current_lang)
            
            return build_patient_profile_response(conversation_code, state, current_lang)

        elif btn_id == "btn_switch_patient":
            return handle_switch_patient_flow(conversation_code, state, current_lang)

        elif btn_id in ("btn_my_profile", "btn_view_profile"):
            state["profile_update_field"] = None
            state["profile_update_stage"] = None
            return build_patient_profile_response(conversation_code, state, current_lang)

        elif btn_id == "btn_change_profile":
            resp = "What would you like to update?"
            chg_buttons = [
                language_service.get_translated_button("btn_update_name", current_lang),
                language_service.get_translated_button("btn_update_dob", current_lang),
                language_service.get_translated_button("btn_update_gender", current_lang),
                language_service.get_translated_button("btn_update_phone", current_lang),
                language_service.get_translated_button("btn_back_profile", current_lang)
            ]
            state["profile_update_stage"] = "SELECT_FIELD"
            state["interactive_buttons"] = chg_buttons
            state["intent"] = "PATIENT_PROFILE"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_PROFILE", state)
            return {
                "response": resp,
                "intent": "PATIENT_PROFILE",
                "language": current_lang,
                "interactive_buttons": chg_buttons
            }

        elif btn_id == "btn_update_name":
            state["profile_update_field"] = "NAME"
            state["profile_update_stage"] = "AWAITING_NEW_VALUE"
            state["intent"] = "PATIENT_PROFILE"
            resp = "Please enter your updated full name."
            chg_buttons = [language_service.get_translated_button("btn_back_profile", current_lang)]
            state["interactive_buttons"] = chg_buttons
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_PROFILE", state)
            return {
                "response": resp,
                "intent": "PATIENT_PROFILE",
                "language": current_lang,
                "interactive_buttons": chg_buttons
            }

        elif btn_id == "btn_update_dob":
            state["profile_update_field"] = "DOB"
            state["profile_update_stage"] = "AWAITING_NEW_VALUE"
            state["intent"] = "PATIENT_PROFILE"
            resp = "Please enter your updated date of birth (e.g. DD/MM/YYYY or YYYY-MM-DD):"
            chg_buttons = [language_service.get_translated_button("btn_back_profile", current_lang)]
            state["interactive_buttons"] = chg_buttons
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_PROFILE", state)
            return {
                "response": resp,
                "intent": "PATIENT_PROFILE",
                "language": current_lang,
                "interactive_buttons": chg_buttons
            }

        elif btn_id == "btn_update_gender":
            state["profile_update_field"] = "GENDER"
            state["profile_update_stage"] = "AWAITING_NEW_VALUE"
            state["intent"] = "PATIENT_PROFILE"
            resp = "Please select your gender:"
            chg_buttons = [
                language_service.get_translated_button("btn_g_male", current_lang),
                language_service.get_translated_button("btn_g_female", current_lang),
                language_service.get_translated_button("btn_g_other", current_lang),
                language_service.get_translated_button("btn_back_profile", current_lang)
            ]
            state["interactive_buttons"] = chg_buttons
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_PROFILE", state)
            return {
                "response": resp,
                "intent": "PATIENT_PROFILE",
                "language": current_lang,
                "interactive_buttons": chg_buttons
            }

        elif btn_id == "btn_update_phone":
            state["profile_update_field"] = "PHONE"
            state["profile_update_stage"] = "AWAITING_NEW_VALUE"
            state["intent"] = "PATIENT_PROFILE"
            resp = "Please enter your updated 10-digit phone number:"
            chg_buttons = [language_service.get_translated_button("btn_back_profile", current_lang)]
            state["interactive_buttons"] = chg_buttons
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_PROFILE", state)
            return {
                "response": resp,
                "intent": "PATIENT_PROFILE",
                "language": current_lang,
                "interactive_buttons": chg_buttons
            }

        elif btn_id in ("btn_back_profile",):
            state["profile_update_field"] = None
            state["profile_update_stage"] = None
            return build_patient_profile_response(conversation_code, state, current_lang)

        elif btn_id == "btn_talk_staff_exec":
            state["escalated"] = True
            state["intent"] = "HUMAN_ESCALATION"
            resp = language_service.get_talk_to_staff_contact_response(current_lang)
            state["interactive_buttons"] = []
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HUMAN_ESCALATION", state)
            return {
                "response": resp,
                "intent": "HUMAN_ESCALATION",
                "language": current_lang,
                "interactive_buttons": []
            }

        elif btn_id in ("btn_continue_ai", "btn_main_menu"):
            resp = "Welcome back! How can I help you today?"
            state["interactive_buttons"] = language_service.get_main_menu_buttons(current_lang)
            state["intent"] = "GREETING"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "GREETING", state)
            return {
                "response": resp,
                "intent": "GREETING",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"],
                "has_welcome_image": True,
                "welcome_image": "/welcome_banner.jpg"
            }

        elif btn_id == "btn_book_appt":
            w_num = conversation_code.replace("WA_", "").split("_")[0]
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
                r = cur.fetchone()
                if r and r[0]:
                    w_num = r[0]
            finally:
                cur.close()
                conn.close()

            all_pats = patient_id_service.get_all_patients_by_phone(w_num)
            if len(all_pats) > 1 and not state.get("selected_patient_id"):
                return prompt_patient_selection(conversation_code, state, current_lang, action_intent="BOOK_APPOINTMENT")

            # Clear any stale booking state so we always start fresh
            state["booking_stage"] = "AWAITING_SYMPTOM"
            state["previous_question"] = "ask_booking_symptom"
            state["confirmation_pending"] = False
            state["change_pending"] = False
            state["change_pending_field"] = None
            state["conversation_state"] = "BOOKING_REASON_REQUIRED"
            state["department_name"] = None
            state["doctor_name"] = None
            state["booking_id"] = None
            state["appointment_id"] = None
            state["selected_booking_id"] = None
            state["payment_id"] = None
            state["payment_reference"] = None
            state["payment_status"] = None
            state["active_workflow"] = "BOOKING"
            state["intent"] = "BOOK_APPOINTMENT"
            # Explicitly reset dependent/relationship context (Bug 1 fix)
            state["booking_for"] = "SELF"
            state["appointment_for"] = "SELF"
            state["appointment_subject"] = "SELF"
            state["patient_relationship"] = None
            state["dependent_patient_id"] = None
            state["dependent_name"] = None
            state["dependent_collected"] = False
            eff_pid = state.get("selected_patient_id") or state.get("patient_id") or state.get("primary_patient_id")
            if eff_pid:
                state["patient_id"] = eff_pid
                state.setdefault("entities", {})["patient_id"] = eff_pid
            # Clear stale entities
            ents = state.setdefault("entities", {})
            ents["doctor_id"] = None
            ents["department_id"] = None
            ents["reason"] = None
            ents["symptoms"] = []
            ents["appointment_date"] = None
            ents["appointment_time"] = None
            ents["booking_id"] = None
            ents["appointment_id"] = None

            resp = language_service.translate_response("ASK_BOOKING_REASON", current_lang)
            state["interactive_buttons"] = []
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
            return {
                "response": resp,
                "intent": "BOOK_APPOINTMENT",
                "language": current_lang,
                "interactive_buttons": []
            }
        elif btn_id == "btn_hosp_info":
            resp = (
                "🏥 *Hospital Information*\n\n"
                "Hospital is a 300-bed multi-super-specialty hospital in Chennai providing 24/7 emergency care and OPD consultations.\n\n"
                "📍 *Address:* #46D, Jawaharlal Nehru Road, 200 Feet Ring Road, Chennai – 600 099\n"
                "📞 *General Enquiries:* 044 6666 9910\n"
                "🚨 *24/7 Emergency Helpline:* 044 6666 9999\n"
                "📧 *Email:* info@hospital.com\n"
                "🌐 *Website:* https://hospital.com/\n\n"
                "Key Specialties include Cardiology, Oncology, Critical Care, Pediatrics, Orthopedics, Radiology, Nephrology, Neurology, Gynecology, Emergency & Trauma Care, Urology, Dermatology, Pulmonology, Diabetology, Neurosurgery, Plastic Surgery, etc."
            )
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_book_appt", current_lang),
                language_service.get_translated_button("btn_cat_doctors", current_lang),
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "HOSPITAL_INFORMATION", state)
            return {
                "response": resp,
                "intent": "HOSPITAL_INFORMATION",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }
        elif btn_id == "btn_my_appts":
            w_num = conversation_code.replace("WA_", "").split("_")[0]
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
                r = cur.fetchone()
                if r and r[0]:
                    w_num = r[0]
            finally:
                cur.close()
                conn.close()

            all_pats = patient_id_service.get_all_patients_by_phone(w_num)
            if len(all_pats) > 1 and not state.get("selected_patient_id"):
                return prompt_patient_selection(conversation_code, state, current_lang, action_intent="MY_APPOINTMENTS")

            pat_id = state.get("selected_patient_id") or state.get("dependent_patient_id") or state.get("patient_id") or state.get("primary_patient_id")
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            appts = []
            try:
                cur.execute("""
                    SELECT a.id, a.booking_id, a.appointment_date, a.appointment_time, a.status,
                           d.display_name AS doctor_name, dept.department_name, p.first_name, p.last_name
                    FROM appointments a
                    JOIN doctors d ON a.doctor_id = d.id
                    LEFT JOIN departments dept ON d.department_id = dept.id
                    JOIN patients p ON a.patient_id = p.id
                    WHERE (a.patient_id = %s OR a.patient_id IN (SELECT id FROM patients WHERE guardian_patient_id = %s))
                    ORDER BY a.appointment_date DESC, a.appointment_time DESC;
                """, (pat_id, pat_id))
                appts = cur.fetchall()
            finally:
                cur.close()
                conn.close()

            if appts:
                appt_buttons = []
                summary_lines = []
                for a in appts:
                    a_id, b_id, a_date, a_time, a_stat, doc_n, dept_n, p_fn, p_ln = a
                    d_str = a_date.strftime("%d %b %Y") if hasattr(a_date, "strftime") else str(a_date)[:10]
                    t_str = format_time_12h(a_time)
                    btn_title = f"{d_str[:6]} - {doc_n}"[:20]
                    appt_buttons.append({"id": f"btn_appt_{a_id}", "title": btn_title})
                    trans_dept = language_service.get_translated_department_name(dept_n or "General Medicine", current_lang)
                    date_lbl = "📅 தேதி" if current_lang == "TAMIL" else "📅 तारीख" if current_lang == "HINDI" else "📅 తేదీ" if current_lang == "TELUGU" else "📅 തീയതി" if current_lang == "MALAYALAM" else "📅 ದಿನಾಂಕ" if current_lang == "KANNADA" else "📅 تاریخ" if current_lang == "URDU" else "📅 Date"
                    time_lbl = "🕘 நேரம்" if current_lang == "TAMIL" else "🕘 समय" if current_lang == "HINDI" else "🕘 సమయం" if current_lang == "TELUGU" else "🕘 സമയം" if current_lang == "MALAYALAM" else "🕘 സമയം" if current_lang == "KANNADA" else "🕘 وقت" if current_lang == "URDU" else "🕘 Time"
                    summary_lines.append(f"• *{doc_n}* ({trans_dept})\n  {date_lbl}: {d_str}\n  {time_lbl}: {t_str}\n  ID: `{b_id}`")
                appt_buttons.append(language_service.get_translated_button("btn_main_menu", current_lang))
                appts_text = "\n\n".join(summary_lines)
                header_txt = language_service.get_my_appointments_header(is_dependent=False, is_single=(len(appts)==1), language=current_lang)
                prompt_txt = "விவரங்களைப் பார்க்க, ரத்து செய்ய அல்லது மாற்ற கீழே உள்ள அப்பாயிண்ட்மெண்ட்டைத் தேர்ந்தெடுக்கவும்:" if current_lang == "TAMIL" else "विवरण देखने, रद्द करने या पुनर्निर्धारित करने के लिए नीचे एक अपॉइंटमेंट चुनें:" if current_lang == "HINDI" else "మరిన్ని వివరాలు చూడటానికి లేదా రద్దు చేయడానికి అపాయింట్‌మెంట్‌ను ఎంచుకోండి:" if current_lang == "TELUGU" else "വിശദാംശങ്ങൾ കാണാനോ റദ്ദാക്കാനോ താഴെയുള്ള അപ്പോയിന്റ്മെന്റ് തിരഞ്ഞെടുക്കുക:" if current_lang == "MALAYALAM" else "ವಿವರಗಳನ್ನು ನೋಡಲು ಅಥವಾ ರದ್ದುಗೊಳಿಸಲು ಕೆಳಗಿನ ಅಪಾಯಿಂಟ್‌ಮೆಂಟ್ ಆಯ್ಕೆಮಾಡಿ:" if current_lang == "KANNADA" else "تفصیلات دیکھنے یا منسوخ کرنے کے لیے نیچے دی گئی اپائنٹمنٹ کا انتخاب کریں:" if current_lang == "URDU" else "Please select an appointment below to view details, cancel, or reschedule:"
                resp = f"{header_txt}\n{appts_text}\n\n{prompt_txt}"
                state["interactive_buttons"] = appt_buttons
            else:
                resp = language_service.get_no_appointments_message(is_dependent=False, language=current_lang)
                state["interactive_buttons"] = [
                    language_service.get_translated_button("btn_book_appt", current_lang),
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            state["intent"] = "APPOINTMENT_STATUS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "APPOINTMENT_STATUS", state)
            return {
                "response": resp,
                "intent": "APPOINTMENT_STATUS",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }
        elif btn_id == "btn_cancel_appt" and state.get("confirmation_pending"):
            # "Cancel Appointment" on the booking confirmation card abandons the draft;
            # it must not open the cancel-an-existing-appointment flow.
            resp, buttons = discard_pending_booking(state)
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
            return {
                "response": resp,
                "intent": "BOOK_APPOINTMENT",
                "language": current_lang,
                "interactive_buttons": buttons
            }
        elif btn_id == "btn_cancel_appt":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="CANCEL_APPOINTMENT")
            if not is_sel:
                return p_res
            pat_id = state.get("dependent_patient_id") or state.get("patient_id") or state.get("primary_patient_id")
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            appts = []
            try:
                cur.execute("""
                    SELECT a.id, a.booking_id, a.appointment_date, a.appointment_time, a.status,
                           d.display_name AS doctor_name, dept.department_name
                    FROM appointments a
                    JOIN doctors d ON a.doctor_id = d.id
                    JOIN departments dept ON d.department_id = dept.id
                    WHERE a.patient_id = %s 
                      AND a.status NOT IN ('CANCELLED', 'COMPLETED', 'NO_SHOW', 'RESCHEDULED')
                      AND (a.appointment_date > CURRENT_DATE OR (a.appointment_date = CURRENT_DATE AND a.appointment_time >= CURRENT_TIME))
                    ORDER BY a.appointment_date ASC, a.appointment_time ASC LIMIT 5;
                """, (pat_id,))
                appts = cur.fetchall()
            finally:
                cur.close()
                conn.close()

            if appts:
                appt_buttons = []
                for a in appts:
                    a_id, b_id, a_date, a_time, a_stat, doc_n, dept_n = a
                    d_str = a_date.strftime("%d %b") if hasattr(a_date, "strftime") else str(a_date)[:10]
                    btn_title = f"Cancel {b_id}"[:24]
                    appt_buttons.append({"id": f"btn_cancel_existing_{a_id}", "title": btn_title})
                appt_buttons.append(language_service.get_translated_button("btn_main_menu", current_lang))
                resp = "📅 *Cancel Appointment*\n\nPlease select an upcoming appointment you would like to cancel:"
                state["interactive_buttons"] = appt_buttons
            else:
                resp = "You don't have any upcoming appointments to cancel."
                state["interactive_buttons"] = [
                    language_service.get_translated_button("btn_book_appt", current_lang),
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            state["intent"] = "CANCEL_APPOINTMENT"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "CANCEL_APPOINTMENT", state)
            return {
                "response": resp,
                "intent": "CANCEL_APPOINTMENT",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }
        elif btn_id == "btn_reschedule_appt":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="RESCHEDULE_APPOINTMENT")
            if not is_sel:
                return p_res
            pat_id = state.get("dependent_patient_id") or state.get("patient_id") or state.get("primary_patient_id")
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            appts = []
            try:
                cur.execute("""
                    SELECT a.id, a.booking_id, a.appointment_date, a.appointment_time, a.status,
                           d.display_name AS doctor_name, dept.department_name
                    FROM appointments a
                    JOIN doctors d ON a.doctor_id = d.id
                    JOIN departments dept ON d.department_id = dept.id
                    WHERE a.patient_id = %s 
                      AND a.status NOT IN ('CANCELLED', 'COMPLETED', 'NO_SHOW', 'RESCHEDULED')
                      AND (a.appointment_date > CURRENT_DATE OR (a.appointment_date = CURRENT_DATE AND a.appointment_time >= CURRENT_TIME))
                    ORDER BY a.appointment_date ASC, a.appointment_time ASC LIMIT 5;
                """, (pat_id,))
                appts = cur.fetchall()
            finally:
                cur.close()
                conn.close()

            if appts:
                appt_buttons = []
                for a in appts:
                    a_id, b_id, a_date, a_time, a_stat, doc_n, dept_n = a
                    d_str = a_date.strftime("%d %b") if hasattr(a_date, "strftime") else str(a_date)[:10]
                    btn_title = f"Reschedule {b_id}"[:24]
                    appt_buttons.append({"id": f"btn_reschedule_existing_{a_id}", "title": btn_title})
                appt_buttons.append(language_service.get_translated_button("btn_main_menu", current_lang))
                resp = "📅 *Reschedule Appointment*\n\nPlease select an upcoming appointment you would like to reschedule:"
                state["interactive_buttons"] = appt_buttons
            else:
                resp = "You don't have any upcoming appointments to reschedule."
                state["interactive_buttons"] = [
                    language_service.get_translated_button("btn_book_appt", current_lang),
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            state["intent"] = "RESCHEDULE_APPOINTMENT"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "RESCHEDULE_APPOINTMENT", state)
            return {
                "response": resp,
                "intent": "RESCHEDULE_APPOINTMENT",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }
        elif btn_id == "btn_my_reports":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_REPORTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            rep_summary = patient_360_service.get_patient_authorized_reports(pat_id) if pat_id else {}

            x_count = rep_summary.get("xray_count") if "xray_count" in rep_summary else len(rep_summary.get("xrays", []))
            l_count = rep_summary.get("lab_count") if "lab_count" in rep_summary else len(rep_summary.get("lab_reports", []))
            d_count = rep_summary.get("discharge_count") if "discharge_count" in rep_summary else len(rep_summary.get("discharge_summaries", []))

            resp = (
                "📋 *My Health Reports*\n\n"
                "Available authorized clinical records in Patient 360:\n\n"
                f"• X-Ray & Radiology Scans: {x_count} available\n"
                f"• Diagnostic Lab Reports: {l_count} available\n"
                f"• Discharge Summaries: {d_count} available\n\n"
                "Select a category below to explore:"
            )
            buttons = [
                {"id": "btn_cat_xrays", "title": f"X-Ray & Scans ({x_count})"},
                {"id": "btn_cat_lab_reports", "title": f"Lab Reports ({l_count})"},
                {"id": "btn_cat_discharge", "title": f"Discharge ({d_count})"},
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["interactive_buttons"] = buttons
            state["intent"] = "PATIENT_REPORTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_REPORTS", state)
            return {"response": resp, "intent": "PATIENT_REPORTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id == "btn_cat_xrays":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_REPORTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            scans = patient_360_service.get_patient_xray_scans(pat_id) if pat_id else []

            if not scans:
                resp = (
                    "🩻 *X-Ray & Radiology Records*\n\n"
                    "No X-ray or radiology records are available for this patient profile.\n\n"
                    "If you recently had imaging performed, please allow time for radiologist verification and upload."
                )
                buttons = [
                    language_service.get_translated_button("btn_my_reports", current_lang),
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            else:
                resp = (
                    f"🩻 *X-Ray & Radiology Scans ({len(scans)} found)*\n\n"
                    "Select a scan below to view details, radiology report, or high-resolution image:"
                )
                buttons = []
                for s in scans[:5]:
                    s_id = s.get("scan_id") or s.get("id")
                    xray_code = f"XRAY-{int(s_id):04d}" if str(s_id).isdigit() else f"XRAY-{s_id}"
                    bp = (s.get("body_part") or s.get("body_region") or "Chest").strip().title()
                    d_str = str(s.get("date") or s.get("scan_date") or "Recent").strip()
                    if hasattr(d_str, "strftime"):
                        d_str = d_str.strftime("%d-%b-%Y")
                    elif isinstance(d_str, str) and " " in d_str and len(d_str) >= 10:
                        try:
                            d_str = datetime.datetime.strptime(d_str[:11].strip(), "%d %b %Y").strftime("%d-%b-%Y")
                        except Exception:
                            d_str = d_str[:10].replace(" ", "-")
                    scan_label = f"{xray_code} | {bp} | {d_str}"
                    buttons.append({
                        "id": f"btn_xray_{s_id}",
                        "title": scan_label,
                        "description": scan_label
                    })
                buttons.append(language_service.get_translated_button("btn_my_reports", current_lang))
                buttons.append(language_service.get_translated_button("btn_main_menu", current_lang))

            state["interactive_buttons"] = buttons
            state["intent"] = "PATIENT_REPORTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_REPORTS", state)
            return {"response": resp, "intent": "PATIENT_REPORTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id and btn_id.startswith("btn_xray_"):
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_REPORTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            try:
                scan_id = int(btn_id.replace("btn_xray_", "").strip())
            except ValueError:
                scan_id = None

            scan = patient_360_service.get_xray_scan_details(scan_id, pat_id) if scan_id and pat_id else None
            if not scan:
                resp = "Access denied or X-ray record not found for this patient profile."
                buttons = [
                    {"id": "btn_cat_xrays", "title": "X-Ray List"},
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            else:
                xray_code = f"XRAY-{int(scan_id):04d}" if str(scan_id).isdigit() else f"XRAY-{scan_id}"
                state["selected_xray_id"] = scan_id
                state["selected_xray_code"] = xray_code
                reg = (scan.get("body_region") or scan.get("body_part") or "Chest").strip().title()
                mod = scan.get("modality") or "X-Ray"
                dt = str(scan.get("scan_date") or scan.get("created_at") or "N/A").strip()
                if hasattr(dt, "strftime"):
                    dt = dt.strftime("%d-%b-%Y")
                elif isinstance(dt, str) and " " in dt and len(dt) >= 10:
                    try:
                        dt = datetime.datetime.strptime(dt[:11].strip(), "%d %b %Y").strftime("%d-%b-%Y")
                    except Exception:
                        dt = dt[:10].replace(" ", "-")
                stat = scan.get("status") or scan.get("review_status") or "Completed"
                rad = scan.get("radiologist_name") or scan.get("reviewed_by") or "Radiology Department"
                has_img = scan.get("has_image")
                has_rep = bool(scan.get("scan_report") or scan.get("findings"))

                img_status_text = "✅ Digital Image Available" if has_img else "⚠️ Digital Image Not Available (Report Only)"

                resp = (
                    f"🩻 *Radiology Examination — {xray_code}*\n\n"
                    f"Record ID: {xray_code}\n"
                    f"Anatomical Region: {reg}\n"
                    f"Modality: {mod}\n"
                    f"Patient ID: P{pat_id}\n"
                    f"Examination Date: {dt}\n"
                    f"Radiologist: {rad}\n"
                    f"Status: {stat}\n"
                    f"{img_status_text}\n\n"
                    f"Choose an option below to view report or download image:"
                )

                buttons = []
                if has_img:
                    buttons.append({"id": f"btn_send_xray_image_{scan_id}", "title": "📸 Send X-Ray Image"})
                if has_rep:
                    buttons.append({"id": f"btn_view_rad_report_{scan_id}", "title": "📄 Radiology Report"})
                buttons.append({"id": "btn_cat_xrays", "title": "All X-Rays"})
                buttons.append(language_service.get_translated_button("btn_main_menu", current_lang))

            state["interactive_buttons"] = buttons
            state["intent"] = "PATIENT_REPORTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_REPORTS", state)
            return {"response": resp, "intent": "PATIENT_REPORTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id and btn_id.startswith("btn_send_xray_image_"):
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_REPORTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            try:
                scan_id = int(btn_id.replace("btn_send_xray_image_", "").strip())
            except ValueError:
                scan_id = None

            scan = patient_360_service.get_xray_scan_details(scan_id, pat_id) if scan_id and pat_id else None
            if not scan:
                resp = "Access denied or X-ray record not found for this patient profile."
                buttons = [{"id": "btn_cat_xrays", "title": "X-Ray List"}, language_service.get_translated_button("btn_main_menu", current_lang)]
                return {"response": resp, "intent": "PATIENT_REPORTS", "language": current_lang, "interactive_buttons": buttons}

            img_bytes = patient_360_service.get_xray_image_bytes(scan_id, pat_id)
            if not img_bytes:
                resp = (
                    "⚠️ *Image File Not Available*\n\n"
                    "The radiology report is available for this examination, but the digital X-ray image is not available through the current system."
                )
                buttons = [
                    {"id": f"btn_view_rad_report_{scan_id}", "title": "View Radiology Report"},
                    {"id": "btn_cat_xrays", "title": "All X-Rays"},
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
                return {"response": resp, "intent": "PATIENT_REPORTS", "language": current_lang, "interactive_buttons": buttons}

            # Save to scratch directory
            scratch_dir = os.path.join(backend_dir, "scratch")
            os.makedirs(scratch_dir, exist_ok=True)
            img_path = os.path.join(scratch_dir, f"xray_scan_{scan_id}.png")
            with open(img_path, "wb") as f_img:
                f_img.write(img_bytes)

            xray_code = f"XRAY-{int(scan_id):04d}" if str(scan_id).isdigit() else f"XRAY-{scan_id}"
            reg = (scan.get("body_region") or scan.get("body_part") or "Chest").strip().title()
            dt = str(scan.get("scan_date") or scan.get("created_at") or "N/A").strip()
            if hasattr(dt, "strftime"):
                dt = dt.strftime("%d-%b-%Y")
            elif isinstance(dt, str) and " " in dt and len(dt) >= 10:
                try:
                    dt = datetime.datetime.strptime(dt[:11].strip(), "%d %b %Y").strftime("%d-%b-%Y")
                except Exception:
                    dt = dt[:10].replace(" ", "-")

            resp = (
                f"📸 *Authorized X-Ray Image — {xray_code}*\n\n"
                f"Record ID: {xray_code}\n"
                f"Region: {reg}\n"
                f"Patient ID: P{pat_id}\n"
                f"Examination Date: {dt}\n"
                f"Status: {scan.get('status', 'Verified')}\n\n"
                f"The verified high-resolution X-ray image ({xray_code}) has been dispatched below."
            )
            buttons = [
                {"id": f"btn_view_rad_report_{scan_id}", "title": "📄 Radiology Report"},
                {"id": "btn_cat_xrays", "title": "All X-Rays"},
                language_service.get_translated_button("btn_main_menu", current_lang)
            ]
            state["interactive_buttons"] = buttons
            state["intent"] = "PATIENT_REPORTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_REPORTS", state)
            return {
                "response": resp,
                "intent": "PATIENT_REPORTS",
                "language": current_lang,
                "media_image": {"path": img_path, "filename": f"XRay_{xray_code}_{reg}.png", "caption": f"X-Ray Image — {xray_code} | {reg}"},
                "interactive_buttons": buttons
            }

        elif btn_id and btn_id.startswith("btn_view_rad_report_"):
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_REPORTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            try:
                scan_id = int(btn_id.replace("btn_view_rad_report_", "").strip())
            except ValueError:
                scan_id = None

            scan = patient_360_service.get_xray_scan_details(scan_id, pat_id) if scan_id and pat_id else None
            if not scan:
                resp = "Access denied or radiology report not found for this patient profile."
                buttons = [{"id": "btn_cat_xrays", "title": "X-Ray List"}, language_service.get_translated_button("btn_main_menu", current_lang)]
                return {"response": resp, "intent": "PATIENT_REPORTS", "language": current_lang, "interactive_buttons": buttons}

            xray_code = f"XRAY-{int(scan_id):04d}" if str(scan_id).isdigit() else f"XRAY-{scan_id}"
            reg = (scan.get("body_region") or scan.get("body_part") or "Chest").strip().title()
            dt = str(scan.get("scan_date") or scan.get("created_at") or "N/A").strip()
            if hasattr(dt, "strftime"):
                dt = dt.strftime("%d-%b-%Y")
            elif isinstance(dt, str) and " " in dt and len(dt) >= 10:
                try:
                    dt = datetime.datetime.strptime(dt[:11].strip(), "%d %b %Y").strftime("%d-%b-%Y")
                except Exception:
                    dt = dt[:10].replace(" ", "-")
            findings = scan.get("findings") or "No acute abnormality detected."
            impression = scan.get("scan_report") or "Normal study."
            rad = scan.get("radiologist_name") or scan.get("reviewed_by") or "Radiology Department"

            resp = (
                f"📄 *Radiology Report — {xray_code}*\n\n"
                f"Record ID: {xray_code}\n"
                f"Examination: {reg} X-Ray\n"
                f"Patient ID: P{pat_id}\n"
                f"Date of Study: {dt}\n"
                f"Radiologist: {rad}\n"
                f"Status: {scan.get('status', 'Completed')}\n\n"
                f"*Clinical Findings:*\n{findings}\n\n"
                f"*Impression:*\n{impression}"
            )
            buttons = []
            if scan.get("has_image"):
                buttons.append({"id": f"btn_send_xray_image_{scan_id}", "title": "📸 Send X-Ray Image"})
            buttons.append({"id": "btn_cat_xrays", "title": "All X-Rays"})
            buttons.append(language_service.get_translated_button("btn_main_menu", current_lang))

            state["interactive_buttons"] = buttons
            state["intent"] = "PATIENT_REPORTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_REPORTS", state)
            return {"response": resp, "intent": "PATIENT_REPORTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id == "btn_cat_lab_reports":
            is_sel, p_res = ensure_patient_selected(conversation_code, state, current_lang, action_intent="PATIENT_REPORTS")
            if not is_sel:
                return p_res
            pat_id = state.get("selected_patient_id") or state.get("patient_id")
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            reports = []
            try:
                cur.execute("""
                    SELECT id, report_reference, report_type, report_title, report_date, status, summary
                    FROM patient_reports
                    WHERE patient_id = %s AND UPPER(status) IN ('AVAILABLE', 'COMPLETED', 'READY', 'ACTIVE')
                    ORDER BY report_date DESC LIMIT 5;
                """, (pat_id,))
                reports = cur.fetchall()
            finally:
                cur.close()
                conn.close()

            if reports:
                report_buttons = []
                for r in reports:
                    r_id, r_ref, r_type, r_title, r_date, r_status, r_sum = r
                    d_str = r_date.strftime("%d %b") if hasattr(r_date, "strftime") else str(r_date)[:10]
                    title_btn = f"{r_title} — {d_str}"[:24]
                    report_buttons.append({"id": f"btn_report_{r_id}", "title": title_btn})
                report_buttons.append(language_service.get_translated_button("btn_my_reports", current_lang))
                report_buttons.append(language_service.get_translated_button("btn_main_menu", current_lang))
                resp = "📄 *Diagnostic Lab Reports*\n\nPlease select a report to view details:"
                state["interactive_buttons"] = report_buttons
            else:
                resp = "No diagnostic lab reports were found for this patient profile.\n\nIf you recently had lab tests done, please allow 24–48 hours for reports to be uploaded to your patient record."
                state["interactive_buttons"] = [
                    language_service.get_translated_button("btn_my_reports", current_lang),
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
            state["intent"] = "PATIENT_REPORTS"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_REPORTS", state)
            return {"response": resp, "intent": "PATIENT_REPORTS", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        elif btn_id and btn_id.startswith("btn_report_"):
            try:
                rep_id = int(btn_id.split("btn_report_")[1])
            except (ValueError, IndexError):
                rep_id = None
            pat_id = state.get("dependent_patient_id") or state.get("patient_id") or state.get("primary_patient_id")
            if rep_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                r_row = None
                try:
                    cur.execute("""
                        SELECT r.report_reference, r.report_type, r.report_title, r.report_date, r.status, r.summary,
                               d.display_name AS doctor_name, dept.department_name
                        FROM patient_reports r
                        LEFT JOIN doctors d ON r.doctor_id = d.id
                        LEFT JOIN departments dept ON r.department_id = dept.id
                        WHERE r.id = %s AND r.patient_id = %s;
                    """, (rep_id, pat_id))
                    r_row = cur.fetchone()
                finally:
                    cur.close()
                    conn.close()
                if r_row:
                    r_ref, r_type, r_title, r_date, r_status, r_sum, doc_name, dept_name = r_row
                    d_str = r_date.strftime("%d %b %Y") if hasattr(r_date, "strftime") else str(r_date)[:10]
                    resp = (
                        f"📄 *{r_title}*\n\n"
                        f"Report ID: {r_ref}\n"
                        f"Date: {d_str}\n"
                        f"Department: {dept_name or 'General'}\n"
                        f"Doctor: {doc_name or 'Hospital Desk'}\n"
                        f"Status: {r_status}\n\n"
                        f"*Summary:*\n{r_sum or 'Report available in patient record.'}\n\n"
                        f"What would you like to do?"
                    )
                    buttons = [
                        language_service.get_translated_button("btn_my_reports", current_lang),
                        language_service.get_translated_button("btn_main_menu", current_lang)
                    ]
                    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_REPORTS", state)
                    return {"response": resp, "intent": "PATIENT_REPORTS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id in ["btn_pay_gpay", "btn_pay_phonepe", "btn_pay_paytm", "btn_pay_upi", "btn_pay_netbanking"]:
            p_context = state.get("payment_context")
            method_map = {
                "btn_pay_gpay": ("GPAY", "GPay"),
                "btn_pay_phonepe": ("PHONEPE", "PhonePe"),
                "btn_pay_paytm": ("PAYTM", "Paytm"),
                "btn_pay_upi": ("UPI", "UPI"),
                "btn_pay_netbanking": ("NETBANKING", "NetBanking"),
                "btn_pay_desk": ("PAY_AT_DESK", "Pay at Hospital Desk")
            }
            method_code, display_name = method_map.get(btn_id, ("GPAY", "GPay"))

            # --- BRANCH A: BILL PAYMENT CONTEXT ---
            if p_context == "BILL_PAYMENT":
                pat_id = state.get("selected_patient_id") or state.get("bill_patient_id") or state.get("patient_id")
                pat_info = resolve_patient_info(patient_id=pat_id, state=state, conversation_code=conversation_code)
                pat_id = pat_info.get("patient_id") or pat_id
                p_name = pat_info["name"]
                p_code = pat_info["patient_code"]
                bill_ref = state.get("bill_reference") or "INV-2026-8841"

                b_id, b_num, total_amt, b_stat = get_or_create_patient_bill(pat_id, bill_ref, float(state.get("bill_total_amount") or 4850.0))
                paid_so_far = calculate_bill_payments(b_id, pat_id)
                outstanding = max(0.0, total_amt - paid_so_far)

                state["bill_id"] = b_id
                state["bill_reference"] = b_num
                state["bill_total_amount"] = total_amt
                state["bill_paid_amount"] = paid_so_far
                state["bill_outstanding_amount"] = outstanding
                state["bill_patient_id"] = pat_id
                state["bill_patient_name"] = p_name
                state["bill_patient_code"] = p_code

                if outstanding <= 0:
                    tot_str = f"₹{total_amt:.0f}" if total_amt.is_integer() else f"₹{total_amt}"
                    resp = (
                        f"✅ *This bill ({b_num}) has already been paid in full.*\n\n"
                        f"Patient: {p_name} ({p_code})\n"
                        f"Bill Reference: {b_num}\n"
                        f"Total Amount: {tot_str}\n"
                        f"Outstanding Balance: ₹0"
                    )
                    buttons = [
                        {"id": "btn_cat_billing", "title": "Billing & Payments"},
                        language_service.get_translated_button("btn_main_menu", current_lang)
                    ]
                    state["interactive_buttons"] = buttons
                    state["conversation_state"] = None
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
                    return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}

                fee_val = outstanding
                fee_str = f"₹{int(fee_val):,}" if (isinstance(fee_val, float) and fee_val.is_integer()) or isinstance(fee_val, int) else f"₹{fee_val:,.2f}"
                pay_ref = state.get("payment_reference") or f"PAYBILL{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(1000, 9999)}"
                pay_db_id = state.get("payment_id")
                if pay_db_id and payment_gateway_service.is_razorpay_enabled() and razorpay_row_is_locked(pay_db_id):
                    # A row with a payment link is never edited or revived: start a new one.
                    pay_db_id = None
                    pay_ref = f"PAYBILL{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(1000, 9999)}"

                if pay_db_id:
                    conn = db_config.get_db_connection()
                    cur = conn.cursor()
                    try:
                        cur.execute("""
                            UPDATE payments
                            SET amount = %s, payment_method = %s, payment_status = 'PENDING', updated_at = CURRENT_TIMESTAMP
                            WHERE id = %s;
                        """, (fee_val, method_code, pay_db_id))
                        conn.commit()
                    except Exception as e:
                        print(f"[BILL_PAYMENT_DB_ERR] Error updating pending payment: {e}")
                        conn.rollback()
                    finally:
                        cur.close()
                        conn.close()
                elif pat_id:
                    conn = db_config.get_db_connection()
                    cur = conn.cursor()
                    try:
                        cur.execute("""
                            INSERT INTO payments (payment_reference, patient_id, appointment_id, bill_id, amount, currency, payment_method, payment_status, payment_date, payer_type, created_at, updated_at)
                            VALUES (%s, %s, NULL, %s, %s, 'INR', %s, 'PENDING', CURRENT_TIMESTAMP, 'PATIENT', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                            RETURNING id;
                        """, (pay_ref, pat_id, b_id, fee_val, method_code))
                        pay_db_id = cur.fetchone()[0]
                        conn.commit()
                    except Exception as e:
                        print(f"[BILL_PAYMENT_DB_ERR] Error creating pending payment: {e}")
                        conn.rollback()
                    finally:
                        cur.close()
                        conn.close()

                state["payment_id"] = pay_db_id
                state["payment_reference"] = pay_ref
                state["payment_method"] = method_code
                state["payment_status"] = "PENDING"
                state["payment_amount"] = fee_val
                state["conversation_state"] = "MOCK_PAYMENT_PROMPT"

                prompt_title, prompt_note = payment_prompt_wording(link_available=False)
                resp = (
                    f"💳 *{prompt_title}*\n\n"
                    f"Patient: {p_name}\n"
                    f"Patient ID: {p_code}\n\n"
                    f"Bill Reference:\n{b_num}\n\n"
                    f"Payment Type:\nHospital Bill\n\n"
                    f"Outstanding Amount:\n{fee_str}\n\n"
                    f"Amount:\n{fee_str}\n\n"
                    f"Payment Method:\n{display_name}\n\n"
                    f"{prompt_note}"
                )
                pay_prompt_buttons = [
                    {"id": "btn_pay_exec", "title": f"Pay {fee_str}"},
                    {"id": "btn_pay_change", "title": "Change Payment"},
                    {"id": "btn_pay_cancel", "title": "Cancel"}
                ]
                state["interactive_buttons"] = pay_prompt_buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
                return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": pay_prompt_buttons}

            # --- BRANCH B: APPOINTMENT / BALANCE PAYMENT CONTEXT ---
            is_paid, paid_b_id, paid_p_ref = is_appointment_already_paid(state)
            if is_paid:
                resp = (
                    f"✅ *This appointment has already been paid.*\n\n"
                    f"Appointment ID: {paid_b_id}\n"
                    f"Payment Reference: {paid_p_ref}\n"
                    f"Payment Status: Paid"
                )
                clean_buttons = [b for b in state.get("interactive_buttons", []) if not b.get("id", "").startswith("btn_pay_")]
                state["interactive_buttons"] = clean_buttons
                state["conversation_state"] = None
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
                return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": clean_buttons}

            modifying_b_id = state.get("modifying_booking_id")
            if state.get("is_balance_payment") or modifying_b_id:
                doc_id = state.get("pending_modified_doctor_id") or state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
                appt_date = state.get("pending_modified_date") or state.get("entities", {}).get("appointment_date")
                appt_time = state.get("pending_modified_time") or state.get("entities", {}).get("appointment_time")
                doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General Medicine", "consultation_fee": 800}
                new_fee, orig_paid, balance_due = calculate_appointment_balance(modifying_b_id, doc_id, state)
                fee_val = balance_due
                state["is_balance_payment"] = True
            else:
                doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
                if doc_id:
                    state["selected_doctor_id"] = int(doc_id)
                    state.setdefault("entities", {})["doctor_id"] = int(doc_id)
                appt_date = state.get("entities", {}).get("appointment_date")
                appt_time = state.get("entities", {}).get("appointment_time")
                doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General Medicine", "consultation_fee": 800}
                fee_val = doc_info.get("consultation_fee") or 800

            fee_str = f"₹{fee_val:.0f}" if (isinstance(fee_val, float) and fee_val.is_integer()) or isinstance(fee_val, int) else f"₹{fee_val}"

            pat_id = state.get("selected_patient_id") or state.get("dependent_patient_id") or state.get("patient_id")
            pay_ref = state.get("payment_reference") or f"PAY{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(1000, 9999)}"
            pay_db_id = state.get("payment_id")
            if pay_db_id and payment_gateway_service.is_razorpay_enabled() and razorpay_row_is_locked(pay_db_id):
                # A row with a payment link is never edited or revived: start a new one.
                pay_db_id = None
                pay_ref = f"PAY{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(1000, 9999)}"

            if pay_db_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("""
                        UPDATE payments
                        SET amount = %s, payment_method = %s, payment_status = 'PENDING', updated_at = CURRENT_TIMESTAMP
                        WHERE id = %s;
                    """, (fee_val, method_code, pay_db_id))
                    conn.commit()
                except Exception as e:
                    print(f"[PAYMENT_DB_ERR] Error updating pending payment: {e}")
                    conn.rollback()
                finally:
                    cur.close()
                    conn.close()
            elif pat_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("""
                        INSERT INTO payments (payment_reference, patient_id, appointment_id, bill_id, amount, currency, payment_method, payment_status, payment_date, payer_type, created_at, updated_at)
                        VALUES (%s, %s, (SELECT id FROM appointments WHERE booking_id = %s LIMIT 1), NULL, %s, 'INR', %s, 'PENDING', CURRENT_TIMESTAMP, 'PATIENT', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                        RETURNING id;
                    """, (pay_ref, pat_id, modifying_b_id, fee_val, method_code))
                    pay_db_id = cur.fetchone()[0]
                    conn.commit()
                except Exception as e:
                    print(f"[PAYMENT_DB_ERR] Error creating pending payment: {e}")
                    conn.rollback()
                finally:
                    cur.close()
                    conn.close()

            state["payment_id"] = pay_db_id
            state["payment_reference"] = pay_ref
            state["payment_method"] = method_code
            state["payment_status"] = "PENDING"
            state["payment_amount"] = fee_val
            state["conversation_state"] = "MOCK_PAYMENT_PROMPT"

            prompt_title, prompt_note = payment_prompt_wording(link_available=not state.get("is_balance_payment"))
            resp = (
                f"💳 *{prompt_title}*\n\n"
                f"Doctor: {doc_info['name']}\n"
                f"Department: {doc_info['department']}\n"
                f"Date: {appt_date}\n"
                f"Time: {format_time_12h(appt_time)}\n\n"
                f"Amount: {fee_str}\n"
                f"Payment Method: {display_name}\n\n"
                f"{prompt_note}"
            )
            pay_prompt_buttons = [
                {"id": "btn_pay_exec", "title": f"Pay {fee_str}"},
                {"id": "btn_pay_change", "title": "Change Payment"},
                {"id": "btn_pay_cancel", "title": "Cancel"}
            ]
            state["interactive_buttons"] = pay_prompt_buttons
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
            return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": pay_prompt_buttons}

        elif btn_id == "btn_pay_status" and payment_gateway_service.is_razorpay_enabled():
            return handle_razorpay_status(conversation_code, state, current_lang)

        elif btn_id in ["btn_pay_exec", "btn_pay_desk"]:
            if payment_gateway_service.is_razorpay_enabled():
                return handle_razorpay_pay(conversation_code, state, current_lang, btn_id)

            p_context = state.get("payment_context")

            if p_context == "BILL_PAYMENT":
                pat_id = state.get("bill_patient_id") or state.get("selected_patient_id") or state.get("patient_id")
                # Authoritative check from backend before applying payment
                stmt = patient_360_service.get_patient_unified_billing_statement(pat_id) if pat_id else None
                out_val = stmt["summary"]["outstanding_balance"] if stmt else 0.0

                if not stmt or out_val <= 0:
                    resp = (
                        "✅ *Bill Already Paid*\n\n"
                        "This hospital bill has already been settled in full.\n"
                        "Outstanding Balance: ₹0"
                    )
                    state["payment_context"] = None
                    state["conversation_state"] = None
                    buttons = [{"id": "btn_cat_billing", "title": "Billing & Payments"}, language_service.get_translated_button("btn_main_menu", current_lang)]
                    return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}

                p_name = stmt["patient"]["name"]
                p_code = stmt["patient"]["patient_code"]
                fee_val = float(state.get("payment_amount") or out_val or 0.0)
                method_code = state.get("payment_method", "UPI")

                pay_res = patient_360_service.pay_patient_outstanding_balance(
                    patient_id=pat_id,
                    amount=fee_val,
                    payment_method=method_code
                )

                # Authoritative re-fetch of bill status after payment
                updated_stmt = patient_360_service.get_patient_unified_billing_statement(pat_id)
                remaining_balance = updated_stmt["summary"]["outstanding_balance"] if updated_stmt else 0.0

                state["payment_context"] = None
                state["conversation_state"] = None
                state["payment_status"] = "SUCCESS"
                state["bill_outstanding_amount"] = remaining_balance

                fee_str = f"₹{int(fee_val):,}" if fee_val.is_integer() else f"₹{fee_val:,.2f}"
                rem_str = f"₹{int(remaining_balance):,}" if remaining_balance.is_integer() else f"₹{remaining_balance:,.2f}"
                txn_id = pay_res.get("transaction_reference", f"TXN{random.randint(100000, 999999)}")
                pay_ref_code = pay_res.get("payment_reference", f"PAY-{random.randint(1000, 9999)}")

                resp = (
                    f"✅ *Hospital Bill Payment Successful!*\n\n"
                    f"Patient: {p_name} ({p_code})\n"
                    f"Amount Paid: {fee_str}\n"
                    f"Remaining Balance: {rem_str}\n"
                    f"Payment Reference: {pay_ref_code}\n"
                    f"Transaction ID: {txn_id}\n\n"
                    f"Your hospital bill ledger has been updated successfully."
                )
                buttons = [
                    {"id": "btn_cat_billing", "title": "Billing & Payments"},
                    language_service.get_translated_button("btn_view_bill", current_lang),
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
                state["interactive_buttons"] = buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
                return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}
            if state.get("is_balance_payment"):
                modifying_b_id = state.get("modifying_booking_id")
                balance_amt = float(state.get("payment_amount") or 0.0)
                doc_id = state.get("pending_modified_doctor_id") or state.get("selected_doctor_id") or state["entities"].get("doctor_id")
                appt_date = state.get("pending_modified_date") or state["entities"].get("appointment_date")
                appt_time = state.get("pending_modified_time") or state["entities"].get("appointment_time")
                pay_id = state.get("payment_id")
                pay_ref = state.get("payment_reference") or f"PAYBAL{datetime.datetime.now().strftime('%Y%m%d')}{random.randint(1000, 9999)}"
                txn_ref = f"MOCKTXN{random.randint(100000, 999999)}"

                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    if pay_id:
                        cur.execute("UPDATE payments SET payment_status = 'SUCCESS', transaction_reference = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s;", (txn_ref, pay_id))
                        conn.commit()
                except Exception as e:
                    print(f"[BALANCE_PAYMENT_SUCCESS_ERR] {e}")
                    conn.rollback()
                finally:
                    cur.close()
                    conn.close()

                res_mod = tool_registry.tool_reschedule_appointment(
                    conversation_code=conversation_code,
                    booking_id=modifying_b_id,
                    new_date_str=appt_date,
                    new_time_str=appt_time,
                    reason="Modified with balance payment via WhatsApp",
                    new_doctor_id=doc_id
                )

                doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General Medicine"}
                pat_info = resolve_patient_info(booking_id=modifying_b_id, state=state, conversation_code=conversation_code)
                pat_name = pat_info["name"]
                pat_code = pat_info["patient_code"]

                state["is_balance_payment"] = False
                state["modifying_booking_id"] = None
                state["original_paid_amount"] = None
                state["pending_modified_doctor_id"] = None
                state["pending_modified_date"] = None
                state["pending_modified_time"] = None
                state["conversation_state"] = None

                fee_str = f"₹{int(balance_amt)}"
                pat_code_line = f"Patient ID: {pat_code}\n" if pat_code else ""
                resp = (
                    f"✅ *Balance Payment Successful!*\n\n"
                    f"Balance Paid: {fee_str}\n"
                    f"Payment Reference: {pay_ref}\n"
                    f"Transaction Reference: {txn_ref}\n\n"
                    f"Your appointment {modifying_b_id} has been updated successfully!\n\n"
                    f"Patient: {pat_name}\n"
                    f"{pat_code_line}"
                    f"Doctor: {doc_info['name']}\n"
                    f"Department: {doc_info['department']}\n"
                    f"Date: {appt_date}\n"
                    f"Time: {format_time_12h(appt_time)}"
                )
                buttons = [
                    {"id": "btn_my_appts", "title": "My Appointments"},
                    {"id": "btn_hosp_info", "title": "Main Menu"}
                ]
                state["interactive_buttons"] = buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "RESCHEDULE_APPOINTMENT", state)
                return {"response": resp, "intent": "RESCHEDULE_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

            is_paid, paid_b_id, paid_p_ref = is_appointment_already_paid(state)
            if is_paid:
                resp = (
                    f"✅ *This appointment has already been paid.*\n\n"
                    f"Appointment ID: {paid_b_id}\n"
                    f"Payment Reference: {paid_p_ref}\n"
                    f"Payment Status: Paid"
                )
                clean_buttons = [b for b in state.get("interactive_buttons", []) if not b.get("id", "").startswith("btn_pay_")]
                state["interactive_buttons"] = clean_buttons
                state["conversation_state"] = None
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
                return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": clean_buttons}

            pay_id = state.get("payment_id")
            pay_ref = state.get("payment_reference") or f"PAY{datetime.datetime.now().strftime('%Y%m%d')}{random.randint(1000, 9999)}"
            method_code = state.get("payment_method", "GPAY")
            method_names = {"GPAY": "GPay", "PHONEPE": "PhonePe", "PAYTM": "Paytm", "UPI": "UPI", "NETBANKING": "NetBanking"}
            display_name = method_names.get(method_code, method_code)

            doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
            if doc_id:
                state["selected_doctor_id"] = int(doc_id)
                state.setdefault("entities", {})["doctor_id"] = int(doc_id)
            doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General Medicine", "consultation_fee": 800}
            fee_val = state.get("payment_amount") or doc_info.get("consultation_fee") or 800
            fee_str = f"₹{fee_val:.0f}" if (isinstance(fee_val, float) and fee_val.is_integer()) or isinstance(fee_val, int) else f"₹{fee_val}"

            # Update payment record to SUCCESS
            txn_ref = f"MOCKTXN{random.randint(100000, 999999)}"
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                if pay_id:
                    cur.execute("UPDATE payments SET payment_status = 'SUCCESS', transaction_reference = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s;", (txn_ref, pay_id))
                    conn.commit()
            except Exception as e:
                print(f"[PAYMENT_UPDATE_ERR] Error marking payment success: {e}")
                conn.rollback()
            finally:
                cur.close()
                conn.close()

            state["payment_status"] = "SUCCESS"
            state["transaction_reference"] = txn_ref
            log_agent_action(conversation_code, "PAYMENT_SUCCESS", {"payment_reference": pay_ref, "amount": fee_val, "transaction_reference": txn_ref})

            # Execute appointment booking transaction
            pat_id = state.get("patient_id")
            if not pat_id:
                w_num = conversation_code.replace("WA_", "").split("_")[0]
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("SELECT patient_id, whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
                    c_row = cur.fetchone()
                    if c_row:
                        if c_row[0]:
                            pat_id = c_row[0]
                        elif c_row[1] and c_row[1] != "919999999999":
                            w_num = c_row[1]
                finally:
                    cur.close()
                    conn.close()

                if not pat_id and w_num and w_num != "919999999999":
                    lookup = patient_id_service.identify_patient_by_phone(w_num)
                    if lookup.get("found"):
                        p_data = lookup.get("patient") or (lookup.get("patients")[0] if lookup.get("patients") else None)
                        if p_data:
                            pat_id = p_data["id"]
                            state["patient_id"] = pat_id
                            state.setdefault("entities", {})["patient_id"] = pat_id

            dept_id = state["entities"].get("department_id")
            if doc_id and not dept_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("SELECT department_id FROM doctors WHERE id = %s;", (doc_id,))
                    row = cur.fetchone()
                    if row:
                        dept_id = row[0]
                        state["entities"]["department_id"] = dept_id
                finally:
                    cur.close()
                    conn.close()

            appt_date = state["entities"].get("appointment_date")
            raw_time = state["entities"].get("appointment_time") or "10:00"
            
            # Normalize time string to 24-hour HH:MM format (e.g. "10:30 AM" -> "10:30")
            appt_time = str(raw_time).strip()
            if "AM" in appt_time.upper() or "PM" in appt_time.upper():
                try:
                    t_obj = datetime.datetime.strptime(appt_time, "%I:%M %p").time()
                    appt_time = t_obj.strftime("%H:%M")
                except Exception:
                    try:
                        t_obj = datetime.datetime.strptime(appt_time, "%I:%M%p").time()
                        appt_time = t_obj.strftime("%H:%M")
                    except Exception:
                        pass
            elif len(appt_time) == 8 and appt_time.count(":") == 2:
                appt_time = appt_time[:5]
            state["entities"]["appointment_time"] = appt_time

            reason = state["entities"].get("reason") or "General Consultation"

            app_for = state["entities"].get("appointment_for") or state.get("booking_for")
            is_dep = app_for in ["CHILD", "FAMILY_MEMBER"] or state.get("dependent_name") is not None
            c_name = state.get("dependent_name") or state["entities"].get("patient_name_override")
            if is_dep and c_name and pat_id:
                booking_pat_id = resolve_or_create_child_patient(
                    parent_patient_id=pat_id,
                    child_name=c_name,
                    dob_str=state["entities"].get("date_of_birth"),
                    gender=state["entities"].get("gender"),
                    email=state["entities"].get("email"),
                    relationship=state["entities"].get("relationship") or "CHILD"
                )
            else:
                booking_pat_id = pat_id

            res = tool_registry.tool_book_appointment(
                conversation_code=conversation_code,
                patient_id=booking_pat_id,
                doctor_id=doc_id,
                department_id=dept_id,
                date_str=appt_date,
                time_str=appt_time,
                reason=reason,
                user_id=None,
                payment_id=pay_id
            )

            # If slot unavailable because it was already booked by same session/patient, recover booking_id
            if not res.get("success"):
                existing_b_id = state.get("booking_id") or state.get("entities", {}).get("booking_id")
                if existing_b_id:
                    conn = db_config.get_db_connection()
                    cur = conn.cursor()
                    try:
                        cur.execute("SELECT booking_id FROM appointments WHERE booking_id = %s AND status NOT IN ('CANCELLED', 'RESCHEDULED');", (str(existing_b_id),))
                        b_row = cur.fetchone()
                        if b_row:
                            res = {"success": True, "data": {"booking_id": b_row[0]}}
                    finally:
                        cur.close()
                        conn.close()

            if not res.get("success") and booking_pat_id and doc_id and appt_date:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("""
                        SELECT booking_id FROM appointments 
                        WHERE patient_id = %s AND doctor_id = %s AND appointment_date = %s 
                          AND appointment_time::text LIKE %s
                          AND status NOT IN ('CANCELLED', 'RESCHEDULED')
                        ORDER BY id DESC LIMIT 1;
                    """, (booking_pat_id, doc_id, appt_date, f"{appt_time}%"))
                    b_row = cur.fetchone()
                    if b_row:
                        res = {"success": True, "data": {"booking_id": b_row[0]}}
                finally:
                    cur.close()
                    conn.close()

            if res.get("success"):
                booking_id = (res.get("data") or {}).get("booking_id") or res.get("booking_id")
                state["booking_id"] = booking_id
                state.setdefault("entities", {})["booking_id"] = booking_id
                state["confirmation_pending"] = False
                state["conversation_state"] = "BOOKING_COMPLETED"

                # Synchronize appointment payment, bill, and transaction reference canonically
                if booking_id:
                    conn = db_config.get_db_connection()
                    cur = conn.cursor()
                    appt_db_id = None
                    try:
                        cur.execute("SELECT id FROM appointments WHERE booking_id = %s LIMIT 1;", (booking_id,))
                        b_row = cur.fetchone()
                        if b_row:
                            appt_db_id = b_row[0]
                    finally:
                        cur.close()
                        conn.close()

                    if appt_db_id:
                        sync_res = patient_360_service.ensure_appointment_bill_and_payment(
                            appointment_id=appt_db_id,
                            payment_id=pay_id,
                            amount=fee_val,
                            payment_method=state.get("payment_method", "UPI")
                        )
                        if sync_res.get("success"):
                            state["bill_id"] = sync_res.get("bill_id")
                            state["bill_reference"] = sync_res.get("bill_number")
                            state["payment_id"] = sync_res.get("payment_id")

                # Get patient display details
                pat_name = state["entities"].get("patient_name_override") or state.get("dependent_name")
                db_dob, db_gender, db_pat_code = None, None, state.get("dependent_patient_code") or state.get("patient_code")
                if booking_pat_id:
                    conn = db_config.get_db_connection()
                    cur = conn.cursor()
                    try:
                        cur.execute("SELECT first_name, last_name, date_of_birth, gender, patient_code FROM patients WHERE id = %s;", (booking_pat_id,))
                        p_row = cur.fetchone()
                        if p_row:
                            if not pat_name or pat_name == "Patient":
                                pat_name = f"{p_row[0]} {p_row[1] or ''}".strip()
                            db_dob = p_row[2]
                            db_gender = p_row[3]
                            if len(p_row) > 4 and p_row[4]:
                                db_pat_code = p_row[4]
                    finally:
                        cur.close()
                        conn.close()
                pat_code_val = db_pat_code or state.get("patient_code") or ""
                pat_code_line = f"Patient ID: {pat_code_val}\n" if pat_code_val else ""
                pat_dob_raw = state.get("dependent_dob") or db_dob or "-"
                pat_gender_raw = state.get("dependent_gender") or db_gender or "-"
                try:
                    dob_str_clean = str(pat_dob_raw).split("T")[0]
                    if "-" in dob_str_clean and len(dob_str_clean.split("-")[0]) == 4:
                        d_obj = datetime.datetime.strptime(dob_str_clean, "%Y-%m-%d").date()
                        pat_dob_val = d_obj.strftime("%d-%b-%Y")
                    else:
                        pat_dob_val = str(pat_dob_raw)
                except Exception:
                    pat_dob_val = str(pat_dob_raw)
                pat_gender_val = str(pat_gender_raw).capitalize() if pat_gender_raw and str(pat_gender_raw) != "-" else "-"

                success_details = {
                    "payment_reference": pay_ref,
                    "transaction_reference": txn_ref,
                    "patient_name": pat_name or "Patient",
                    "patient_code": pat_code_val,
                    "dob": pat_dob_val,
                    "gender": pat_gender_val,
                    "reason": reason,
                    "department": doc_info["department"],
                    "doctor": doc_info["name"],
                    "date": appt_date,
                    "time": format_time_12h(appt_time),
                    "booking_id": booking_id
                }
                resp = language_service.format_booking_success_card(success_details, current_lang)
                state["interactive_buttons"] = [
                    language_service.get_translated_button("btn_my_appts", current_lang),
                    language_service.get_translated_button("btn_my_reports", current_lang),
                    language_service.get_translated_button("btn_hosp_info", current_lang)
                ]
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
                state_manager.save_conversation_state(conversation_code, state)
                return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}
            else:
                # Booking failed -> mark payment failed
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    if pay_id:
                        cur.execute("UPDATE payments SET payment_status = 'FAILED', updated_at = CURRENT_TIMESTAMP WHERE id = %s;", (pay_id,))
                        conn.commit()
                finally:
                    cur.close()
                    conn.close()
                state["payment_status"] = "FAILED"
                resp = "❌ *Payment was not completed or slot is no longer available.*\n\nPlease try again or choose another payment method."
                buttons = [
                    {"id": "btn_pay_change", "title": "Try Again"},
                    {"id": "btn_pay_cancel", "title": "Cancel"}
                ]
                state["interactive_buttons"] = buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
                return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id == "btn_pay_change":
            if payment_gateway_service.is_razorpay_enabled():
                blocked = razorpay_block_cancel(conversation_code, state, current_lang)
                if blocked:
                    return blocked
            p_context = state.get("payment_context")
            pay_id = state.get("payment_id")
            if pay_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("UPDATE payments SET payment_status = 'CANCELLED', updated_at = CURRENT_TIMESTAMP WHERE id = %s;", (pay_id,))
                    conn.commit()
                finally:
                    cur.close()
                    conn.close()
            state["payment_status"] = "CANCELLED"
            state["conversation_state"] = "PAYMENT_METHOD_REQUIRED"

            if p_context == "BILL_PAYMENT":
                pat_id = state.get("bill_patient_id") or state.get("selected_patient_id") or state.get("patient_id")
                p_name = state.get("bill_patient_name") or "Patient"
                p_code = state.get("bill_patient_code") or (f"P{pat_id}" if pat_id else "P1000061")
                bill_ref = state.get("bill_reference") or "INV-2026-8841"
                fee_val = state.get("bill_outstanding_amount", 4850.0)
                fee_str = f"₹{fee_val:.0f}" if (isinstance(fee_val, float) and fee_val.is_integer()) or isinstance(fee_val, int) else f"₹{fee_val}"

                pay_method_buttons = [
                    {"id": "btn_pay_gpay", "title": "GPay"},
                    {"id": "btn_pay_phonepe", "title": "PhonePe"},
                    {"id": "btn_pay_paytm", "title": "Paytm"},
                    {"id": "btn_pay_upi", "title": "UPI"},
                    {"id": "btn_pay_netbanking", "title": "NetBanking"},
                    {"id": "btn_pay_cancel", "title": "Cancel"}
                ]
                resp = (
                    f"💳 *Select Payment Method*\n\n"
                    f"Patient: {p_name} ({p_code})\n"
                    f"Bill Reference: {bill_ref}\n"
                    f"Outstanding Amount: {fee_str}\n\n"
                    f"Please select your preferred payment method:"
                )
                state["interactive_buttons"] = pay_method_buttons
                state["list_button_title"] = "Payment Method"
                state["section_title"] = "Select Method"
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
                return {
                    "response": resp,
                    "intent": "BILLING_AND_PAYMENTS",
                    "language": current_lang,
                    "interactive_buttons": pay_method_buttons,
                    "list_button_title": "Payment Method",
                    "section_title": "Select Method"
                }

            doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
            if doc_id:
                state["selected_doctor_id"] = int(doc_id)
                state.setdefault("entities", {})["doctor_id"] = int(doc_id)
            doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General Medicine", "consultation_fee": 800}
            
            modifying_b_id = state.get("modifying_booking_id")
            if state.get("is_balance_payment") or modifying_b_id:
                new_fee, orig_paid, balance_due = calculate_appointment_balance(modifying_b_id, doc_id, state)
                fee_val = balance_due
            else:
                fee_val = state.get("payment_amount") or doc_info.get("consultation_fee") or 800

            fee_str = f"₹{fee_val:.0f}" if (isinstance(fee_val, float) and fee_val.is_integer()) or isinstance(fee_val, int) else f"₹{fee_val}"

            pay_method_buttons = [
                {"id": "btn_pay_gpay", "title": "GPay"},
                {"id": "btn_pay_phonepe", "title": "PhonePe"},
                {"id": "btn_pay_paytm", "title": "Paytm"},
                {"id": "btn_pay_upi", "title": "UPI"},
                {"id": "btn_pay_netbanking", "title": "NetBanking"},
                {"id": "btn_pay_cancel", "title": "Cancel"}
            ]
            resp = (
                f"💳 *Select Payment Method*\n\n"
                f"Doctor: {doc_info['name']}\n"
                f"Department: {doc_info['department']}\n"
                f"Consultation Fee: {fee_str}\n\n"
                f"Please select your preferred payment method:"
            )
            state["interactive_buttons"] = pay_method_buttons
            state["list_button_title"] = "Payment Method"
            state["section_title"] = "Select Method"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
            return {
                "response": resp,
                "intent": "BOOK_APPOINTMENT",
                "language": current_lang,
                "interactive_buttons": pay_method_buttons,
                "list_button_title": "Payment Method",
                "section_title": "Select Method"
            }

        elif btn_id in ["btn_confirm_appt", "btn_confirm", "btn_confirm_modification"]:
            state["payment_status"] = None
            modifying_b_id = state.get("modifying_booking_id")
            if modifying_b_id:
                doc_id = state["entities"].get("doctor_id") or state.get("selected_doctor_id")
                appt_date = state["entities"].get("appointment_date")
                appt_time = state["entities"].get("appointment_time")
                doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General Medicine", "consultation_fee": 800}
                new_fee, orig_paid, balance = calculate_appointment_balance(modifying_b_id, doc_id, state)

                # Revalidate slot before modification
                if doc_id and appt_date and appt_time:
                    res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                    avail = res_slots.get("slots", []) if res_slots.get("success") else []
                    if appt_time not in avail:
                        state["entities"]["appointment_time"] = None
                        formatted_slots = [format_time_12h(s) for s in avail] if avail else []
                        alt_slots_text = "\n• ".join(formatted_slots) if formatted_slots else "No available slots"
                        response_text = (
                            f"Sorry, *{format_time_12h(appt_time)}* is no longer available on *{appt_date}*.\n\n"
                            f"📅 Available slots for *{doc_info['name']}* on *{appt_date}*:\n• {alt_slots_text}\n\n"
                            f"Please select a new time slot."
                        )
                        alt_buttons = [{"id": f"btn_slot_{s}", "title": format_time_12h(s)} for s in avail]
                        state["interactive_buttons"] = alt_buttons
                        state_manager.save_conversation_state(conversation_code, state)
                        log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, "RESCHEDULE_APPOINTMENT", state)
                        return {
                            "response": response_text,
                            "intent": "RESCHEDULE_APPOINTMENT",
                            "language": current_lang,
                            "interactive_buttons": alt_buttons
                        }

                pat_info = resolve_patient_info(booking_id=modifying_b_id, state=state, conversation_code=conversation_code)
                pat_name = pat_info["name"]
                pat_code = pat_info["patient_code"]

                # CASE C: NEW FEE > ORIGINAL PAID (Balance Due)
                if balance > 0:
                    pay_ref = f"PAYBAL{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(1000, 9999)}"
                    pay_db_id = None
                    if pat_info.get("patient_id"):
                        pat_id = pat_info["patient_id"]
                        conn = db_config.get_db_connection()
                        cur = conn.cursor()
                        try:
                            cur.execute("""
                                INSERT INTO payments (payment_reference, patient_id, appointment_id, bill_id, amount, currency, payment_method, payment_status, payment_date, payer_type, created_at, updated_at)
                                VALUES (%s, %s, (SELECT id FROM appointments WHERE booking_id = %s LIMIT 1), NULL, %s, 'INR', 'GPAY', 'PENDING', CURRENT_TIMESTAMP, 'PATIENT', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                                RETURNING id;
                            """, (pay_ref, pat_id, modifying_b_id, balance))
                            pay_db_id = cur.fetchone()[0]
                            conn.commit()
                        except Exception as e:
                            print(f"[BALANCE_PAYMENT_DB_ERR] Error: {e}")
                            conn.rollback()
                        finally:
                            cur.close()
                            conn.close()

                    state["is_balance_payment"] = True
                    state["payment_id"] = pay_db_id
                    state["payment_reference"] = pay_ref
                    state["payment_amount"] = balance
                    state["pending_modified_doctor_id"] = doc_id
                    state["pending_modified_date"] = appt_date
                    state["pending_modified_time"] = appt_time
                    state["conversation_state"] = "PAYMENT_METHOD_REQUIRED"

                    pay_method_buttons = [
                        {"id": "btn_pay_gpay", "title": "Google Pay"},
                        {"id": "btn_pay_phonepe", "title": "PhonePe"},
                        {"id": "btn_pay_paytm", "title": "Paytm"},
                        {"id": "btn_pay_upi", "title": "UPI"},
                        {"id": "btn_pay_netbanking", "title": "Net Banking"}
                    ]
                    resp = (
                        f"💳 *Balance Payment Required*\n\n"
                        f"Original Doctor Fee: ₹{int(orig_paid)} (Paid)\n"
                        f"New Doctor Fee: ₹{int(new_fee)}\n"
                        f"**Balance Due: ₹{int(balance)}**\n\n"
                        f"Please select a payment method to pay the balance of ₹{int(balance)}:"
                    )
                    state["interactive_buttons"] = pay_method_buttons
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "RESCHEDULE_APPOINTMENT", state)
                    return {"response": resp, "intent": "RESCHEDULE_APPOINTMENT", "language": current_lang, "interactive_buttons": pay_method_buttons}

                # CASE B: NEW FEE < ORIGINAL PAID (Refund) — refunded only after the change is committed
                settlement = appointment_payments.compute_reschedule_settlement(orig_paid, new_fee)
                refund_msg = ""

                # Commit modification to appointment table
                res_mod = tool_registry.tool_reschedule_appointment(
                    conversation_code=conversation_code,
                    booking_id=modifying_b_id,
                    new_date_str=appt_date,
                    new_time_str=appt_time,
                    reason="Modified by patient via WhatsApp",
                    new_doctor_id=doc_id
                )

                if res_mod.get("success") and settlement["refund_due"] > 0:
                    fmt = appointment_payments.format_inr
                    appt_db_id_ref = appointment_payments.resolve_appointment_db_id(modifying_b_id)
                    pat_id_ref = pat_info.get("patient_id") or state.get("patient_id")
                    ref_res = appointment_payments.refund_appointment(
                        appointment_id=appt_db_id_ref,
                        patient_id=pat_id_ref,
                        amount=settlement["refund_due"],
                        reason="Rescheduled to lower fee doctor via WhatsApp",
                        conversation_code=conversation_code
                    )
                    if ref_res["success"]:
                        refund_msg = (
                            f"\n\n💳 *{refund_heading(ref_res['pending'])}*\nRefund Amount: {fmt(ref_res['refunded'])}\n"
                            f"New Fee: {fmt(settlement['new_fee'])} (Originally Paid: {fmt(settlement['amount_paid'])})"
                        )
                    else:
                        print(f"[RESCHEDULE_REFUND_ERR] booking={modifying_b_id} due={settlement['refund_due']} refunded={ref_res['refunded']} error={ref_res['error']}")
                        refund_msg = (
                            f"\n\n💳 *Refund of {fmt(settlement['refund_due'])} is pending.* "
                            f"Our billing desk will complete it and confirm with you."
                        )

                state["modifying_booking_id"] = None
                state["original_paid_amount"] = None
                state["is_balance_payment"] = False
                state["confirmation_pending"] = False

                if res_mod.get("success"):
                    pat_code_line = f"Patient ID: {pat_code}\n" if pat_code else ""
                    resp = (
                        f"✅ *Appointment updated successfully!*{refund_msg}\n\n"
                        f"Appointment ID: {modifying_b_id}\n"
                        f"Patient: {pat_name}\n"
                        f"{pat_code_line}"
                        f"Doctor: {doc_info['name']}\n"
                        f"Department: {doc_info['department']}\n"
                        f"Date: {appt_date}\n"
                        f"Time: {format_time_12h(appt_time)}"
                    )
                    buttons = [
                        {"id": "btn_my_appts", "title": "My Appointments"},
                        {"id": "btn_hosp_info", "title": "Main Menu"}
                    ]
                else:
                    resp = f"⚠️ *Modification Failed*: {res_mod.get('error', 'Could not update appointment.')}"
                    buttons = [{"id": "btn_my_appts", "title": "My Appointments"}]

                state["interactive_buttons"] = buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "RESCHEDULE_APPOINTMENT", state)
                return {"response": resp, "intent": "RESCHEDULE_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

            if True:
                doc_id = state["entities"].get("doctor_id")
                doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General Medicine", "consultation_fee": 800}
                fee_val = doc_info.get("consultation_fee") or 800
                fee_str = f"₹{fee_val:.0f}" if (isinstance(fee_val, float) and fee_val.is_integer()) or isinstance(fee_val, int) else f"₹{fee_val}"
                appt_date = state["entities"].get("appointment_date")
                appt_time = state["entities"].get("appointment_time")

                # Revalidate slot before asking for payment
                if doc_id and appt_date and appt_time:
                    res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                    avail = res_slots.get("slots", []) if res_slots.get("success") else []
                    if appt_time not in avail:
                        state["entities"]["appointment_time"] = None
                        state["confirmation_pending"] = False
                        formatted_slots = [format_time_12h(s) for s in avail] if avail else []
                        alt_slots_text = "\n• ".join(formatted_slots) if formatted_slots else "No available slots"
                        response_text = (
                            f"Sorry, *{format_time_12h(appt_time)}* is no longer available on *{appt_date}*.\n\n"
                            f"📅 Available slots for *{doc_info['name']}* on *{appt_date}*:\n• {alt_slots_text}\n\n"
                            f"Please select a new time slot."
                        )
                        alt_buttons = [{"id": f"btn_slot_{s}", "title": format_time_12h(s)} for s in avail]
                        state["interactive_buttons"] = alt_buttons
                        state_manager.save_conversation_state(conversation_code, state)
                        log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, "BOOK_APPOINTMENT", state)
                        return {
                            "response": response_text,
                            "intent": "BOOK_APPOINTMENT",
                            "language": current_lang,
                            "interactive_buttons": alt_buttons
                        }

                # Create PENDING payment entry in PostgreSQL payments table
                pat_id = state.get("selected_patient_id") or state.get("dependent_patient_id") or state.get("patient_id")
                pay_ref = f"PAY{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(1000, 9999)}"
                pay_db_id = None
                if pat_id:
                    conn = db_config.get_db_connection()
                    cur = conn.cursor()
                    try:
                        cur.execute("""
                            INSERT INTO payments (payment_reference, patient_id, bill_id, amount, currency, payment_method, payment_status, payment_date, payer_type, created_at, updated_at)
                            VALUES (%s, %s, NULL, %s, 'INR', 'GPAY', 'PENDING', CURRENT_TIMESTAMP, 'PATIENT', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                            RETURNING id;
                        """, (pay_ref, pat_id, fee_val))
                        pay_db_id = cur.fetchone()[0]
                        conn.commit()
                    except Exception as e:
                        print(f"[PAYMENT_DB_ERR] Error creating pending payment: {e}")
                        conn.rollback()
                    finally:
                        cur.close()
                        conn.close()

                state["payment_id"] = pay_db_id
                state["payment_reference"] = pay_ref
                state["payment_amount"] = fee_val
                state["payment_context"] = "APPOINTMENT_PAYMENT"
                state["conversation_state"] = "PAYMENT_METHOD_REQUIRED"
                state["confirmation_pending"] = False

                pay_method_buttons = [
                    language_service.get_translated_button("btn_pay_gpay", current_lang),
                    language_service.get_translated_button("btn_pay_phonepe", current_lang),
                    language_service.get_translated_button("btn_pay_paytm", current_lang),
                    language_service.get_translated_button("btn_pay_upi", current_lang),
                    language_service.get_translated_button("btn_pay_netbanking", current_lang),
                    language_service.get_translated_button("btn_pay_desk", current_lang)
                ]
                payment_details = {
                    "doctor": doc_info["name"],
                    "department": doc_info["department"],
                    "date": appt_date,
                    "time": format_time_12h(appt_time),
                    "amount": fee_val
                }
                response_text = language_service.format_payment_request_card(payment_details, current_lang)
                state["interactive_buttons"] = pay_method_buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, "BOOK_APPOINTMENT", state)
                return {
                    "response": response_text,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": pay_method_buttons
                }

        elif btn_id == "btn_pay_cancel":
            if payment_gateway_service.is_razorpay_enabled():
                blocked = razorpay_block_cancel(conversation_code, state, current_lang)
                if blocked:
                    return blocked
            p_context = state.get("payment_context")
            pay_id = state.get("payment_id")
            if pay_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("UPDATE payments SET payment_status = 'CANCELLED', updated_at = CURRENT_TIMESTAMP WHERE id = %s;", (pay_id,))
                    conn.commit()
                finally:
                    cur.close()
                    conn.close()

            if p_context == "BILL_PAYMENT":
                state["payment_context"] = None
                state["payment_status"] = None
                state["conversation_state"] = None
                resp = (
                    "❌ *Bill Payment Cancelled*\n\n"
                    "You can complete your hospital bill payment anytime from the Billing & Payments menu."
                )
                buttons = [
                    {"id": "btn_cat_billing", "title": "Billing & Payments"},
                    language_service.get_translated_button("btn_main_menu", current_lang)
                ]
                state["interactive_buttons"] = buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BILLING_AND_PAYMENTS", state)
                return {"response": resp, "intent": "BILLING_AND_PAYMENTS", "language": current_lang, "interactive_buttons": buttons}

            if state.get("is_balance_payment") or state.get("modifying_booking_id"):
                b_id = state.get("modifying_booking_id") or "your appointment"
                state["is_balance_payment"] = False
                state["modifying_booking_id"] = None
                state["original_paid_amount"] = None
                state["pending_modified_doctor_id"] = None
                state["pending_modified_date"] = None
                state["pending_modified_time"] = None
                state["confirmation_pending"] = False
                state["conversation_state"] = None
                resp = f"Modification cancelled. Your original appointment *{b_id}* remains safely unchanged."
                buttons = [
                    {"id": "btn_my_appts", "title": "My Appointments"},
                    {"id": "btn_hosp_info", "title": "Main Menu"}
                ]
                state["interactive_buttons"] = buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "RESCHEDULE_APPOINTMENT", state)
                return {"response": resp, "intent": "RESCHEDULE_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

            state["payment_status"] = "CANCELLED"
            state["confirmation_pending"] = False
            state["conversation_state"] = "AWAITING_INTENT"
            resp = "Appointment booking has been cancelled as payment was not completed.\n\nWould you like to start over or view hospital information?"
            buttons = [
                {"id": "btn_book_appt", "title": "Book Appointment"},
                {"id": "btn_hosp_info", "title": "Hospital Information"}
            ]
            state["interactive_buttons"] = buttons
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
            return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id and btn_id.startswith("btn_appt_"):
            try:
                appt_db_id = int(btn_id.split("btn_appt_")[1])
            except (ValueError, IndexError):
                appt_db_id = None
            pat_id = state.get("dependent_patient_id") or state.get("patient_id") or state.get("primary_patient_id")
            if appt_db_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                a_row = None
                try:
                    cur.execute("""
                        SELECT a.id, a.booking_id, a.appointment_date, a.appointment_time, a.status,
                               d.display_name AS doctor_name, dept.department_name, p.first_name, p.last_name, p.patient_code
                        FROM appointments a
                        JOIN doctors d ON a.doctor_id = d.id
                        JOIN departments dept ON d.department_id = dept.id
                        JOIN patients p ON a.patient_id = p.id
                        WHERE a.id = %s AND a.patient_id = %s;
                    """, (appt_db_id, pat_id))
                    a_row = cur.fetchone()
                finally:
                    cur.close()
                    conn.close()
                if a_row:
                    _, b_id, a_date, a_time, a_status, doc_n, dept_n, p_fn, p_ln, p_code = a_row
                    d_str = a_date.strftime("%d %B %Y") if hasattr(a_date, "strftime") else str(a_date)
                    p_name = f"{p_fn} {p_ln or ''}".strip()
                    resp = (
                        f"📅 *Appointment Details*\n\n"
                        f"Patient: {p_name}\n"
                        f"Patient ID: {p_code}\n\n"
                        f"Doctor: {doc_n}\n"
                        f"Department: {dept_n}\n"
                        f"Date: {d_str}\n"
                        f"Time: {format_time_12h(a_time)}\n"
                        f"Appointment ID: {b_id}\n"
                        f"Status: {a_status}\n\n"
                        f"What would you like to do?"
                    )
                    if str(a_status).upper() == "CANCELLED":
                        buttons = [
                            {"id": "btn_my_appts", "title": "My Appointments"},
                            {"id": "btn_hosp_info", "title": "Main Menu"}
                        ]
                    else:
                        buttons = [
                            {"id": f"btn_cancel_existing_{appt_db_id}", "title": "Cancel Appointment"},
                            {"id": f"btn_reschedule_existing_{appt_db_id}", "title": "Reschedule"},
                            {"id": "btn_my_appts", "title": "My Appointments"}
                        ]
                    state["interactive_buttons"] = buttons
                    state["intent"] = "APPOINTMENT_STATUS"
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "APPOINTMENT_STATUS", state)
                    return {"response": resp, "intent": "APPOINTMENT_STATUS", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id and btn_id.startswith("btn_cancel_existing_"):
            try:
                appt_db_id = int(btn_id.split("btn_cancel_existing_")[1])
            except (ValueError, IndexError):
                appt_db_id = None
            pat_id = state.get("dependent_patient_id") or state.get("patient_id") or state.get("primary_patient_id")
            if appt_db_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                b_id, doc_n, a_status, a_pat_id = None, None, None, None
                try:
                    cur.execute("""
                        SELECT a.booking_id, d.display_name, a.status, a.patient_id
                        FROM appointments a JOIN doctors d ON a.doctor_id = d.id
                        WHERE a.id = %s;
                    """, (appt_db_id,))
                    r = cur.fetchone()
                    if r:
                        b_id, doc_n, a_status, a_pat_id = r[0], r[1], r[2], r[3]
                finally:
                    cur.close()
                    conn.close()
                if b_id:
                    # Bug 6: Patient ownership validation
                    if (pat_id and a_pat_id != pat_id) or (not pat_id and not sender_owns_booking(conversation_code, state, b_id)):
                        resp = "Unable to process request. Appointment record does not match selected patient."
                        buttons = [{"id": "btn_my_appts", "title": "My Appointments"}]
                        return {"response": resp, "intent": "CANCEL_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

                    # Bug 2, 5, 10: Check DB status for already cancelled
                    if str(a_status).upper() == "CANCELLED":
                        resp = "This appointment has already been cancelled."
                        buttons = [
                            {"id": "btn_my_appts", "title": "My Appointments"},
                            {"id": "btn_hosp_info", "title": "Main Menu"}
                        ]
                        state["intent"] = "CANCEL_APPOINTMENT"
                        state_manager.save_conversation_state(conversation_code, state)
                        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "CANCEL_APPOINTMENT", state)
                        return {"response": resp, "intent": "CANCEL_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

                    state["entities"]["booking_id"] = b_id
                    state["selected_booking_id"] = b_id
                    state["stage"] = "CANCELLATION_CONFIRMATION"
                    state["intent"] = "CANCEL_APPOINTMENT"
                    resp = f"Are you sure you want to cancel appointment *{b_id}* ({doc_n})?"
                    buttons = [
                        {"id": f"btn_exec_cancel_{b_id}", "title": "Yes, Cancel"},
                        {"id": "btn_my_appts", "title": "Keep Appointment"}
                    ]
                    state["interactive_buttons"] = buttons
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "CANCEL_APPOINTMENT", state)
                    return {"response": resp, "intent": "CANCEL_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id and (btn_id.startswith("btn_exec_cancel_") or btn_id.startswith("btn_confirm_cancel_")):
            b_id = btn_id.replace("btn_confirm_cancel_", "").replace("btn_exec_cancel_", "")
            pat_id = state.get("dependent_patient_id") or state.get("patient_id") or state.get("primary_patient_id")
            
            # Re-fetch fresh DB record (Bug 2, 10)
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            a_row = None
            try:
                cur.execute("""
                    SELECT a.id, a.status, a.patient_id, a.appointment_date, a.appointment_time,
                           d.display_name AS doctor_name, dept.department_name
                    FROM appointments a
                    JOIN doctors d ON a.doctor_id = d.id
                    JOIN departments dept ON d.department_id = dept.id
                    WHERE a.booking_id = %s OR a.id::text = %s;
                """, (b_id, b_id))
                a_row = cur.fetchone()
            finally:
                cur.close()
                conn.close()

            if not a_row:
                resp = f"Appointment *{b_id}* could not be found."
                buttons = [{"id": "btn_my_appts", "title": "My Appointments"}]
                return {"response": resp, "intent": "CANCEL_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

            appt_db_id, a_status, a_pat_id, a_date, a_time, doc_n, dept_n = a_row

            # Bug 6: Patient ownership validation
            if (pat_id and a_pat_id != pat_id) or (not pat_id and not sender_owns_booking(conversation_code, state, appt_db_id)):
                resp = "Unable to process cancellation. Appointment does not belong to the selected patient."
                buttons = [{"id": "btn_my_appts", "title": "My Appointments"}]
                return {"response": resp, "intent": "CANCEL_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

            # Bug 5, 10: Idempotency / Double Cancellation Protection
            if str(a_status).upper() == "CANCELLED":
                resp = "This appointment has already been cancelled."
                buttons = [
                    {"id": "btn_my_appts", "title": "My Appointments"},
                    {"id": "btn_hosp_info", "title": "Main Menu"}
                ]
                state["stage"] = None
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "CANCEL_APPOINTMENT", state)
                return {"response": resp, "intent": "CANCEL_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

            # Execute existing cancellation service
            res = tool_registry.tool_cancel_appointment(conversation_code=conversation_code, booking_id=b_id, reason="Patient requested cancellation", user_id=None)
            if res.get("success"):
                log_agent_action(conversation_code, "APPOINTMENT_CANCELLED", {"booking_id": b_id})
                d_str = a_date.strftime("%d %B %Y") if hasattr(a_date, "strftime") else str(a_date)

                # Process refund if appointment was paid
                paid_amt = appointment_payments.get_appointment_amount_paid(appt_db_id)
                refund_notice = ""
                if paid_amt > 0:
                    fmt = appointment_payments.format_inr
                    ref_res = appointment_payments.refund_appointment(
                        appointment_id=appt_db_id,
                        patient_id=a_pat_id or pat_id,
                        amount=paid_amt,
                        reason="Full refund on appointment cancellation",
                        conversation_code=conversation_code
                    )
                    if ref_res["success"]:
                        refund_notice = f"\n\n💳 *{refund_heading(ref_res['pending'])}: {fmt(ref_res['refunded'])}*\nRefund Reference: {', '.join(ref_res['references'])}"
                    else:
                        print(f"[CANCELLATION_REFUND_ERR] appointment={appt_db_id} due={paid_amt} refunded={ref_res['refunded']} error={ref_res['error']}")
                        refund_notice = f"\n\n💳 *Refund of {fmt(paid_amt)} is pending.* Our billing desk will complete it and confirm with you."
                
                resp = (
                    f"✅ *Appointment Cancelled Successfully*\n\n"
                    f"Your appointment has been cancelled successfully.{refund_notice}\n\n"
                    f"Appointment ID: *{b_id}*\n"
                    f"Doctor: *{doc_n}*\n"
                    f"Department: *{dept_n}*\n"
                    f"Date: *{d_str}*\n"
                    f"Time: *{format_time_12h(a_time)}*\n\n"
                    f"The appointment slot has been released."
                )
                # Bug 11: Provide existing navigation options, NO prompt for booking
                buttons = [
                    {"id": "btn_my_appts", "title": "My Appointments"},
                    {"id": "btn_hosp_info", "title": "Main Menu"}
                ]
                state["stage"] = None
                state["interactive_buttons"] = buttons
                state["intent"] = "CANCEL_APPOINTMENT"
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "CANCEL_APPOINTMENT", state)
                return {"response": resp, "intent": "CANCEL_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}
            else:
                err_msg = res.get("message") or "Failed to cancel appointment. Please try again later."
                resp = f"⚠️ *Cancellation Failed*\n\n{err_msg}"
                buttons = [
                    {"id": "btn_my_appts", "title": "My Appointments"},
                    {"id": "btn_hosp_info", "title": "Main Menu"}
                ]
                return {"response": resp, "intent": "CANCEL_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

        elif btn_id and btn_id.startswith("btn_reschedule_existing_"):
            try:
                appt_db_id = int(btn_id.split("btn_reschedule_existing_")[1])
            except (ValueError, IndexError):
                appt_db_id = None
            if appt_db_id and not sender_owns_booking(conversation_code, state, appt_db_id):
                resp = "Unable to process request. Appointment record does not match selected patient."
                buttons = [{"id": "btn_my_appts", "title": "My Appointments"}]
                return {"response": resp, "intent": "RESCHEDULE_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}
            pat_id = state.get("dependent_patient_id") or state.get("patient_id") or state.get("primary_patient_id")
            if appt_db_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                b_id, doc_id, dept_id, a_date, a_time, p_name, doc_n, dept_n, fee_val, paid_val = None, None, None, None, None, None, None, None, 0.0, 0.0
                try:
                    cur.execute("""
                        SELECT a.booking_id, a.doctor_id, a.department_id, a.appointment_date, a.appointment_time,
                               p.first_name || ' ' || COALESCE(p.last_name, ''),
                               d.display_name, dept.department_name, d.consultation_fee
                        FROM appointments a
                        JOIN patients p ON a.patient_id = p.id
                        JOIN doctors d ON a.doctor_id = d.id
                        JOIN departments dept ON a.department_id = dept.id
                        WHERE a.id = %s;
                    """, (appt_db_id,))
                    r = cur.fetchone()
                    if r:
                        b_id, doc_id, dept_id, a_date, a_time, p_name, doc_n, dept_n, fee_val = r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], (float(r[8]) if r[8] else 800.0)
                        
                        # What the patient actually paid for THIS appointment (net of refunds);
                        # never the doctor's fee re-derived as "paid".
                        paid_val = float(appointment_payments.get_appointment_amount_paid(appt_db_id, cur=cur))
                finally:
                    cur.close()
                    conn.close()

                if b_id and doc_id:
                    state["modifying_booking_id"] = b_id
                    state["selected_booking_id"] = b_id
                    state["original_paid_amount"] = paid_val
                    state["selected_doctor_id"] = doc_id
                    state["selected_department_id"] = dept_id
                    state["entities"]["booking_id"] = b_id
                    state["entities"]["doctor_id"] = doc_id
                    state["entities"]["department_id"] = dept_id
                    state["entities"]["appointment_date"] = str(a_date)
                    state["entities"]["appointment_time"] = str(a_time)[:5]
                    sync_selected_doctor_state(state, doc_id)

                    d_str = a_date.strftime("%d %b %Y") if hasattr(a_date, "strftime") else str(a_date)
                    t_str = format_time_12h(str(a_time)[:5])
                    resp = (
                        f"📅 *Modify / Reschedule Appointment {b_id}*\n\n"
                        f"Current Appointment Details:\n"
                        f"• *Patient*: {p_name or 'Patient'}\n"
                        f"• *Doctor*: {doc_n}\n"
                        f"• *Department*: {dept_n}\n"
                        f"• *Date*: {d_str}\n"
                        f"• *Time*: {t_str}\n"
                        f"• *Amount Paid*: {appointment_payments.format_inr(paid_val)}\n\n"
                        f"What detail would you like to change?"
                    )
                    buttons = [
                        {"id": "btn_chg_date",   "title": "Change Date"},
                        {"id": "btn_chg_time",   "title": "Change Time"},
                        {"id": "btn_chg_doctor", "title": "Change Doctor"},
                        {"id": "btn_my_appts",   "title": "My Appointments"}
                    ]
                    state["interactive_buttons"] = buttons
                    state["intent"] = "RESCHEDULE_APPOINTMENT"
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "RESCHEDULE_APPOINTMENT", state)
                    return {"response": resp, "intent": "RESCHEDULE_APPOINTMENT", "language": current_lang, "interactive_buttons": buttons}

    # ── NEW: Dynamic button fast-path handlers ──────────────────────────────────
    # These handle btn_select_pat_{id}, btn_switch_patient, btn_doc_{id}, btn_dep_{id}, btn_slot_{HH:MM}, btn_date_*, btn_chg_*
    # They are resolved here BEFORE the LLM router to avoid expensive LLM calls for
    # simple structured button selections.
    if btn_id and (btn_id.startswith("btn_select_pat_") or btn_id.startswith("btn_select_patient_")):
        try:
            raw_pid = btn_id.replace("btn_select_patient_", "").replace("btn_select_pat_", "")
            target_pat_id = int(raw_pid)
        except (ValueError, TypeError):
            target_pat_id = None

        w_num = extract_whatsapp_number(conversation_code, state)
        all_pats = patient_id_service.get_all_patients_by_phone(w_num)
        valid_pat = next((p for p in all_pats if p["id"] == target_pat_id), None) if target_pat_id else None

        if not valid_pat:
            print(f"[SECURITY_WARNING] Selected patient_id {target_pat_id} not linked to WhatsApp number {w_num}")
            return prompt_patient_selection(conversation_code, state, current_lang, action_intent="PATIENT_PROFILE", custom_prompt="Invalid profile selected. Please select one of your registered profiles:")

        # Persist active patient context
        state["selected_patient_id"] = valid_pat["id"]
        state["patient_id"] = valid_pat["id"]
        state.setdefault("entities", {})["patient_id"] = valid_pat["id"]
        state["patient_identification_stage"] = "COMPLETED"
        state["pending_stage"] = None

        # Reset patient-specific transient state (isolation across patient switch)
        state["modifying_booking_id"] = None
        state["selected_booking_id"] = None
        state["selected_doctor_id"] = None
        state["selected_doctor_name"] = None
        state["selected_department_id"] = None
        state["selected_department_name"] = None
        state["doctor_name"] = None
        state["department_name"] = None
        state.setdefault("entities", {})
        state["entities"]["doctor_id"] = None
        state["entities"]["department_id"] = None
        state["entities"]["appointment_date"] = None
        state["entities"]["appointment_time"] = None
        state["entities"]["reason"] = None
        state["entities"]["symptoms"] = []
        state["payment_context"] = None
        state["payment_id"] = None
        state["bill_id"] = None
        state["profile_update_field"] = None
        state["profile_update_stage"] = None
        state["dependent_patient_id"] = None
        state["dependent_name"] = None

        pending_action = state.get("pending_action_intent") or "PATIENT_PROFILE"
        state["pending_action_intent"] = None

        state_manager.save_conversation_state(conversation_code, state)

        if pending_action in ["BOOK_APPOINTMENT", "DEPENDENT_BOOKING", "APPOINTMENT_CONFIRMATION"]:
            state["booking_stage"] = "AWAITING_SYMPTOM"
            state["previous_question"] = "ask_booking_symptom"
            state["active_workflow"] = "BOOKING"
            state["intent"] = "BOOK_APPOINTMENT"
            p_full_name = format_patient_full_name(valid_pat.get("first_name"), valid_pat.get("last_name"), valid_pat.get("full_name"))
            p_code = str(valid_pat.get("patient_code") or f"P{valid_pat['id']}").strip().strip("`")
            resp = f"Booking for: *{p_full_name}* (`{p_code}`)\n\n" + language_service.translate_response("ASK_BOOKING_REASON", current_lang)
            state["interactive_buttons"] = []
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
            return {
                "response": resp,
                "intent": "BOOK_APPOINTMENT",
                "language": current_lang,
                "interactive_buttons": []
            }
        elif pending_action == "MY_APPOINTMENTS":
            return build_my_appointments_response(conversation_code, state, current_lang)
        elif pending_action in ["PATIENT_REPORTS", "PATIENT_DOCUMENTS"]:
            return build_patient_reports_response(conversation_code, state, current_lang)
        elif pending_action in ["BILLING_AND_PAYMENTS", "BILLING"]:
            return build_billing_response(conversation_code, state, current_lang)
        else:
            return build_patient_profile_response(conversation_code, state, current_lang)

    elif btn_id == "btn_switch_patient" or ((message_text or "").strip().lower() in ["switch patient", "change patient", "switch profile"]):
        return handle_switch_patient_flow(conversation_code, state, current_lang)

    elif btn_id and btn_id.startswith("btn_doc_"):
        try:
            pressed_doc_id = int(btn_id.split("btn_doc_")[1])
        except (ValueError, IndexError):
            pressed_doc_id = None
        if pressed_doc_id:
            print(f"[BUTTON_ROUTING] Doctor button tap: doc_id={pressed_doc_id}")
            sync_selected_doctor_state(state, pressed_doc_id)
            doc_info = resolve_doctor_details(pressed_doc_id)
            state["conversation_state"] = "DOCTOR_SELECTED"
            state["intent"] = "BOOK_APPOINTMENT"
            state["booking_stage"] = None
            state["confirmation_pending"] = False
            preserved_date = state["entities"].get("appointment_date")
            if preserved_date:
                target_date = preserved_date
                state["entities"]["appointment_date"] = target_date
                state["entities"]["appointment_time"] = None

                details_parts = [f"👨‍⚕️ *{doc_info['name']}*", f"🏥 *Department*: {doc_info['department']}"]
                if doc_info.get("qualification"):
                    details_parts.append(f"🎓 *Qualification*: {doc_info['qualification']}")
                if doc_info.get("experience_years"):
                    details_parts.append(f"💼 *Experience*: {doc_info['experience_years']} years")
                if doc_info.get("consultation_fee"):
                    fee_val = doc_info["consultation_fee"]
                    fee_str = f"₹{fee_val:.0f}" if (isinstance(fee_val, float) and fee_val.is_integer()) or isinstance(fee_val, int) else f"₹{fee_val}"
                    details_parts.append(f"💵 *Consultation Fee*: {fee_str}")
                details_header = "\n".join(details_parts)

                res_slots = tool_registry.tool_get_available_slots(conversation_code, pressed_doc_id, target_date)
                slots_list = res_slots.get("slots", []) if res_slots.get("success") else []

                if slots_list:
                    return build_verified_slot_selection_response(conversation_code, state, pressed_doc_id, doc_info, target_date, slots_list, details_header, current_lang, "BOOK_APPOINTMENT")
                else:
                    return build_verified_date_selection_response(conversation_code, state, pressed_doc_id, doc_info, failed_date=target_date, current_lang=current_lang, intent="BOOK_APPOINTMENT")
            else:
                # Patient has NOT specified a date yet -> Ask for appointment date!
                return build_verified_date_selection_response(conversation_code, state, pressed_doc_id, doc_info, current_lang=current_lang, intent="BOOK_APPOINTMENT")

    elif btn_id and (btn_id.startswith("btn_dept_") or btn_id.startswith("btn_dep_")):
        pressed_id = None
        if btn_id.startswith("btn_dept_"):
            try:
                pressed_id = int(btn_id.split("btn_dept_")[1])
            except (ValueError, IndexError):
                pressed_id = None
        else:
            try:
                pressed_id = int(btn_id.split("btn_dep_")[1])
            except (ValueError, IndexError):
                pressed_id = None

        # Check if pressed_id is a valid active department ID
        dept_row = None
        if pressed_id:
            conn_dept = db_config.get_db_connection()
            cur_dept = conn_dept.cursor()
            try:
                cur_dept.execute("SELECT id, department_name FROM departments WHERE id = %s AND status = 'ACTIVE';", (pressed_id,))
                dept_row = cur_dept.fetchone()
            finally:
                cur_dept.close()
                conn_dept.close()

        if dept_row:
            dept_id, dept_name = dept_row[0], dept_row[1]
            print(f"[BUTTON_ROUTING] Department button tap: dept_id={dept_id}, dept_name={dept_name}")
            state["selected_department_id"] = dept_id
            state["selected_department_name"] = dept_name
            state["department_name"] = dept_name
            state.setdefault("entities", {})["department_id"] = dept_id
            state["entities"]["department_name"] = dept_name
            state["selected_doctor_id"] = None
            state["selected_doctor_name"] = None
            state["doctor_name"] = None

            conn_docs = db_config.get_db_connection()
            cur_docs = conn_docs.cursor()
            docs = []
            try:
                cur_docs.execute("""
                    SELECT id, display_name, specialization, experience_years, consultation_fee, qualification
                    FROM doctors
                    WHERE department_id = %s AND status = 'ACTIVE'
                    ORDER BY display_name ASC;
                """, (dept_id,))
                docs = cur_docs.fetchall()
            finally:
                cur_docs.close()
                conn_docs.close()

            curr_intent = state.get("intent", "FIND_DOCTOR")
            if not docs:
                resp_text = f"🏥 *{dept_name} Department*\n\nThere are currently no active doctors listed in {dept_name}."
                state["interactive_buttons"] = [language_service.get_translated_button("btn_main_menu", current_lang)]
            else:
                doc_lines = []
                buttons = []
                for d in docs:
                    d_id, d_name, d_spec, d_exp, d_fee, d_qual = d[0], d[1], d[2], d[3], d[4], d[5]
                    clean_n = d_name.replace("Dr. Dr.", "Dr.").strip() if d_name else "Doctor"
                    exp_str = f" ({d_exp} yrs exp)" if d_exp else ""
                    qual_str = f" · {d_qual}" if d_qual else ""
                    fee_str = f" · ₹{int(d_fee)}" if d_fee else ""
                    doc_lines.append(f"• *{clean_n}*{qual_str}{exp_str}{fee_str}")
                    buttons.append({"id": f"btn_doc_{d_id}", "title": clean_n[:20]})

                doc_block = "\n".join(doc_lines)
                if curr_intent == "DOCTOR_AVAILABILITY":
                    resp_text = (
                        f"🏥 *{dept_name} Department* — Doctor Availability\n\n"
                        f"Here are the active specialists in *{dept_name}*:\n"
                        f"{doc_block}\n\n"
                        f"Which doctor would you like to check availability for?"
                    )
                else:
                    curr_intent = "FIND_DOCTOR"
                    resp_text = (
                        f"👨‍⚕️ *{dept_name} Department Specialists*\n\n"
                        f"{doc_block}\n\n"
                        f"Tap a doctor below to view their schedule or book an appointment:"
                    )
                state["interactive_buttons"] = buttons[:3]

            state["intent"] = curr_intent
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp_text, current_lang, curr_intent, state)
            return {
                "response": resp_text,
                "intent": curr_intent,
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        # Otherwise fallback to dependent patient lookup if pressed_id matched a patient
        pressed_dep_id = pressed_id
        if pressed_dep_id:
            print(f"[BUTTON_ROUTING] Dependent button tap: dep_id={pressed_dep_id}")
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            dep_name = None
            try:
                cur.execute("SELECT first_name, last_name FROM patients WHERE id = %s AND status = 'ACTIVE';", (pressed_dep_id,))
                p_row = cur.fetchone()
                if p_row:
                    dep_name = f"{p_row[0]} {p_row[1] or ''}".strip()
            finally:
                cur.close()
                conn.close()
            if dep_name:
                state["patient_id"] = pressed_dep_id
                state["dependent_patient_id"] = pressed_dep_id
                state["dependent_name"] = dep_name
                state["entities"]["patient_id"] = pressed_dep_id
                state["entities"]["patient_name_override"] = dep_name
                state["dependent_collected"] = True
                state["pending_stage"] = None
                state["previous_question"] = None
                resp = (
                    f"Booking for *{dep_name}* ✅\n\n"
                    f"Which health problem or symptom would you like to book for?"
                )
                state["intent"] = "BOOK_APPOINTMENT"
                state["booking_stage"] = "AWAITING_SYMPTOM"
                state["previous_question"] = "ask_booking_symptom"
                state["interactive_buttons"] = []
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
                return {
                    "response": resp,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": []
                }

    elif btn_id and btn_id.startswith("btn_slot_"):
        try:
            pressed_time = btn_id.split("btn_slot_")[1]  # e.g. "09:00"
        except IndexError:
            pressed_time = None
        if pressed_time:
            doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
            if doc_id:
                state["selected_doctor_id"] = int(doc_id)
                state.setdefault("entities", {})["doctor_id"] = int(doc_id)
            appt_date = state["entities"].get("appointment_date")
            print(f"[BUTTON_ROUTING] Slot button tap: time={pressed_time}")
            print(f"[DATE_STATE_DEBUG] btn_slot handler: doctor_id={doc_id}, appointment_date={appt_date}, appointment_time={pressed_time}, stage={state.get('conversation_state')}")
            state["entities"]["appointment_time"] = pressed_time
            state["intent"] = "BOOK_APPOINTMENT"
            # Validate that the slot is still available
            slot_valid = False
            if doc_id and appt_date:
                res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                avail = res_slots.get("slots", []) if res_slots.get("success") else []
                slot_valid = pressed_time in avail
            if slot_valid:
                # Slot is validated -> Move to Appointment Preview state
                doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General Medicine", "consultation_fee": 800}
                state["confirmation_pending"] = True
                state["conversation_state"] = "CONFIRMATION_PENDING"
                state["payment_status"] = None
                state["payment_id"] = None
                state["payment_reference"] = None

                # Get patient details for preview card
                pat_id = state.get("dependent_patient_id") or state.get("patient_id")
                pat_name = state["entities"].get("patient_name_override") or state.get("dependent_name")
                db_dob, db_gender, db_pat_code = None, None, state.get("dependent_patient_code") or state.get("patient_code")
                if pat_id:
                    conn = db_config.get_db_connection()
                    cur = conn.cursor()
                    try:
                        cur.execute("SELECT first_name, last_name, date_of_birth, gender, patient_code FROM patients WHERE id = %s;", (pat_id,))
                        p_row = cur.fetchone()
                        if p_row:
                            if not pat_name:
                                pat_name = f"{p_row[0]} {p_row[1] or ''}".strip()
                            db_dob = p_row[2]
                            db_gender = p_row[3]
                            if len(p_row) > 4 and p_row[4]:
                                db_pat_code = p_row[4]
                    finally:
                        cur.close()
                        conn.close()

                pat_code_val = db_pat_code or state.get("patient_code") or ""
                pat_code_line = f"Patient ID: {pat_code_val}\n" if pat_code_val else ""
                pat_dob_raw = state.get("dependent_dob") or db_dob or "-"
                pat_gender_raw = state.get("dependent_gender") or db_gender or "-"
                try:
                    dob_str_clean = str(pat_dob_raw).split("T")[0]
                    if "-" in dob_str_clean and len(dob_str_clean.split("-")[0]) == 4:
                        d_obj = datetime.datetime.strptime(dob_str_clean, "%Y-%m-%d").date()
                        pat_dob_val = d_obj.strftime("%d-%b-%Y")
                    else:
                        pat_dob_val = str(pat_dob_raw)
                except Exception:
                    pat_dob_val = str(pat_dob_raw)
                pat_gender_val = str(pat_gender_raw).capitalize() if pat_gender_raw and str(pat_gender_raw) != "-" else "-"
                reason = state["entities"].get("reason") or "General Consultation"

                modifying_b_id = state.get("modifying_booking_id")
                new_fee = doc_info.get("consultation_fee") or 800

                fee_line = ""
                if modifying_b_id:
                    orig_paid = get_appointment_paid_amount(booking_id=modifying_b_id)
                    state["original_paid_amount"] = orig_paid
                    settlement = appointment_payments.compute_reschedule_settlement(orig_paid, new_fee)
                    fmt = appointment_payments.format_inr
                    if settlement["refund_due"] > 0:
                        fee_line = f"\nNew Fee: {fmt(settlement['new_fee'])} | Originally Paid: {fmt(settlement['amount_paid'])}\n💰 *{'Refund' if payment_gateway_service.is_razorpay_enabled() else 'Mock Refund'}: {fmt(settlement['refund_due'])}*"
                    elif settlement["additional_due"] > 0:
                        fee_line = f"\nNew Fee: {fmt(settlement['new_fee'])} | Originally Paid: {fmt(settlement['amount_paid'])}\n💳 *Balance Due: {fmt(settlement['additional_due'])}*"
                    else:
                        fee_line = f"\nConsultation Fee: {fmt(settlement['new_fee'])} (Already Paid — No Extra Charge)"

                card_details = {
                    "patient_name": pat_name or "Patient",
                    "patient_code": pat_code_val,
                    "dob": pat_dob_val,
                    "gender": pat_gender_val,
                    "reason": reason,
                    "department": doc_info["department"],
                    "doctor": doc_info["name"],
                    "date": appt_date,
                    "time": format_time_12h(pressed_time)
                }
                resp = language_service.format_appointment_confirmation_card(card_details, current_lang)
                if fee_line:
                    resp += f"\n{fee_line}"
                confirm_btn_id = "btn_confirm_modification" if modifying_b_id else "btn_confirm_appt"
                confirm_buttons = [
                    language_service.get_translated_button(confirm_btn_id, current_lang),
                    language_service.get_translated_button("btn_change_appt", current_lang),
                    language_service.get_translated_button("btn_cancel_appt", current_lang)
                ]
                state["interactive_buttons"] = confirm_buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
                return {
                    "response": resp,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": confirm_buttons
                }
            else:
                # Slot is gone — show fresh available slots
                doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General"}
                state["entities"]["appointment_time"] = None
                if doc_id and appt_date:
                    res_slots2 = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                    avail2 = res_slots2.get("slots", []) if res_slots2.get("success") else []
                    if avail2:
                        res_p = build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, avail2, current_lang=current_lang, intent="BOOK_APPOINTMENT")
                        res_p["response"] = f"Sorry, *{format_time_12h(pressed_time)}* is no longer available.\n\n" + res_p["response"]
                        return res_p
                    else:
                        return build_verified_date_selection_response(conversation_code, state, doc_id, doc_info, failed_date=appt_date, current_lang=current_lang, intent="BOOK_APPOINTMENT")
                else:
                    resp = "I couldn't verify the slot. Please try selecting again or type your preferred time."
                    new_slot_buttons = []
                state["interactive_buttons"] = new_slot_buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
                return {
                    "response": resp,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": new_slot_buttons
                }

    elif btn_id == "btn_date_custom":
        print("[BUTTON_ROUTING] Choose Another Date button tap: btn_date_custom")
        doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
        doc_name = "the doctor"
        if doc_id:
            doc_info = resolve_doctor_details(doc_id)
            if doc_info and doc_info.get("name"):
                doc_name = doc_info["name"]
        state["conversation_state"] = "DATE_REQUIRED"
        state["entities"]["appointment_date"] = None
        state["entities"]["appointment_time"] = None
        resp = f"Please enter or select the date you prefer to consult *{doc_name}* (e.g., 18th September or 2026-09-18):"
        state["interactive_buttons"] = []
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
        return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": []}

    elif btn_id in ["btn_date_today", "btn_date_tomorrow"] or (btn_id and btn_id.startswith("btn_date_")):
        try:
            import pytz
            ist = pytz.timezone("Asia/Kolkata")
        except ImportError:
            from zoneinfo import ZoneInfo
            ist = ZoneInfo("Asia/Kolkata")
        today = datetime.datetime.now(ist).date()
        if btn_id == "btn_date_today":
            target_date = today.strftime("%Y-%m-%d")
        elif btn_id == "btn_date_tomorrow":
            target_date = (today + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            try:
                target_date = btn_id.split("btn_date_")[1]  # e.g. "2026-09-15"
            except IndexError:
                target_date = (today + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id") or state.get("doctor_id")
        if not doc_id and state.get("selected_doctor_name"):
            conn_d = db_config.get_db_connection()
            cur_d = conn_d.cursor()
            try:
                cur_d.execute("SELECT id FROM doctors WHERE display_name ILIKE %s AND status = 'ACTIVE';", (f"%{state['selected_doctor_name']}%",))
                row_d = cur_d.fetchone()
                if row_d:
                    doc_id = row_d[0]
            finally:
                cur_d.close()
                conn_d.close()

        if doc_id:
            sync_selected_doctor_state(state, doc_id)

        print(f"[BUTTON_ROUTING] Date button tap: date={target_date}, doc_id={doc_id}")
        print(f"[DATE_STATE_DEBUG] btn_date handler: setting appointment_date={target_date}, clearing appointment_time")
        state["entities"]["appointment_date"] = target_date
        state["entities"]["appointment_time"] = None
        state["selected_slot_id"] = None
        state["booking_stage"] = "AWAITING_TIME"
        state["conversation_state"] = "TIME_REQUIRED"
        state["intent"] = "BOOK_APPOINTMENT"

        if doc_id:
            doc_info = resolve_doctor_details(doc_id)
            res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, target_date)
            slots_list = res_slots.get("slots", []) if res_slots.get("success") else []
            if slots_list:
                return build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, target_date, slots_list, current_lang=current_lang, intent="BOOK_APPOINTMENT")
            else:
                return build_verified_date_selection_response(conversation_code, state, doc_id, doc_info, failed_date=target_date, current_lang=current_lang, intent="BOOK_APPOINTMENT")
        else:
            # Check if department is active in state to prevent resetting to General Medicine
            dept_id = state.get("selected_department_id") or state.get("entities", {}).get("department_id")
            dept_name = state.get("selected_department_name") or state.get("department_name")
            if dept_id or dept_name:
                state["booking_stage"] = "AWAITING_DOCTOR"
                state["conversation_state"] = "DOCTOR_SELECTION_REQUIRED"

    elif btn_id in ["btn_change_time", "btn_chg_time"] or (message_text and message_text.strip().lower() in ["change time", "btn_change_time"]):
        print("[BUTTON_ROUTING] Change time button tap")
        state["entities"]["appointment_time"] = None
        state["confirmation_pending"] = False
        doc_id = state["entities"].get("doctor_id")
        appt_date = state["entities"].get("appointment_date")
        if doc_id and appt_date:
            doc_info = resolve_doctor_details(doc_id)
            res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
            slots_list = res_slots.get("slots", []) if res_slots.get("success") else []
            if slots_list:
                return build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, slots_list, current_lang=current_lang, intent="BOOK_APPOINTMENT")

    elif btn_id == "btn_change_appt":
        print("[BUTTON_ROUTING] Change appointment button tap: btn_change_appt")
        state["confirmation_pending"] = False
        state["change_pending"] = True
        resp = "What detail would you like to change?"
        chg_buttons = [
            {"id": "btn_chg_doctor", "title": "Doctor"},
            {"id": "btn_chg_date",   "title": "Date"},
            {"id": "btn_chg_time",   "title": "Time"},
            {"id": "btn_chg_reason", "title": "Reason"},
            {"id": "btn_chg_name",   "title": "Patient Name"},
        ]
        state["interactive_buttons"] = chg_buttons
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
        return {
            "response": resp,
            "intent": "BOOK_APPOINTMENT",
            "language": current_lang,
            "interactive_buttons": chg_buttons
        }

    elif btn_id in ["btn_chg_name", "btn_chg_date", "btn_chg_time", "btn_chg_doctor", "btn_chg_reason"]:
        print(f"[BUTTON_ROUTING] Change-details button tap: {btn_id}")
        field_map = {
            "btn_chg_name":   "patient_name",
            "btn_chg_date":   "date",
            "btn_chg_time":   "time",
            "btn_chg_doctor": "doctor",
            "btn_chg_reason": "reason",
        }
        chosen_field = field_map[btn_id]
        state["change_pending"] = False
        state["change_pending_field"] = chosen_field
        state["confirmation_pending"] = False
        state["intent"] = "BOOK_APPOINTMENT"
        if chosen_field == "patient_name":
            resp = "Please enter the updated *patient full name*:"
            state["interactive_buttons"] = []
        elif chosen_field == "date":
            state["entities"]["appointment_date"] = None
            state["entities"]["appointment_time"] = None
            doc_id = state["entities"].get("doctor_id")
            if doc_id:
                doc_info = resolve_doctor_details(doc_id)
                return build_verified_date_selection_response(conversation_code, state, doc_id, doc_info, current_lang=current_lang, intent="BOOK_APPOINTMENT")
            resp = "Please enter your updated preferred appointment date (e.g. *tomorrow*, *Monday*, *15 Sep*):"
            state["interactive_buttons"] = []
        elif chosen_field == "time":
            state["entities"]["appointment_time"] = None
            doc_id = state["entities"].get("doctor_id")
            appt_date = state["entities"].get("appointment_date")
            slot_buttons = []
            if doc_id and appt_date:
                res_alt = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                if res_alt.get("slots"):
                    slot_buttons = [{"id": f"btn_slot_{s}", "title": format_time_12h(s)} for s in res_alt["slots"]]
            resp = "Please choose your updated preferred appointment time:"
            state["interactive_buttons"] = slot_buttons
        elif chosen_field == "doctor":
            dept_id = state.get("selected_department_id") or state.get("entities", {}).get("department_id")
            doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
            if not dept_id and doc_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("SELECT department_id FROM doctors WHERE id = %s;", (doc_id,))
                    r_dep = cur.fetchone()
                    if r_dep:
                        dept_id = r_dep[0]
                finally:
                    cur.close()
                    conn.close()

            if dept_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                docs, dept_name = [], "Department"
                try:
                    cur.execute("SELECT department_name FROM departments WHERE id = %s;", (dept_id,))
                    d_row = cur.fetchone()
                    if d_row:
                        dept_name = d_row[0]
                    cur.execute("""
                        SELECT id, display_name, specialization, experience_years, consultation_fee, qualification
                        FROM doctors
                        WHERE department_id = %s AND status = 'ACTIVE'
                        ORDER BY display_name ASC;
                    """, (dept_id,))
                    docs = cur.fetchall()
                finally:
                    cur.close()
                    conn.close()

                if docs:
                    doc_lines = []
                    buttons = []
                    for d in docs:
                        d_id, d_name, d_spec, d_exp, d_fee, d_qual = d[0], d[1], d[2], d[3], d[4], d[5]
                        clean_n = d_name.replace("Dr. Dr.", "Dr.").strip() if d_name else "Doctor"
                        qual_str = f" · {d_qual}" if d_qual else ""
                        exp_str = f" ({d_exp} yrs exp)" if d_exp else ""
                        fee_str = f" · ₹{int(d_fee)}" if d_fee else ""
                        doc_lines.append(f"• *{clean_n}*{qual_str}{exp_str}{fee_str}")
                        buttons.append({"id": f"btn_doc_{d_id}", "title": clean_n[:20]})

                    doc_block = "\n".join(doc_lines)
                    resp = (
                        f"👨‍⚕️ *{dept_name} Department Specialists*\n\n"
                        f"Here are the active specialists in *{dept_name}*:\n\n"
                        f"{doc_block}\n\n"
                        f"Please tap a doctor to switch your appointment:"
                    )
                    state["interactive_buttons"] = buttons[:3]
                else:
                    resp = f"No active doctors found in *{dept_name}*."
                    state["interactive_buttons"] = [language_service.get_translated_button("btn_main_menu", current_lang)]
            else:
                resp = "Which doctor or department would you like to switch to?"
                state["interactive_buttons"] = []
        else:  # reason
            resp = "Please enter your updated reason for visit:"
            state["interactive_buttons"] = []
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "BOOK_APPOINTMENT", state)
        return {
            "response": resp,
            "intent": "BOOK_APPOINTMENT",
            "language": current_lang,
            "interactive_buttons": state["interactive_buttons"]
        }

    # ── END: Dynamic button fast-path handlers ───────────────────────────────────

    # Resolve patient ID from patient_code if passed from the payload
    if not state.get("patient_id") and patient_code:
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM patients WHERE patient_code = %s AND status = 'ACTIVE';", (patient_code,))
            row = cur.fetchone()
            if row:
                state["patient_id"] = row[0]
                state["entities"]["patient_id"] = row[0]
                cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (row[0], conversation_code))
                conn.commit()
        except Exception as e:
            conn.rollback()
            print("Failed to resolve patient code:", e)
        finally:
            cur.close()
            conn.close()

    # Pre-resolve patient ID & info from active phone using Patient Identification Service (if not already resolved in state)
    if not state.get("patient_info") or not state.get("patient_id"):
        conn = None
        cur = None
        try:
            w_num = None
            if conversation_code and conversation_code.startswith("WA_"):
                parts = conversation_code.split("_")
                if len(parts) >= 2 and parts[1].isdigit():
                    w_num = parts[1]
            if not w_num:
                try:
                    conn = db_config.get_db_connection()
                    if conn:
                        cur = conn.cursor()
                        cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
                        row = cur.fetchone()
                        if row and row[0]:
                            w_num = row[0]
                finally:
                    if cur: cur.close()
                    if conn: conn.close()

            if w_num:
                id_res = patient_id_service.identify_patient_by_phone(w_num)
                if id_res.get("found") and not selected_guardian_child(conversation_code, state, id_res.get("patients")):
                    p_data = id_res.get("patient")
                    if not p_data and id_res.get("patients"):
                        sel_id = state.get("patient_id") or state.get("selected_patient_id")
                        if sel_id:
                            p_data = next((p for p in id_res["patients"] if p.get("id") == sel_id), None)
                        if not p_data:
                            p_data = id_res["patients"][0]
                    if p_data:
                        state["patient_id"] = p_data["id"]
                        state["entities"]["patient_id"] = p_data["id"]
                        state["patient_info"] = p_data
                    conn, cur = None, None
                    conn = None
                    cur = None
                    try:
                        conn = db_config.get_db_connection()
                        if conn:
                            cur = conn.cursor()
                            cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (p_data["id"], conversation_code))
                            conn.commit()
                    except Exception:
                        if conn: conn.rollback()
                    finally:
                        if cur: cur.close()
                        if conn: conn.close()
        except Exception as e:
            print("Failed to auto-resolve patient by phone:", e)

    # Apply override if specified
    if language_override:
        state["language"] = language_override.upper()
        
    current_lang = state.get("language", "ENGLISH")

    # Log incoming patient message
    # Use quick rule-based detector for audit DB log only (lightweight)
    turn_intent = intent_detector.detect_intent(message_text, state.get("intent", "GREETING"))
    log_message_to_db(conversation_code, "PATIENT", message_text, current_lang, turn_intent)

    # 2. Medical Safety Check — always deterministic, always first
    safety_response = safety_service.check_medical_safety(message_text, current_lang)
    if safety_response:
        turn_is_emergency = intent_detector.detect_intent(message_text, state["intent"]) == "EMERGENCY_GUIDANCE"
        final_intent = "EMERGENCY_GUIDANCE" if turn_is_emergency else "SYMPTOM_GUIDANCE"
        log_message_to_db(conversation_code, "AI_AGENT", safety_response, current_lang, final_intent, state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": final_intent,
            "response": safety_response,
            "missing_information": [],
            "tool_called": None
        }

    # 3. Language Shift Detection
    lang_shift = language_service.detect_language_shift(message_text)
    if lang_shift:
        state["language"] = lang_shift
        state["intent"] = "LANGUAGE_CHANGE"
        lang_msg = language_service.translate_response("LANGUAGE_CHANGED", lang_shift)
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", lang_msg, lang_shift, "LANGUAGE_CHANGE", state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": lang_shift,
            "intent": "LANGUAGE_CHANGE",
            "response": lang_msg,
            "missing_information": [],
            "tool_called": None
        }

    # 4. LLM-Powered Intent & Entity Routing (PRIMARY)
    #    Falls back to rule-based engine when LLM is unavailable.
    # ---------------------------------------------------------------------------
    msg_cleaned = (message_text or "").lower().strip()
    is_affirmative = msg_cleaned in [
        "yes", "sure", "ok", "okay", "please do", "yes please", "yeah", "yup",
        "சரி", "ஆம்", "हाँ", "हाँ जी", "అవును", "ശരി", "അതെ", "ಹೌದು", "جی", "جی ہاں"
    ]
    is_negative = msg_cleaned in [
        "no", "no thanks", "not now", "nope", "nay",
        "இல்லை", "வேண்டாம்", "नहीं", "नहीं धन्यवाद", "వద్దు", "లేదు",
        "വേണ്ട", "ഇല്ല", "ಬೇಡ", "ಇಲ್ಲ", "نہیں"
    ]

    # OK clean text fallback if no question active
    if msg_cleaned in ["ok", "okay", "thanks", "thank you"] and not state.get("previous_question") and not state.get("pending_stage") and not state.get("confirmation_pending"):
        state["intent"] = "GREETING"
        resp_ack = "You're welcome! 😊 How can I help you today?"
        log_message_to_db(conversation_code, "AI_AGENT", resp_ack, current_lang, "GREETING", state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": "GREETING",
            "response": resp_ack,
            "missing_information": [],
            "tool_called": None
        }

    # Intercept Booking ID (e.g. APT24321) or AWAITING_BOOKING_ID stage early
    safe_msg = message_text or ""
    is_awaiting_bid = state.get("pending_stage") == "AWAITING_BOOKING_ID" or state.get("previous_question") == "AWAITING_BOOKING_ID"
    if is_awaiting_bid:
        m_id = re.search(r"\b(APT-?\d+|\d{4,8})\b", safe_msg, re.IGNORECASE)
    else:
        m_id = re.search(r"\b(APT-?\d{3,8})\b", safe_msg, re.IGNORECASE)

    if m_id or is_awaiting_bid:
        msg_lwr = safe_msg.lower().strip()
        cancel_words = ["cancel", "exit", "stop", "back", "never mind", "nevermind"]
        if not any(w in msg_lwr for w in cancel_words):
            if m_id:
                b_id = m_id.group(1).upper()
                state["entities"]["booking_id"] = b_id
                state["pending_stage"] = None
                state["previous_question"] = None
                state["intent"] = "APPOINTMENT_STATUS"

                appt_info = fetch_appointment_details_by_booking_id(b_id) if sender_owns_booking(conversation_code, state, b_id) else None
                if appt_info:
                    resp_id = format_single_appointment_card(appt_info)
                else:
                    state["entities"]["booking_id"] = None
                    resp_id = f"Could not find an appointment with Booking ID *{b_id}*. Please check the ID and try again."

                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp_id, current_lang, "APPOINTMENT_STATUS", state)
                return {
                    "response": resp_id,
                    "intent": "APPOINTMENT_STATUS",
                    "language": current_lang,
                    "interactive_buttons": [
                        {"id": "btn_book_appt", "title": "Book Appointment"},
                        {"id": "btn_hosp_info", "title": "Hospital Information"}
                    ]
                }
            else:
                resp_id = (
                    "That doesn't look like a valid Booking ID (e.g. APT10001).\n\n"
                    "Please provide a valid Booking ID, or reply 'cancel' to exit."
                )
                state["previous_question"] = "AWAITING_BOOKING_ID"
                state["pending_stage"] = "AWAITING_BOOKING_ID"
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp_id, current_lang, "APPOINTMENT_STATUS", state)
                return {
                    "response": resp_id,
                    "intent": "APPOINTMENT_STATUS",
                    "language": current_lang,
                    "interactive_buttons": []
                }

    # Retrieve recent conversation history for LLM context
    recent_history = llm_intent_router.get_recent_conversation_history(conversation_code, max_turns=6)

    # Run LLM Intent Router
    llm_route = llm_intent_router.route_patient_message_llm(
        message_text=message_text,
        current_state=state,
        conversation_history=recent_history,
    )

    # ── Language update from LLM router ──────────────────────────────────────
    if llm_route.get("language") and llm_route["language"] != "ENGLISH":
        state["language"] = llm_route["language"]
        current_lang = state["language"]

    # ── Detect intent from LLM result ────────────────────────────────────────
    # Map canonical 12-intent names back to the names used by downstream handlers
    LLM_TO_HANDLER_INTENT = {
        "PATIENT_REGISTRATION":  "REGISTER_PATIENT",
        "DEPENDENT_BOOKING":     "BOOK_APPOINTMENT",   # handled via sub-flow
        "APPOINTMENT_CONFIRMATION": "BOOK_APPOINTMENT",
        "PATIENT_DETAILS_UPDATE": "PATIENT_PROFILE",
        "DOCTOR_AVAILABILITY":   "DOCTOR_AVAILABILITY",
    }
    llm_intent_name = llm_route.get("intent", "UNKNOWN")
    detected_intent = LLM_TO_HANDLER_INTENT.get(llm_intent_name, llm_intent_name)

    GREETING_WORDS = {
        "hello", "hi", "hey", "good morning", "good afternoon", "good evening",
        "namaste", "vanakkam", "namaskara", "helo", "hii", "hiii", "greetings"
    }
    ACK_WORDS = {
        "ok", "okay", "thanks", "thank you", "thanks!", "great", "fine", "alright", "k", "sure", "noted"
    }
    msg_clean_greeting = safe_msg.lower().strip().rstrip("!.,")
    is_ack = (msg_clean_greeting in ACK_WORDS) and not state.get("confirmation_pending") and not state.get("pending_stage")
    FAREWELL_KEYWORDS = ["bye", "goodbye", "good bye", "see you", "take care", "good night", "பாய்", "வணக்கம்"]
    is_farewell_msg = llm_intent_name == "GOODBYE" or any(kw in msg_clean_greeting for kw in FAREWELL_KEYWORDS)

    reg_stage_check = state.get("registration_stage") or state.get("patient_identification_stage")
    is_in_registration_flow = (
        state.get("registration_stage") not in ["COMPLETED"] and
        state.get("patient_identification_stage") not in ["COMPLETED"] and
        (
            state.get("active_workflow") == "REGISTRATION" or
            state.get("conversation_state") in ["REGISTER_NEW_PATIENT", "AWAITING_NAME", "AWAITING_DOB", "AWAITING_GENDER"] or
            reg_stage_check in ["AWAITING_NAME", "AWAITING_DOB", "AWAITING_GENDER", "REGISTRATION"] or
            state.get("intent") in ["REGISTER_PATIENT", "PATIENT_REGISTRATION"] or
            (state.get("booking_stage") or "").startswith("REGISTERING_")
        )
    ) and not state.get("registration_completed")

    if is_in_registration_flow:
        msg_lwr = safe_msg.lower().strip()
        cancel_words = ["cancel", "exit", "stop", "never mind", "nevermind", "main menu"]
        if any(w in msg_lwr for w in cancel_words) or btn_id == "btn_main_menu":
            state["active_workflow"] = None
            state["registration_stage"] = None
            state["patient_identification_stage"] = None
            state["conversation_state"] = "ACTIVE"
            state["intent"] = "GREETING"
            detected_intent = "GREETING"
        else:
            detected_intent = "REGISTER_PATIENT"
            state["intent"] = "REGISTER_PATIENT"
    elif is_farewell_msg:
        detected_intent = "GOODBYE"
        state["intent"] = "GOODBYE"
        state["booking_stage"] = None
        state["pending_stage"] = None
        state["previous_question"] = None
        state["confirmation_pending"] = False
    elif state.get("confirmation_pending"):
        detected_intent = "BOOK_APPOINTMENT"
        llm_intent_name = "BOOK_APPOINTMENT"
        state["intent"] = "BOOK_APPOINTMENT"
        state["booking_stage"] = conversation_stages.Stage.AWAITING_CONFIRMATION.value
    elif state.get("reg_confirmation_pending"):
        detected_intent = "REGISTER_PATIENT"
        state["intent"] = "REGISTER_PATIENT"
    elif msg_clean_greeting in GREETING_WORDS or is_ack or llm_intent_name in ["GREETING", "THANK_YOU"]:
        detected_intent = "GREETING"
        state["intent"] = "GREETING"
        state["booking_stage"] = None
        state["pending_stage"] = None
        state["previous_question"] = None
        state["dependent_collection_stage"] = None
        state["dependent_collected"] = False
        state["confirmation_pending"] = False
        state["department_name"] = None
        state["doctor_name"] = None
        if is_ack:
            state["is_acknowledgement"] = True
        state["entities"] = {
            "patient_id":      state.get("patient_id"),
            "doctor_id":       None,
            "department_id":   None,
            "appointment_date": None,
            "appointment_time": None,
            "booking_id":      None,
            "reason":          None,
            "symptoms":        []
        }

    # Multi-patient selection gate: intercept patient-specific intents before downstream execution
    patient_specific_intents = [
        "BOOK_APPOINTMENT", "PATIENT_PROFILE", "PATIENT_DETAILS", "PATIENT_ID",
        "MY_APPOINTMENTS", "APPOINTMENT_STATUS", "CANCEL_APPOINTMENT", "CANCEL",
        "RESCHEDULE_APPOINTMENT", "RESCHEDULE", "PATIENT_REPORTS", "PATIENT_DOCUMENTS",
        "BILLING_AND_PAYMENTS", "BILLING", "PAYMENT", "PRE_ADMISSION",
        "PROFILE_UPDATE", "PATIENT_DETAILS_UPDATE", "CHANGE_PROFILE"
    ]
    is_show_all = any(phrase in safe_msg.lower() for phrase in ["all profile", "all profiles", "registered in this number", "registered with this number"])

    is_in_registration = (state.get("active_workflow") == "REGISTRATION" or 
                          state.get("conversation_state") == "REGISTER_NEW_PATIENT" or 
                          state.get("registration_stage") in ["AWAITING_NAME", "AWAITING_DOB", "AWAITING_GENDER"])

    if (detected_intent in patient_specific_intents or is_show_all) and not is_in_registration:
        w_num = conversation_code.replace("WA_", "").split("_")[0]
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
            r = cur.fetchone()
            if r and r[0]:
                w_num = r[0]
        finally:
            cur.close()
            conn.close()

        all_pats = patient_id_service.get_all_patients_by_phone(w_num)
        if len(all_pats) > 1:
            msg_lower = safe_msg.lower()
            matching_pats = []
            for p in all_pats:
                p_code = (p.get("patient_code") or f"P{p['id']}").upper()
                f_name = (p.get("first_name") or "").lower()
                full_name = (p.get("full_name") or f"{f_name} {p.get('last_name','')}".strip()).lower()
                if (p_code and p_code in safe_msg.upper()) or (full_name and full_name in msg_lower) or (f_name and f_name in msg_lower and len(f_name) > 2):
                    matching_pats.append(p)

            if len(matching_pats) == 1 and not is_show_all:
                state["selected_patient_id"] = matching_pats[0]["id"]
                state["patient_id"] = matching_pats[0]["id"]
                state.setdefault("entities", {})["patient_id"] = matching_pats[0]["id"]
            elif len(matching_pats) > 1 and not is_show_all:
                return prompt_patient_selection(conversation_code, state, current_lang, action_intent=detected_intent, custom_prompt="I found multiple patient profiles matching that name. Which patient would you like to continue with?")
            elif not state.get("selected_patient_id") or is_show_all:
                custom_p = "You have multiple patient profiles registered with this WhatsApp number. Please select the profile you would like to access." if is_show_all else None
                return prompt_patient_selection(conversation_code, state, current_lang, action_intent=detected_intent, custom_prompt=custom_p)

    # Persist booking_for & relationship for dependent flow (Fix 4 / Bug 1 fix)
    _subj = llm_route.get("appointment_subject")
    _b_for = llm_route.get("booking_for")
    _rel = llm_route.get("relationship")

    # Use word-boundary regex for dependent keywords so "Wilson" doesn't match "son"
    _dep_kw_pattern = re.compile(r"\b(son|daughter|child|kid|wife|husband|mother|father|mom|dad|baby|infant|sibling|brother|sister)\b", re.IGNORECASE)
    _msg_has_explicit_dep = bool(_dep_kw_pattern.search(safe_msg))

    # Only reset dependent state to SELF when:
    #   a) The router explicitly returned booking_for=SELF or appointment_subject=SELF, AND
    #   b) The current message does NOT contain explicit dependent keywords.
    # This prevents "Wilson M" (contains "son" as substring) from triggering SELF reset
    # while preserving correct reset for true SELF requests like "I have hair loss".
    if (_b_for == "SELF" or _subj == "SELF") and not _msg_has_explicit_dep:
        state["booking_for"] = "SELF"
        state["appointment_for"] = "SELF"
        state["appointment_subject"] = "SELF"
        state["patient_relationship"] = None
        state["dependent_patient_id"] = None
        state["dependent_name"] = None
        state["dependent_collected"] = False
        eff_pid = state.get("selected_patient_id") or state.get("patient_id") or state.get("primary_patient_id")
        if eff_pid:
            state["patient_id"] = eff_pid
            state.setdefault("entities", {})["patient_id"] = eff_pid
    else:
        if _b_for and _b_for != "SELF":
            state["booking_for"] = _b_for
        if _rel:
            state["patient_relationship"] = _rel

    # Registration Workflow Guard: Intercept user text input during patient registration
    reg_stage = state.get("registration_stage") or state.get("patient_identification_stage")
    is_reg_context = (state.get("active_workflow") == "REGISTRATION" or 
                      state.get("conversation_state") in ["REGISTER_NEW_PATIENT", "AWAITING_NAME", "AWAITING_DOB", "AWAITING_GENDER"] or 
                      reg_stage in ["AWAITING_NAME", "AWAITING_DOB", "AWAITING_GENDER", "REGISTRATION"])
    
    if is_reg_context and not state.get("patient_id") and state.get("patient_identification_stage") != "COMPLETED":
        # Sync registration_fields with top-level registration variables if present
        reg_fields = state.get("registration_fields") or {}
        if reg_fields.get("first_name") and not state.get("registration_name"):
            state["registration_name"] = f"{reg_fields['first_name']} {reg_fields.get('last_name') or ''}".strip()
        if reg_fields.get("date_of_birth") and not state.get("registration_dob"):
            state["registration_dob"] = reg_fields["date_of_birth"]
        if reg_fields.get("gender") and not state.get("registration_gender"):
            state["registration_gender"] = reg_fields["gender"]

        msg_lwr = message_text.lower().strip()
        cancel_words = ["cancel", "exit", "stop", "back", "main menu"]
        if any(w in msg_lwr for w in cancel_words) or btn_id == "btn_main_menu":
            state["active_workflow"] = None
            state["registration_stage"] = None
            state["patient_identification_stage"] = None
            state["conversation_state"] = "ACTIVE"
        else:
            # Check for comma-separated or multi-field responses (e.g. "Arokiya, 15/08/1990, Female")
            parts = [p.strip() for p in re.split(r"[,;]+", message_text) if p.strip()]
            
            if reg_stage in ["AWAITING_NAME", "REGISTER_NEW_PATIENT", "REGISTRATION"] or not state.get("registration_name"):
                if btn_id and btn_id.startswith("btn_g_"):
                    # User clicked gender button early
                    g_val = "Female" if "female" in btn_id else ("Male" if "male" in btn_id else "Other")
                    state["registration_gender"] = g_val
                else:
                    name_val = parts[0] if parts else message_text.strip()
                    if name_val and not name_val.startswith("btn_"):
                        state["registration_name"] = name_val
                    
                    if len(parts) > 1:
                        norm_d, _, _ = date_normalizer.parse_and_normalize_date(parts[1])
                        if norm_d:
                            state["registration_dob"] = norm_d
                    
                    if len(parts) > 2:
                        g_lower = parts[2].lower()
                        if "female" in g_lower:
                            state["registration_gender"] = "Female"
                        elif "male" in g_lower:
                            state["registration_gender"] = "Male"
                        elif "other" in g_lower:
                            state["registration_gender"] = "Other"

            elif reg_stage == "AWAITING_DOB" or (state.get("registration_name") and not state.get("registration_dob")):
                if btn_id and btn_id.startswith("btn_g_"):
                    g_val = "Female" if "female" in btn_id else ("Male" if "male" in btn_id else "Other")
                    state["registration_gender"] = g_val
                else:
                    norm_d, _, _ = date_normalizer.parse_and_normalize_date(message_text.strip())
                    state["registration_dob"] = norm_d or message_text.strip()
                    if len(parts) > 1:
                        g_lower = parts[1].lower()
                        if "female" in g_lower:
                            state["registration_gender"] = "Female"
                        elif "male" in g_lower:
                            state["registration_gender"] = "Male"
                        elif "other" in g_lower:
                            state["registration_gender"] = "Other"

            elif reg_stage == "AWAITING_GENDER" or (state.get("registration_name") and state.get("registration_dob") and not state.get("registration_gender")):
                g_lower = message_text.strip().lower()
                if "female" in g_lower or btn_id == "btn_g_female":
                    state["registration_gender"] = "Female"
                elif "male" in g_lower or btn_id == "btn_g_male":
                    state["registration_gender"] = "Male"
                else:
                    state["registration_gender"] = "Other"

            # Determine next prompt / completion
            if not state.get("registration_name"):
                state["registration_stage"] = "AWAITING_NAME"
                state["active_workflow"] = "REGISTRATION"
                state["conversation_state"] = "REGISTER_NEW_PATIENT"
                resp = "Welcome to Hospital. I'll help you get registered. May I have your full name?"
                buttons = []
            elif not state.get("registration_dob"):
                state["registration_stage"] = "AWAITING_DOB"
                state["active_workflow"] = "REGISTRATION"
                state["conversation_state"] = "REGISTER_NEW_PATIENT"
                resp = f"Thank you, *{state['registration_name']}*! Please provide your Date of Birth (e.g., 15/08/1990 or YYYY-MM-DD):"
                buttons = []
            elif not state.get("registration_gender"):
                state["registration_stage"] = "AWAITING_GENDER"
                state["active_workflow"] = "REGISTRATION"
                state["conversation_state"] = "REGISTER_NEW_PATIENT"
                resp = f"Got it! Please select your gender:"
                buttons = [
                    language_service.get_translated_button("btn_g_male", current_lang),
                    language_service.get_translated_button("btn_g_female", current_lang),
                    language_service.get_translated_button("btn_g_other", current_lang)
                ]
            else:
                # All required registration fields collected! Create Patient Record in PostgreSQL.
                reg_name = state.get("registration_name") or "Patient"
                name_parts = reg_name.split(maxsplit=1)
                first_name = name_parts[0]
                last_name = name_parts[1] if len(name_parts) > 1 else "."
                reg_dob = state.get("registration_dob") or "2000-01-01"
                reg_gender = state.get("registration_gender") or "Male"
                user_phone = state.get("whatsapp_number") or extract_whatsapp_number(conversation_code)
                can_user_phone = to_canonical_e164(user_phone) or user_phone

                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    # Check if patient already exists (exact same person: matching name, DOB, and phone)
                    # A phone match alone NEVER treats a new patient as an existing patient.
                    identical_pat = patient_service.find_identical_registered_patient(cur, first_name, last_name, reg_dob, can_user_phone)

                    if identical_pat:
                        new_pat_id = identical_pat[0]
                        next_code = identical_pat[1]
                        cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (new_pat_id, conversation_code))
                        if can_user_phone and can_user_phone not in ("919999999999", "+919999999999"):
                            cur.execute("UPDATE patients SET whatsapp_number = %s WHERE id = %s;", (can_user_phone, new_pat_id))
                        conn.commit()
                    else:
                        new_pat_id, next_code = patient_service.get_next_canonical_patient_id(cur)

                        cur.execute("""
                            INSERT INTO patients (
                                id, patient_code, first_name, last_name, date_of_birth, gender,
                                phone, whatsapp_number, preferred_language, registration_date, status,
                                created_at, updated_at
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, CURRENT_DATE, 'ACTIVE',
                                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                            ) RETURNING id, patient_code;
                        """, (new_pat_id, next_code, first_name, last_name, reg_dob, reg_gender, can_user_phone, can_user_phone, current_lang or "ENGLISH"))
                        res_row = cur.fetchone()
                        new_pat_id, next_code = res_row[0], res_row[1]
                        cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (new_pat_id, conversation_code))
                        conn.commit()

                        cache_service.invalidate_cache("pat_phone_")
                        norm_uph = normalize_phone(user_phone)
                        if norm_uph:
                            cache_service.invalidate_cache(f"pat_phone_{norm_uph}")
                finally:
                    cur.close()
                    conn.close()

                state["patient_id"] = new_pat_id
                state["selected_patient_id"] = new_pat_id
                state["entities"]["patient_id"] = new_pat_id
                state["registration_stage"] = "COMPLETED"
                state["patient_identification_stage"] = "COMPLETED"
                state["active_workflow"] = None
                state["conversation_state"] = "ACTIVE"

                buttons = [
                    language_service.get_translated_button("btn_book_appt", current_lang),
                    language_service.get_translated_button("btn_my_appts", current_lang),
                    language_service.get_translated_button("btn_my_profile", current_lang)
                ]
                resp = (
                    f"🎉 *Registration Successful!*\n\n"
                    f"Welcome to Hospital, *{reg_name}*.\n"
                    f"• *Patient ID:* `{next_code}`\n"
                    f"• *Phone:* {user_phone}\n\n"
                    f"How can I help you today?"
                )

            state["interactive_buttons"] = buttons
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "PATIENT_REGISTRATION", state)
            return {
                "response": resp,
                "intent": "PATIENT_REGISTRATION",
                "language": current_lang,
                "interactive_buttons": buttons
            }

    # Fix 6: Pending-stage guard for AWAITING_CANCEL_REASON
    if state.get("pending_stage") == "AWAITING_CANCEL_REASON":
        msg_lwr = message_text.lower().strip()
        cancel_words = ["cancel", "exit", "stop", "back", "never mind", "nevermind"]
        # Short acknowledgment words should NOT be treated as a cancellation reason
        ack_words = {"ok", "okay", "yes", "no", "sure", "fine", "alright", "yep", "nope", "yeah", "k", "👍", "👎"}
        is_ack_only = msg_lwr in ack_words or len(msg_lwr) < 4
        if not any(w in msg_lwr for w in cancel_words) and msg_lwr and not is_ack_only:
            # Capture the user's message as the cancellation reason
            state["entities"]["reason"] = message_text.strip()
            state["pending_stage"] = None
            state["previous_question"] = None

    # Fix 5: Pending-stage guard for AWAITING_BOOKING_ID
    if state.get("pending_stage") == "AWAITING_BOOKING_ID" or state.get("previous_question") == "AWAITING_BOOKING_ID":
        msg_lwr = message_text.lower().strip()
        cancel_words = ["cancel", "exit", "stop", "back", "never mind", "nevermind"]
        if not any(w in msg_lwr for w in cancel_words):
            m_id = re.search(r"\b(APT\d+|\d{4,8})\b", message_text, re.IGNORECASE)
            if m_id:
                state["entities"]["booking_id"] = m_id.group(1).upper()
                state["pending_stage"] = None
                state["previous_question"] = None
            else:
                resp_id = (
                    "That doesn't look like a valid Booking ID (e.g. APT10001).\n\n"
                    "Please provide a valid Booking ID, or reply 'cancel' to exit."
                )
                state["previous_question"] = "AWAITING_BOOKING_ID"
                state["pending_stage"] = "AWAITING_BOOKING_ID"
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp_id, current_lang, "APPOINTMENT_STATUS", state)
                return {
                    "response": resp_id,
                    "intent": "APPOINTMENT_STATUS",
                    "language": current_lang,
                    "interactive_buttons": []
                }

    # Fix 4: Dedicated Dependent/Guardian Booking Sub-Flow
    # IMPORTANT: Only use the current-message LLM/router result for b_for and rel_val.
    # Do NOT fall back to stale state["booking_for"] / state["appointment_for"] /
    # state["patient_relationship"] from previous dependent sessions, as they would
    # incorrectly trigger dependent flow for a fresh SELF booking (Bug 1 fix).
    _llm_b_for = llm_route.get("booking_for") or llm_route.get("appointment_for")
    _llm_rel = llm_route.get("relationship")
    b_for = _llm_b_for  # Only trust what THIS message's router returned
    rel_val = _llm_rel  # Only trust what THIS message's router returned

    dep_keywords = ["brother", "sister", "sibling", "son", "daughter", "child", "kid", "spouse", "wife", "husband", "father", "mother", "family", "relative"]
    has_dep_keyword = any(re.search(rf"\bfor my {kw}\b|\b{kw}\b", safe_msg.lower()) for kw in dep_keywords)
    is_booking_context = detected_intent in ["BOOK_APPOINTMENT", "DEPENDENT_BOOKING"] or llm_intent_name in ["BOOK_APPOINTMENT", "DEPENDENT_BOOKING"]
    is_dep_intent = (is_booking_context or state.get("pending_stage") in ["AWAITING_DEPENDENT_SELECTION", "REGISTERING_NEW_DEPENDENT"]) and (
        b_for in ["CHILD", "DEPENDENT", "FAMILY_MEMBER"] or
        llm_intent_name == "DEPENDENT_BOOKING" or
        has_dep_keyword or
        (rel_val and rel_val.upper() in ["SON", "DAUGHTER", "CHILD", "KID", "SPOUSE", "WIFE", "HUSBAND", "FATHER", "MOTHER", "BROTHER", "SISTER", "SIBLING", "FAMILY_MEMBER", "RELATIVE"])
    )

    # Track primary patient ID (account holder / contact)
    if state.get("patient_id") and not state.get("primary_patient_id"):
        state["primary_patient_id"] = state["patient_id"]
    primary_pat_id = state.get("primary_patient_id") or state.get("patient_id")
    sender_phone = state.get("whatsapp_number") or ""

    # Topic switching guard: if user switched topic to PATIENT_DETAILS, CANCEL, or RESCHEDULE, exit pending dependent stage
    if llm_intent_name in ["PATIENT_DETAILS", "CANCEL_APPOINTMENT", "RESCHEDULE_APPOINTMENT"]:
        state["pending_stage"] = None

    # 1. User responding to Case C clarification prompt
    elif state.get("pending_stage") == "AWAITING_DEPENDENT_SELECTION":
        rel_hint = rel_val or state.get("patient_relationship") or "child"
        res = patient_id_service.resolve_dependent_by_input(primary_pat_id, sender_phone, message_text, relationship_hint=rel_hint)
        if res.get("found") and not res.get("authorized"):
            resp_err = res.get("reason") or "I couldn't find that patient ID under your registered WhatsApp number. Please check the ID and try again."
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp_err, current_lang, "DEPENDENT_BOOKING", state)
            return {
                "response": resp_err,
                "intent": "BOOK_APPOINTMENT",
                "language": current_lang,
                "interactive_buttons": []
            }
        elif res.get("found") and res.get("authorized") and res.get("patient"):
            dep = res["patient"]
            state["dependent_patient_id"] = dep["id"]
            state["patient_id"] = dep["id"]
            state["dependent_name"] = dep["full_name"]
            state["dependent_dob"] = dep.get("date_of_birth")
            state["dependent_gender"] = dep.get("gender")
            state["entities"]["patient_id"] = dep["id"]
            state["entities"]["patient_name_override"] = dep["full_name"]
            state["dependent_collected"] = True
            state["pending_stage"] = None
            state["previous_question"] = None
        else:
            rel_word = (rel_hint or "child").lower()
            resp_clarify = (
                f"I couldn't find a registered {rel_word} matching '{message_text.strip()}'.\n\n"
                f"Please provide the *Patient ID* (e.g. P00125) or exact *Full Name* of your {rel_word}."
            )
            state["pending_stage"] = "AWAITING_DEPENDENT_SELECTION"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp_clarify, current_lang, "DEPENDENT_BOOKING", state)
            return {
                "response": resp_clarify,
                "intent": "BOOK_APPOINTMENT",
                "language": current_lang,
                "interactive_buttons": []
            }

    # 2. User registering details for Case A
    elif state.get("pending_stage") == "REGISTERING_NEW_DEPENDENT":
        msg_l = message_text.lower().strip()
        if msg_l == "btn_self" or "myself" in msg_l or "for me" in msg_l or b_for == "SELF":
            state["pending_stage"] = None
            state["dependent_collection_substage"] = None
            state["booking_for"] = "SELF"
            state["appointment_for"] = "SELF"
            if state.get("primary_patient_id"):
                state["patient_id"] = state["primary_patient_id"]
                state["entities"]["patient_id"] = state["primary_patient_id"]
            state.pop("dependent_patient_id", None)
            state.pop("dependent_name", None)
            state.pop("dependent_dob", None)
            state.pop("dependent_gender", None)
            state["entities"].pop("patient_name_override", None)
            state["entities"].pop("patient_dob", None)

        rel_hint = rel_val or state.get("patient_relationship") or state.get("entities", {}).get("relationship") or "family member"
        dep_name = state.get("dependent_name") or llm_route.get("patient_name")
        dep_dob_raw = state.get("dependent_dob") or llm_route.get("date_of_birth")
        dep_dob = None
        if dep_dob_raw:
            norm_d, _, _ = date_normalizer.parse_and_normalize_date(str(dep_dob_raw))
            if norm_d and date_normalizer.validate_dob(norm_d):
                dep_dob = norm_d
        dep_gender = state.get("dependent_gender") or llm_route.get("gender")

        raw_msg = message_text.strip()
        if not dep_name or not dep_dob or not dep_gender:
            parts = [p.strip() for p in re.split(r'[\n,]+', raw_msg) if p.strip()]
            if len(parts) >= 3:
                if not dep_name:
                    dep_name = parts[0]
                if not dep_dob:
                    norm_d, _, _ = date_normalizer.parse_and_normalize_date(parts[1])
                    if norm_d and date_normalizer.validate_dob(norm_d):
                        dep_dob = norm_d
                if not dep_gender:
                    m_l = parts[2].lower()
                    dep_gender = "Female" if "female" in m_l or "girl" in m_l else ("Male" if "male" in m_l or "boy" in m_l else "Other")

        sub_stage = state.get("dependent_collection_substage")
        if sub_stage == "NAME" and not dep_name:
            dep_name = raw_msg
            state["dependent_name"] = dep_name
        elif sub_stage == "DOB" and not dep_dob:
            is_v, norm_d, _ = date_normalizer.parse_and_normalize_date(raw_msg)
            if is_v and norm_d and date_normalizer.validate_dob(norm_d):
                dep_dob = norm_d
                state["dependent_dob"] = dep_dob
            else:
                dep_dob = None
        elif sub_stage == "GENDER" and not dep_gender:
            m_l = raw_msg.lower()
            dep_gender = "Female" if "female" in m_l or "girl" in m_l else ("Male" if "male" in m_l or "boy" in m_l else "Other")
            state["dependent_gender"] = dep_gender

        if not dep_name:
            state["dependent_collection_substage"] = "NAME"
            resp = f"Please provide your {rel_hint.lower()}'s *full name*."
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "DEPENDENT_BOOKING", state)
            return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": []}
        if not dep_dob:
            state["dependent_collection_substage"] = "DOB"
            resp = f"What is *{dep_name}*'s date of birth? (e.g. 12 May 2015)"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "DEPENDENT_BOOKING", state)
            return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": []}
        if not dep_gender:
            state["dependent_collection_substage"] = "GENDER"
            resp = f"What is *{dep_name}*'s gender? (Male / Female / Other)"
            state["interactive_buttons"] = [
                language_service.get_translated_button("btn_g_male", current_lang),
                language_service.get_translated_button("btn_g_female", current_lang),
                language_service.get_translated_button("btn_g_other", current_lang)
            ]
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", resp, current_lang, "DEPENDENT_BOOKING", state)
            return {"response": resp, "intent": "BOOK_APPOINTMENT", "language": current_lang, "interactive_buttons": state["interactive_buttons"]}

        dep_id = resolve_or_create_child_patient(
            parent_patient_id=primary_pat_id,
            child_name=dep_name,
            dob_str=dep_dob,
            gender=dep_gender,
            parent_phone=sender_phone,
            parent_whatsapp=sender_phone,
            relationship=rel_hint
        )

        state["dependent_patient_id"] = dep_id
        state["patient_id"] = dep_id
        state["dependent_name"] = dep_name
        state["dependent_dob"] = dep_dob
        state["dependent_gender"] = dep_gender
        state["entities"]["patient_id"] = dep_id
        state["entities"]["patient_name_override"] = dep_name
        state["entities"]["patient_dob"] = dep_dob
        state["entities"]["gender"] = dep_gender
        state["dependent_collected"] = True
        state["pending_stage"] = None
        state["dependent_collection_substage"] = None

        rel_label = rel_hint.lower()
        resp_done = (
            f"✅ *{dep_name}* has been registered successfully as your {rel_label}.\n\n"
            f"What health problem, symptom, or cause would {dep_name} like to consult the doctor for?"
        )
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", resp_done, current_lang, "BOOK_APPOINTMENT", state)
        return {
            "response": resp_done,
            "intent": "BOOK_APPOINTMENT",
            "language": current_lang,
            "interactive_buttons": []
        }

    if is_dep_intent and not state.get("dependent_collected"):
        state["patient_relationship"] = rel_val
        if not state.get("appointment_for") or state.get("appointment_for") == "SELF":
            state["appointment_for"] = b_for if b_for in ["CHILD", "FAMILY_MEMBER"] else ("CHILD" if rel_val.upper() in ["SON", "DAUGHTER", "CHILD", "KID"] else "FAMILY_MEMBER")

        # 3. Initial Dependent Resolution (Cases A, B, C)
        if not state.get("dependent_collected"):
            # Check if name or patient ID was explicitly specified in this initial message
            input_name = llm_route.get("patient_name")
            if input_name or re.search(r"\b(P\d{3,6}|PAT\d{4,6})\b", message_text, re.IGNORECASE):
                target_str = input_name or message_text
                res = patient_id_service.resolve_dependent_by_input(primary_pat_id, sender_phone, target_str, relationship_hint=rel_val)
                if res.get("found") and res.get("authorized") and res.get("patient"):
                    dep = res["patient"]
                    state["dependent_patient_id"] = dep["id"]
                    state["patient_id"] = dep["id"]
                    state["dependent_name"] = dep["full_name"]
                    state["entities"]["patient_id"] = dep["id"]
                    state["entities"]["patient_name_override"] = dep["full_name"]
                    state["dependent_collected"] = True

            if not state.get("dependent_collected"):
                matching_deps = patient_id_service.get_matching_dependents(primary_pat_id, sender_phone, relationship=rel_val)

                # CASE A: 0 MATCHING DEPENDENTS
                if len(matching_deps) == 0:
                    extracted_name = llm_route.get("patient_name")
                    extracted_dob_raw = llm_route.get("date_of_birth")
                    extracted_dob = None
                    if extracted_dob_raw:
                        is_v, norm_d, _ = date_normalizer.parse_and_normalize_date(str(extracted_dob_raw))
                        if is_v and norm_d and date_normalizer.validate_dob(norm_d):
                            extracted_dob = norm_d
                    extracted_gender = llm_route.get("gender")

                    if extracted_name and extracted_dob and extracted_gender:
                        dep_id = resolve_or_create_child_patient(
                            parent_patient_id=primary_pat_id,
                            child_name=extracted_name,
                            dob_str=extracted_dob,
                            gender=extracted_gender,
                            parent_phone=sender_phone,
                            parent_whatsapp=sender_phone,
                            relationship=rel_val
                        )
                        state["dependent_patient_id"] = dep_id
                        state["patient_id"] = dep_id
                        state["dependent_name"] = extracted_name
                        state["dependent_dob"] = extracted_dob
                        state["dependent_gender"] = extracted_gender
                        state["entities"]["patient_id"] = dep_id
                        state["entities"]["patient_name_override"] = extracted_name
                        state["dependent_collected"] = True
                    else:
                        rel_word = rel_val.lower()
                        resp_case_a = (
                            f"I can help you book an appointment for your {rel_word}. "
                            f"I don't have your {rel_word}'s patient details registered yet.\n\n"
                            f"Please provide:\n"
                            f"• Full name\n"
                            f"• Date of birth\n"
                            f"• Gender\n\n"
                            f"Once the details are registered, I can continue with the appointment booking."
                        )
                        state["pending_stage"] = "REGISTERING_NEW_DEPENDENT"
                        if extracted_name: state["dependent_name"] = extracted_name
                        if extracted_dob: state["dependent_dob"] = extracted_dob
                        if extracted_gender: state["dependent_gender"] = extracted_gender

                        state_manager.save_conversation_state(conversation_code, state)
                        log_message_to_db(conversation_code, "AI_AGENT", resp_case_a, current_lang, "DEPENDENT_BOOKING", state)
                        return {
                            "response": resp_case_a,
                            "intent": "BOOK_APPOINTMENT",
                            "language": current_lang,
                            "interactive_buttons": []
                        }

                # CASE B: EXACTLY 1 MATCHING DEPENDENT
                elif len(matching_deps) == 1:
                    dep = matching_deps[0]
                    state["dependent_patient_id"] = dep["id"]
                    state["patient_id"] = dep["id"]
                    state["dependent_name"] = dep["full_name"]
                    state["dependent_dob"] = dep.get("date_of_birth")
                    state["dependent_gender"] = dep.get("gender")
                    state["entities"]["patient_id"] = dep["id"]
                    state["entities"]["patient_name_override"] = dep["full_name"]
                    state["dependent_collected"] = True
                    print(f"[DEPENDENT_RESOLVE] Case B: Auto-resolved single matching dependent {dep['full_name']} ({dep.get('patient_code')})")

                # CASE C: 2 OR MORE MATCHING DEPENDENTS
                else:
                    rel_up = rel_val.upper()
                    if rel_up in ("SON", "BOY"):
                        prompt_msg = (
                            "I found more than one son registered under your WhatsApp number.\n\n"
                            "Please tell me which patient you mean by:\n"
                            "• Patient ID, or\n"
                            "• Full name.\n\n"
                            "For example: P00125 or Ravi Kumar."
                        )
                    elif rel_up in ("DAUGHTER", "GIRL"):
                        prompt_msg = (
                            "I found more than one daughter registered under your WhatsApp number.\n\n"
                            "Please tell me which patient you mean by:\n"
                            "• Patient ID, or\n"
                            "• Full name."
                        )
                    else:
                        prompt_msg = (
                            "I have more than one child registered under your WhatsApp number. "
                            "Which child would you like help with?\n\n"
                            "Please provide the child's name or Patient ID."
                        )
                    state["pending_stage"] = "AWAITING_DEPENDENT_SELECTION"
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", prompt_msg, current_lang, "DEPENDENT_BOOKING", state)
                    return {
                        "response": prompt_msg,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": [
                            {"id": f"btn_dep_{d['id']}", "title": (d.get("full_name") or "Patient")[:20]}
                            for d in matching_deps[:3]
                        ]
                    }

    # ── Handle DOB ambiguity early: ask for clarification before proceeding ──
    if llm_route.get("dob_is_ambiguous") and llm_route.get("date_of_birth"):
        dob_raw = llm_route["date_of_birth"]
        clarify_dob = (
            f"I noticed you provided a date of birth as *{dob_raw}*. "
            f"This could be interpreted as either DD/MM/YYYY or MM/DD/YYYY.\n\n"
            f"Could you please confirm your date of birth in this format: *DD Month YYYY* "
            f"(e.g. *08 September 2004*)?"
        )
        state["previous_question"] = "dob_clarification"
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", clarify_dob, current_lang, "REGISTER_PATIENT", state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": "REGISTER_PATIENT",
            "response": clarify_dob,
            "missing_information": ["date_of_birth"],
            "tool_called": None
        }

    # ── Handle LLM-flagged clarification ─────────────────────────────────────
    if llm_route.get("needs_clarification") and llm_route.get("clarification_question"):
        clarify_msg = llm_route["clarification_question"]
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", clarify_msg, current_lang, "UNKNOWN", state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": "UNKNOWN",
            "response": clarify_msg,
            "missing_information": llm_route.get("missing_fields", []),
            "tool_called": None
        }

    # ── Confidence gate: below threshold → clarification menu ────────────────
    llm_confidence = llm_route.get("confidence", 1.0)
    if llm_confidence < 0.5 and llm_intent_name not in ("GREETING", "EMERGENCY", "APPOINTMENT_CONFIRMATION"):
        print(f"[INTENT_ROUTE] Low confidence {llm_confidence:.2f} for intent '{llm_intent_name}' — presenting clarification menu")
        clarify_low_conf = (
            "I wasn't quite sure what you need. Here's what I can help with — please tap one:"
        )
        state["interactive_buttons"] = language_service.get_main_menu_buttons(current_lang)
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", clarify_low_conf, current_lang, "UNKNOWN", state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": "UNKNOWN",
            "response": clarify_low_conf,
            "missing_information": [],
            "tool_called": None,
            "interactive_buttons": state["interactive_buttons"],
        }

    # ── Grounding validation — gate all LLM output before touching state ─────
    is_change_doc_req = any(kw in (message_text or "").lower() for kw in ["change doctor", "choose another doctor", "different doctor", "select another doctor", "another doctor", "different dr", "change dr"])
    pending_stage = state.get("booking_stage") or ""
    grounding_result = grounding_validator.validate_extraction(
        user_message=message_text,
        conversation_state=state,
        extracted_fields=llm_route,
        pending_stage=pending_stage,
    )
    cleaned_fields = grounding_result["cleaned"]
    rejected = grounding_result["rejected_fields"]
    if rejected:
        print(f"[GROUNDING] Rejected {len(rejected)} field(s): {rejected}")
    for log_entry in grounding_result["grounding_log"]:
        pass  # Already printed inside grounding_validator

    # ── Check for new symptom / department to clear stale doctor & date ───────
    has_new_symptom_or_dept = bool(cleaned_fields.get("medical_reason") or cleaned_fields.get("department") or cleaned_fields.get("symptoms"))
    if has_new_symptom_or_dept:
        new_dept = cleaned_fields.get("department")
        curr_dept = state.get("department_name") or state.get("selected_department_name")
        dept_changed = bool(new_dept and curr_dept and new_dept.lower() != curr_dept.lower())

        if dept_changed:
            print(f"[DEPT_CHANGE] Department changed from {curr_dept} to {new_dept}. Clearing stale doctor, date, time, slot.")
            state["selected_department_name"] = new_dept
            state["department_name"] = new_dept
            state["selected_doctor_id"] = None
            state["selected_doctor_name"] = None
            state["doctor_name"] = None
            state["selected_slot_id"] = None
            if isinstance(state.get("entities"), dict):
                state["entities"]["doctor_id"] = None
                state["entities"]["appointment_date"] = None
                state["entities"]["appointment_time"] = None
                state["entities"]["selected_slot_id"] = None

        target_dept = cleaned_fields.get("department") or state.get("department_name")
        curr_doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
        if curr_doc_id and target_dept:
            doc_info = resolve_doctor_details(int(curr_doc_id))
            if doc_info and doc_info.get("department") and doc_info["department"].lower() != target_dept.lower():
                print(f"[DOCTOR_REVALIDATION] Clearing stale doctor {doc_info['name']} ({doc_info['department']}) for new department {target_dept}")
                state["selected_doctor_id"] = None
                state["selected_doctor_name"] = None
                state["doctor_name"] = None
                state["selected_slot_id"] = None
                if isinstance(state.get("entities"), dict):
                    state["entities"]["doctor_id"] = None

        is_in_active_booking_flow = (
            state.get("conversation_state") in ["TIME_SELECTION", "CONFIRMATION_PENDING", "PREVIEW", "PAYMENT_METHOD_REQUIRED", "MOCK_PAYMENT_PROMPT", "AWAITING_PAYMENT"] or \
            state.get("booking_stage") in ["AWAITING_TIME", "CONFIRMATION_PENDING", "PAYMENT_PENDING"] or \
            state.get("confirmation_pending") is True
        )
        if not cleaned_fields.get("appointment_date") and not is_change_doc_req and not dept_changed:
            if isinstance(state.get("entities"), dict) and not is_in_active_booking_flow:
                state["entities"]["appointment_date"] = None
                state["entities"]["appointment_time"] = None
                state["selected_slot_id"] = None
            elif is_in_active_booking_flow:
                print(f"[DATE_GUARD] Preserving appointment_date={state['entities'].get('appointment_date')} during active booking stage ({state.get('conversation_state')})")

    # ── Merge validated fields into state via conversation_stages ────────────
    previous_intent_for_merge = state.get("intent", "GREETING")
    conversation_stages.merge_state(
        state=state,
        validated_fields=cleaned_fields,
        intent=detected_intent,
        previous_intent=previous_intent_for_merge,
    )

    # ── Restore / Sync Selected Doctor State if active and NOT explicit change doctor ──
    if is_change_doc_req:
        state["selected_doctor_id"] = None
        state["selected_doctor_name"] = None
        if "doctor_id" in state.get("entities", {}):
            state["entities"]["doctor_id"] = None
    elif state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id"):
        curr_doc_id = state.get("selected_doctor_id") or state.get("entities", {}).get("doctor_id")
        if curr_doc_id and state.get("department_name"):
            doc_info = resolve_doctor_details(int(curr_doc_id))
            if doc_info and doc_info.get("department") and doc_info["department"].lower() != state["department_name"].lower():
                print(f"[DOCTOR_REVALIDATION] Clearing stale doctor {doc_info['name']} ({doc_info['department']}) inconsistent with {state['department_name']}")
                state["selected_doctor_id"] = None
                state["selected_doctor_name"] = None
                state["doctor_name"] = None
                if "doctor_id" in state.get("entities", {}):
                    state["entities"]["doctor_id"] = None
            else:
                restore_selected_doctor_state(state)
        else:
            restore_selected_doctor_state(state)

    # ── Apply period-to-time mapping for appointment_time ────────────────────
    PERIOD_TO_TIME = {
        "MORNING":   "09:00",
        "AFTERNOON": "14:00",
        "EVENING":   "18:00",
        "NIGHT":     "20:00",
    }
    raw_time = state["entities"].get("appointment_time")
    if raw_time and str(raw_time).upper() in PERIOD_TO_TIME:
        state["entities"]["appointment_time"] = PERIOD_TO_TIME[str(raw_time).upper()]

    # ── Doctor lookup (if LLM extracted doctor_name that passed grounding) ────
    llm_doc_name = cleaned_fields.get("doctor_name")
    if llm_doc_name and not state.get("confirmation_pending"):
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            clean_q = f"%{llm_doc_name.replace('Dr.', '').replace('Dr', '').strip()}%"
            cur.execute("SELECT id, department_id, display_name FROM doctors WHERE display_name ILIKE %s AND status = 'ACTIVE' LIMIT 1;", (clean_q,))
            d_row = cur.fetchone()
            if d_row:
                state["entities"]["doctor_id"] = d_row[0]
                state["entities"]["department_id"] = d_row[1]
                state["doctor_name"] = d_row[2]
                print(f"[DOCTOR_SELECTION] Doctor explicitly requested by patient: {d_row[2]} (ID: {d_row[0]})")
        finally:
            cur.close()
            conn.close()

    # ── Appointment date validation (past-date guard) ─────────────────────────
    llm_date = state["entities"].get("appointment_date") or llm_route.get("appointment_date")
    if llm_date and not state.get("confirmation_pending"):
        is_valid_d, date_err = response_validator.validate_appointment_date(llm_date)
        if not is_valid_d:
            state["entities"]["appointment_date"] = None
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", date_err, current_lang, detected_intent, state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": detected_intent,
                "response": date_err,
                "missing_information": ["appointment_date"],
                "tool_called": None,
                "interactive_buttons": []
            }

    # ── Department: resolve department_id from DB & sync department_name ─────
    if state["entities"].get("department_id"):
        try:
            _conn = db_config.get_db_connection()
            _cur = _conn.cursor()
            try:
                _cur.execute(
                    "SELECT department_name FROM departments WHERE id = %s AND status = 'ACTIVE';",
                    (state["entities"]["department_id"],)
                )
                _row = _cur.fetchone()
                if _row and _row[0]:
                    state["department_name"] = _row[0]
            finally:
                _cur.close()
                _conn.close()
        except Exception as _e:
            print(f"[AGENT] Dept name sync lookup error: {_e}")
    else:
        llm_dept = state.get("department_name")
        if llm_dept:
            try:
                _conn = db_config.get_db_connection()
                _cur = _conn.cursor()
                try:
                    _cur.execute(
                        "SELECT id, department_name FROM departments WHERE LOWER(department_name) = LOWER(%s) AND status = 'ACTIVE';",
                        (llm_dept,)
                    )
                    _row = _cur.fetchone()
                    if _row:
                        state["entities"]["department_id"] = _row[0]
                        state["department_name"] = _row[1]
                finally:
                    _cur.close()
                    _conn.close()
            except Exception as _e:
                print(f"[AGENT] Dept ID lookup error: {_e}")

    # ── Contextual Confirmation Handling (YES/NO) from prior_question ────────
    if (is_affirmative or is_negative) and state.get("previous_question") and not state.get("confirmation_pending") and state["intent"] not in ["REGISTER_PATIENT", "IDENTIFY_PATIENT"]:
        prev_q = state["previous_question"]
        if is_affirmative:
            if prev_q == "would_you_like_to_check_available_doctors":
                detected_intent = "BOOK_APPOINTMENT"
                state["intent"] = "BOOK_APPOINTMENT"
                state["previous_question"] = None
            elif prev_q == "would_you_like_to_book_this_appointment":
                detected_intent = "BOOK_APPOINTMENT"
                state["intent"] = "BOOK_APPOINTMENT"
                state["previous_question"] = None
            elif prev_q == "would_you_like_to_cancel_this_appointment":
                detected_intent = "CANCEL_APPOINTMENT"
                state["intent"] = "CANCEL_APPOINTMENT"
                state["previous_question"] = None
            elif prev_q == "would_you_like_to_reschedule_it":
                detected_intent = "RESCHEDULE_APPOINTMENT"
                state["intent"] = "RESCHEDULE_APPOINTMENT"
                state["previous_question"] = None
            elif prev_q == "would_you_like_to_check_tomorrow_slots":
                try:
                    import pytz
                    ist = pytz.timezone('Asia/Kolkata')
                except ImportError:
                    from zoneinfo import ZoneInfo
                    ist = ZoneInfo('Asia/Kolkata')
                tomorrow_date = (datetime.datetime.now(ist) + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
                state["entities"]["appointment_date"] = tomorrow_date
                state["entities"]["appointment_time"] = None
                detected_intent = "BOOK_APPOINTMENT"
                state["intent"] = "BOOK_APPOINTMENT"
                state["previous_question"] = None
        elif is_negative:
            detected_intent = "GREETING"
            state["intent"] = "GREETING"
            state["previous_question"] = None
            state["entities"] = {
                "patient_id":      state.get("patient_id"),
                "doctor_id":       None,
                "department_id":   None,
                "appointment_date": None,
                "appointment_time": None,
                "booking_id":      None,
                "reason":          None,
                "symptoms":        []
            }

    # ── Apply intent transition logic ─────────────────────────────────────────
    if detected_intent != "UNKNOWN" and detected_intent != state.get("intent", "GREETING"):
        previous_intent = state.get("intent", "GREETING")
        state["intent"] = detected_intent

        # conversation_stages.merge_state already applies clear rules;
        # keep the existing clear_pairs as a belt-and-suspenders backstop
        clear_pairs = [
            ("BOOK_APPOINTMENT",      "CANCEL_APPOINTMENT"),
            ("BOOK_APPOINTMENT",      "RESCHEDULE_APPOINTMENT"),
            ("CANCEL_APPOINTMENT",    "BOOK_APPOINTMENT"),
            ("CANCEL_APPOINTMENT",    "RESCHEDULE_APPOINTMENT"),
            ("CANCEL_APPOINTMENT",    "DOCTOR_AVAILABILITY"),
            ("RESCHEDULE_APPOINTMENT", "BOOK_APPOINTMENT"),
            ("RESCHEDULE_APPOINTMENT", "CANCEL_APPOINTMENT"),
            ("RESCHEDULE_APPOINTMENT", "DOCTOR_AVAILABILITY"),
            ("REGISTER_PATIENT",      "BOOK_APPOINTMENT"),
            ("IDENTIFY_PATIENT",      "BOOK_APPOINTMENT"),
            ("GREETING",              "BOOK_APPOINTMENT"),   # clears stale cancel reason when starting fresh booking
            ("GREETING",              "DOCTOR_AVAILABILITY"),
        ]
        if (previous_intent, detected_intent) in clear_pairs:
            state["entities"] = {
                "patient_id":      state.get("patient_id"),
                "doctor_id":       None,
                "department_id":   None,
                "appointment_date": None,
                "appointment_time": None,
                "booking_id":      None,
                "reason":          None,
                "symptoms":        []
            }
            state["previous_question"] = None

        # Special case: BOOK_APPOINTMENT → DOCTOR_AVAILABILITY
        # Preserve doctor_id and department_id for context (pronoun resolution, schedule lookup)
        # but clear stale date/time so we don't repeat a failed slot lookup
        elif previous_intent == "BOOK_APPOINTMENT" and detected_intent == "DOCTOR_AVAILABILITY":
            state["entities"]["appointment_date"] = None
            state["entities"]["appointment_time"] = None
            state["entities"]["booking_id"] = None
            state["entities"]["reason"] = None
            state["confirmation_pending"] = False
            state["booking_stage"] = None
            state["conversation_state"] = None
            state["previous_question"] = None

    # ── Supplemental entity extraction (rule-based, non-LLM fields only) ─────
    # The rule-based extractor handles booking_id, patient_code, doctor button-taps.
    # It does NOT override LLM+grounded fields.
    extracted = entity_extractor.extract_entities(message_text)
    if extracted.get("patient_id"):
        # The extractor finds any patient by typed ID; keep it only if it is the sender's own.
        own = find_senders_patient(conversation_code, message_text)
        extracted["patient_id"] = own[0] if own else None

    new_doc_id  = extracted.get("doctor_id")
    new_dept_id = extracted.get("department_id")
    curr_doc_id  = state["entities"].get("doctor_id")
    curr_dept_id = state["entities"].get("department_id")

    if not state.get("confirmation_pending") and not state.get("change_pending"):
        if (new_doc_id and new_doc_id != curr_doc_id) or (new_dept_id and new_dept_id != curr_dept_id and not new_doc_id):
            state["entities"]["appointment_date"] = None
            state["entities"]["appointment_time"] = None
            state["previous_question"] = None

    # Only merge rule-based fields that the LLM didn't provide (avoid overwrite)
    for k, v in extracted.items():
        if v is not None and not state["entities"].get(k):
            state["entities"][k] = v

    # Associate patient_id dynamically
    if state["entities"].get("patient_id"):
        state["patient_id"] = state["entities"]["patient_id"]

    # Explicit doctor query guard: if a doctor is matched in the message, retain doctor_id and route to DOCTOR_AVAILABILITY
    if (extracted.get("doctor_id") or cleaned_fields.get("doctor_name")) and state["intent"] in ["GREETING", "UNKNOWN", "DOCTOR_AVAILABILITY"]:
        if previous_intent_for_merge != "REGISTER_PATIENT" and not state.get("registration_fields"):
            state["intent"] = "DOCTOR_AVAILABILITY"
            if extracted.get("doctor_id"):
                state["entities"]["doctor_id"] = extracted["doctor_id"]

    # 5. Core Intent Workflows
    intent = state["intent"]
    response_text = ""
    tool_called = None
    missing_info = []

    # Check multi-patient selection gate before executing patient-specific workflows
    patient_specific_intents = [
        "BOOK_APPOINTMENT", "PATIENT_PROFILE", "PATIENT_DETAILS", "PATIENT_ID",
        "MY_APPOINTMENTS", "APPOINTMENT_STATUS", "CANCEL_APPOINTMENT", "CANCEL",
        "RESCHEDULE_APPOINTMENT", "RESCHEDULE", "PATIENT_REPORTS", "PATIENT_DOCUMENTS",
        "BILLING_AND_PAYMENTS", "BILLING", "PAYMENT", "PRE_ADMISSION",
        "PROFILE_UPDATE", "PATIENT_DETAILS_UPDATE", "CHANGE_PROFILE"
    ]
    is_show_all = any(phrase in message_text.lower() for phrase in ["all profile", "all profiles", "registered in this number", "registered with this number"])

    if (intent in patient_specific_intents or is_show_all) and (not state.get("selected_patient_id") or is_show_all):
        w_num = conversation_code.replace("WA_", "").split("_")[0]
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
            r = cur.fetchone()
            if r and r[0]:
                w_num = r[0]
        finally:
            cur.close()
            conn.close()

        all_pats = patient_id_service.get_all_patients_by_phone(w_num)
        if len(all_pats) > 1:
            custom_p = "You have multiple patient profiles registered with this WhatsApp number. Please select the profile you would like to access." if is_show_all else None
            return prompt_patient_selection(conversation_code, state, current_lang, action_intent=intent, custom_prompt=custom_p)

    if state.get("reg_confirmation_pending") and any(w in message_text.lower() for w in ["confirm", "btn_confirm_reg", "edit", "btn_edit_reg", "change"]):
        state["intent"] = "REGISTER_PATIENT"
        intent = "REGISTER_PATIENT"
    elif state.get("confirmation_pending") and any(w in message_text.lower() for w in ["yes", "yeah", "yep", "sure", "confirm", "btn_confirm_appt", "change", "btn_change_appt", "cancel", "btn_cancel_appt"]):
        state["intent"] = "BOOK_APPOINTMENT"
        intent = "BOOK_APPOINTMENT"

    if intent == "GREETING":
        msg_l_btn = message_text.lower().strip()
        if any(w in msg_l_btn for w in ["book appointment", "btn_book_appt"]):
            state["intent"] = "BOOK_APPOINTMENT"
            intent = "BOOK_APPOINTMENT"
        elif any(w in msg_l_btn for w in ["doctor availability", "btn_doctor_avail"]):
            state["intent"] = "DOCTOR_AVAILABILITY"
            intent = "DOCTOR_AVAILABILITY"
        elif any(w in msg_l_btn for w in ["hospital information", "btn_hosp_info"]):
            state["intent"] = "HOSPITAL_INFORMATION"
            intent = "HOSPITAL_INFORMATION"

    if intent == "GREETING":
        state["interactive_buttons"] = []
        state["booking_stage"] = None
        state["previous_question"] = None
        state["confirmation_pending"] = False
        state["change_pending"] = False
        state["change_pending_field"] = None

        msg_l = message_text.lower().strip().rstrip("!.,")
        is_ack = state.get("is_acknowledgement") or msg_l in {"ok", "okay", "thanks", "thank you", "thanks!", "great", "fine", "alright", "k", "sure", "noted"}

        if is_ack:
            state["is_acknowledgement"] = False
            response_text = "You're welcome! 😊 How can I help you today?"
            state["interactive_buttons"] = language_service.get_main_menu_buttons(current_lang)
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
            return {
                "response": response_text,
                "intent": "GREETING",
                "language": current_lang,
                "interactive_buttons": state["interactive_buttons"]
            }

        # Validate WhatsApp phone number against patients database
        w_num = extract_whatsapp_number(conversation_code, state)
        id_res = patient_id_service.identify_patient_by_phone(w_num)

        existing_patient = None
        if id_res.get("found"):
            if id_res.get("patient"):
                existing_patient = id_res["patient"]
            elif id_res.get("patients"):
                sel_id = state.get("patient_id") or state.get("selected_patient_id")
                if sel_id:
                    existing_patient = next((p for p in id_res["patients"] if p.get("id") == sel_id), None)
                if not existing_patient:
                    existing_patient = id_res["patients"][0]
            if existing_patient and not selected_guardian_child(conversation_code, state, id_res.get("patients")):
                state["patient_id"] = existing_patient["id"]
                state["entities"]["patient_id"] = existing_patient["id"]
        elif state.get("patient_id"):
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT id, first_name, last_name FROM patients WHERE id = %s AND status = 'ACTIVE';", (state["patient_id"],))
                r = cur.fetchone()
                if r:
                    existing_patient = {"id": r[0], "first_name": r[1], "last_name": r[2] or ""}
            finally:
                cur.close()
                conn.close()

        msg_l_check = (message_text or "").lower().strip()
        specific_body_part_or_dept = any(b in msg_l_check for b in [
            "chest", "heart", "knee", "joint", "back", "bone", "skin", "hair", "ear", "throat",
            "nose", "eye", "stomach", "fever", "cough", "cold", "acne", "rash", "pregnant", "pregnancy"
        ])
        is_ambig_symptom = (
            msg_l_check in ["i have pain", "pain", "my pain", "i don't feel well", "not feeling well", "don't feel well", "unwell", "ill", "having pain", "feel sick"] or
            (any(phrase in msg_l_check for phrase in ["i have pain", "don't feel well", "not feeling well", "feel unwell"]) and not specific_body_part_or_dept)
        )
        if is_ambig_symptom:
            if "pain" in msg_l_check:
                response_text = "Could you tell me where you are experiencing the pain, such as chest, stomach, back, knee, or somewhere else?"
            else:
                response_text = "Could you please describe what symptom or health issue you are experiencing (e.g., fever, cold, skin rash, joint pain)?"
            state["conversation_state"] = "BOOKING_REASON_REQUIRED"
            state["previous_question"] = "ask_booking_symptom"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
            return {
                "response": response_text,
                "intent": "BOOK_APPOINTMENT",
                "language": current_lang,
                "interactive_buttons": []
            }

        if existing_patient:
            p_name = format_patient_full_name(existing_patient.get("first_name"), existing_patient.get("last_name"), existing_patient.get("full_name"))
            if current_lang == "TAMIL":
                response_text = f"வணக்கம் {p_name}! 👋\n\nஇன்று உங்களுக்கு நான் எவ்வாறு உதவ வேண்டும்?"
            elif current_lang == "HINDI":
                response_text = f"नमस्ते {p_name}! 👋\n\nआज मैं आपकी क्या मदद कर सकता हूँ?"
            elif current_lang == "TELUGU":
                response_text = f"నమస్తే {p_name}! 👋\n\nఈ రోజు మీకు ఎలా సహాయపడాలి?"
            elif current_lang == "MALAYALAM":
                response_text = f"നമസ്കാരം {p_name}! 👋\n\nഇന്ന് ഞാൻ എങ്ങനെ സഹായിക്കണം?"
            elif current_lang == "KANNADA":
                response_text = f"ನಮಸ್ಕಾರ {p_name}! 👋\n\nಇಂದು ನಾನು ಹೇಗೆ ಸಹಾಯ ಮಾಡಲಿ?"
            elif current_lang == "URDU":
                response_text = f"خوش آمدید {p_name}! 👋\n\nآج میں آپ کی کیا مدد کر سکتا ہوں؟"
            else:
                response_text = f"Welcome back, {p_name}! 👋\n\nHow can I help you today?"
            state["interactive_buttons"] = language_service.get_main_menu_buttons(current_lang)
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": "GREETING",
                "response": response_text,
                "missing_information": [],
                "tool_called": None,
                "interactive_buttons": state["interactive_buttons"],
                "has_welcome_image": True,
                "welcome_image": "/welcome_banner.jpg"
            }
        else:
            # Phone number is NEW (unregistered in DB) — Prompt for patient registration first
            state["intent"] = "REGISTER_PATIENT"
            state["patient_type"] = "FIRST_TIME"
            if not isinstance(state.get("registration_fields"), dict):
                state["registration_fields"] = {}
            state["booking_stage"] = conversation_stages.Stage.REGISTERING_NAME.value
            response_text = (
                "Welcome to Hospital! 😊\n\n"
                "I couldn't find a registered patient profile associated with this phone number.\n\n"
                "To get started, let's create your patient profile step by step.\n\n"
                "What is your *full name*?"
            )
            state["interactive_buttons"] = []
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, "REGISTER_PATIENT", state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": "REGISTER_PATIENT",
                "response": response_text,
                "missing_information": [],
                "tool_called": None,
                "interactive_buttons": []
            }



    elif intent == "IDENTIFY_PATIENT":
        state["interactive_buttons"] = []
        resolved_patient = find_senders_patient(conversation_code, message_text)

        if resolved_patient:
            pat_id, first_name, last_name = resolved_patient
            full_name = f"{first_name} {last_name or ''}".strip()
            state["patient_id"] = pat_id
            state["entities"]["patient_id"] = pat_id
            state["intent"] = "GREETING"
            state["previous_question"] = None
            
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (pat_id, conversation_code))
                conn.commit()
            except Exception:
                conn.rollback()
            finally:
                cur.close()
                conn.close()
            
            response_text = f"Welcome back, {full_name}! 👋\n\nHow can I help you today?"
            state["interactive_buttons"] = language_service.get_main_menu_buttons(current_lang)
        else:
            response_text = "I couldn't find a patient profile associated with this WhatsApp number.\n\nWould you like to register as a new patient?"
            state["interactive_buttons"] = [
                {"id": "btn_first_time", "title": "Register"}
            ]

    elif intent == "REGISTER_PATIENT":
        state["interactive_buttons"] = []
        msg_raw = message_text.strip()
        reg_fields = state.get("registration_fields") or {
            "first_name": None, "last_name": None, "date_of_birth": None, "gender": None, "phone": None, "reason_for_visit": None
        }

        # 0. Check if user typed an edit/change request or tapped Edit button during registration
        is_edit_request = (state.get("patient_identification_stage") == "REGISTRATION") and (
            any(re.search(rf"\b{w}\b", msg_raw.lower()) for w in ["edit", "modify", "reset", "start over", "btn_edit_reg"]) or
            (msg_raw.lower() in ["no", "n"] and state.get("reg_confirmation_pending"))
        )
        if is_edit_request:
            state["reg_confirmation_pending"] = False
            state["registration_fields"] = { "first_name": None, "last_name": None, "date_of_birth": None, "gender": None, "phone": None, "reason_for_visit": None }
            response_text = "Please send your updated registration details in one message:\n\nFull Name, Date of Birth, Gender, Phone Number, Reason for Visit"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": intent,
                "response": response_text,
                "missing_information": [],
                "tool_called": None,
                "interactive_buttons": []
            }

        # Check confirmation tap or response (Yes/Confirm)
        if state.get("reg_confirmation_pending"):
            if any(w in msg_raw.lower() for w in ["confirm", "yes", "btn_confirm_reg", "correct", "ok"]):
                state["reg_confirmation_pending"] = False
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    whatsapp_val = extract_whatsapp_number(conversation_code, state)
                    phone_val = reg_fields.get("phone") or whatsapp_val
                    can_phone = to_canonical_e164(phone_val) or phone_val
                    can_wa = to_canonical_e164(whatsapp_val) or whatsapp_val
                    fn_val = reg_fields.get("first_name") or "Patient"
                    ln_val = reg_fields.get("last_name") or "."
                    dob_val = reg_fields.get("date_of_birth") or "2000-01-01"

                    # Check if patient already exists (exact same person: matching name, DOB, and phone)
                    # A phone match alone NEVER treats a new patient as an existing patient.
                    identical_pat = patient_service.find_identical_registered_patient(cur, fn_val, ln_val, dob_val, can_phone)
                    if identical_pat and not sender_owns_patient(cur, conversation_code, identical_pat[0]):
                        identical_pat = None  # someone else's record: register separately, never link to it

                    if identical_pat:
                        new_pat_id = identical_pat[0]
                        next_code = identical_pat[1]
                        cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (new_pat_id, conversation_code))
                        if can_wa and can_wa not in ("919999999999", "+919999999999"):
                            cur.execute("UPDATE patients SET whatsapp_number = %s WHERE id = %s;", (can_wa, new_pat_id))
                        conn.commit()
                    else:
                        new_pat_id, next_code = patient_service.get_next_canonical_patient_id(cur)

                        cur.execute("""
                            INSERT INTO patients (
                                id, patient_code, first_name, last_name, date_of_birth, gender,
                                phone, whatsapp_number, preferred_language, registration_date, status,
                                created_at, updated_at
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, CURRENT_DATE, 'ACTIVE',
                                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                            ) RETURNING id, patient_code;
                        """, (
                            new_pat_id,
                            next_code,
                            fn_val,
                            ln_val,
                            dob_val,
                            reg_fields.get("gender") or "Male",
                            can_phone,
                            can_wa or can_phone,
                            current_lang or "ENGLISH"
                        ))
                        res_row = cur.fetchone()
                        new_pat_id, next_code = res_row[0], res_row[1]
                        cur.execute("UPDATE conversations SET patient_id = %s WHERE conversation_code = %s;", (new_pat_id, conversation_code))
                        conn.commit()

                        cache_service.invalidate_cache("pat_phone_")
                        norm_pval = normalize_phone(phone_val)
                        if norm_pval:
                            cache_service.invalidate_cache(f"pat_phone_{norm_pval}")

                    state["patient_id"] = new_pat_id
                    state["entities"]["patient_id"] = new_pat_id
                    state["intent"] = "GREETING"
                    state["registration_fields"] = { "first_name": None, "last_name": None, "date_of_birth": None, "gender": None, "phone": None, "reason_for_visit": None }

                    log_agent_action(conversation_code, "PATIENT_REGISTERED", {"patient_id": new_pat_id, "patient_code": next_code})
                    full_name = format_patient_full_name(reg_fields.get("first_name"), reg_fields.get("last_name"))
                    response_text = f"Thank you, {full_name}. Your registration with Hospital is complete. Patient ID: {next_code}\n\nHow can I help you today?"
                    state["interactive_buttons"] = language_service.get_main_menu_buttons(current_lang)
                except Exception as e:
                    conn.rollback()
                    response_text = f"Registration failed: {str(e)}"
                finally:
                    cur.close()
                    conn.close()

                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                return {
                    "success": True,
                    "conversation_id": conversation_code,
                    "language": current_lang,
                    "intent": intent,
                    "response": response_text,
                    "missing_information": [],
                    "tool_called": "register_patient",
                    "interactive_buttons": state.get("interactive_buttons", [])
                }

        # Extract structured info via LLM and fallback rule parser
        llm_info = llm_service.extract_structured_info(message_text, state, current_lang)
        if llm_info.get("gender"):
            reg_fields["gender"] = llm_info["gender"]
        if llm_info.get("phone"):
            reg_fields["phone"] = to_canonical_e164(llm_info["phone"]) or llm_info["phone"]
        if llm_info.get("reason"):
            _llm_reason_val = llm_info["reason"]
            # Bug 2 fix: only accept llm reason if it contains a real medical keyword
            # (prevents patient name or DOB from being inferred as the visit reason)
            _med_kw_check = [
                "fever", "cough", "cold", "pain", "ache", "loss", "rash", "itch",
                "vomit", "nausea", "breath", "chest", "head", "consult", "checkup",
                "check-up", "fatigue", "weak", "diarrhea", "bleed", "swelling",
                "throat", "ear", "back", "knee", "joint", "migraine", "seizure",
            ]
            if any(kw in _llm_reason_val.lower() for kw in _med_kw_check):
                reg_fields["reason_for_visit"] = _llm_reason_val

        parts = [p.strip() for p in re.split(r"[,;\n]+", msg_raw) if p.strip()]

        # 1. Flexible Full Name Extraction (preserves existing valid name, validates new name)
        existing_fn = reg_fields.get("first_name")
        p_name_is = re.search(r"^(?:my\s+name\s+is|i\s+am|iam|name[:\s]+)\s+([a-zA-Z\s\.]+)", msg_raw, re.IGNORECASE)
        p_is_name = re.search(r"^([a-zA-Z\s\.]+)\s+(?:is\s+my\s+(?:full\s+)?name)\b", msg_raw, re.IGNORECASE)

        if p_name_is and entity_extractor.is_valid_person_name(p_name_is.group(1).strip()):
            raw_n = p_name_is.group(1).strip()
            n_parts = raw_n.split(None, 1)
            reg_fields["first_name"] = n_parts[0].capitalize()
            reg_fields["last_name"] = n_parts[1].capitalize() if len(n_parts) > 1 else None
        elif p_is_name and entity_extractor.is_valid_person_name(p_is_name.group(1).strip()):
            raw_n = p_is_name.group(1).strip()
            n_parts = raw_n.split(None, 1)
            reg_fields["first_name"] = n_parts[0].capitalize()
            reg_fields["last_name"] = n_parts[1].capitalize() if len(n_parts) > 1 else None
        elif not existing_fn or not entity_extractor.is_valid_person_name(existing_fn):
            extracted_fn = llm_info.get("first_name")
            if extracted_fn and entity_extractor.is_valid_person_name(extracted_fn):
                reg_fields["first_name"] = extracted_fn
                reg_fields["last_name"] = llm_info.get("last_name") or reg_fields.get("last_name")
            elif len(parts) >= 1:
                first_part = parts[0]
                if entity_extractor.is_valid_person_name(first_part):
                    n_parts = first_part.split(None, 1)
                    reg_fields["first_name"] = n_parts[0].capitalize()
                    reg_fields["last_name"] = n_parts[1].capitalize() if len(n_parts) > 1 else None

        # 2. Phone Extraction & Sender Number Fallback
        if not reg_fields.get("phone"):
            raw_sender_wa = extract_whatsapp_number(conversation_code, state)
            match_phone = re.search(r"(\+?\d{10,15})", msg_raw)
            if state.get("registration_edit_field") == "phone" and match_phone:
                reg_fields["phone"] = to_canonical_e164(match_phone.group(1)) or match_phone.group(1)
            elif raw_sender_wa:
                reg_fields["phone"] = to_canonical_e164(raw_sender_wa) or raw_sender_wa
            elif match_phone:
                reg_fields["phone"] = to_canonical_e164(match_phone.group(1)) or match_phone.group(1)

        # 3. Gender matching
        if re.search(r"\b(male|man)\b", msg_raw.lower()):
            reg_fields["gender"] = "Male"
        elif re.search(r"\b(female|woman)\b", msg_raw.lower()):
            reg_fields["gender"] = "Female"

        # 4. DOB parsing & validation
        is_command_msg = any(kw in msg_raw.lower() for kw in ["first-time", "first time", "visitor", "register", "hi", "hello", "existing"])
        dob_candidate = llm_info.get("date_of_birth")
        if not dob_candidate and not is_command_msg:
            for part in parts:
                if any(c.isdigit() for c in part) and not part.isdigit() and len(part) >= 6:
                    dob_candidate = part
                    break
        if dob_candidate:
            is_valid_dob, norm_dob, dob_err = date_normalizer.validate_dob(dob_candidate)
            if is_valid_dob and norm_dob:
                reg_fields["date_of_birth"] = norm_dob

        # 5. Reason for visit matching
        # IMPORTANT: Exclude first_name, last_name, AND the full combined name from
        # reason candidates so the patient's name never leaks into reason_for_visit (Bug 2 fix).
        if not reg_fields.get("reason_for_visit"):
            _fn_low = (reg_fields.get("first_name") or "").lower().strip()
            _ln_low = (reg_fields.get("last_name") or "").lower().strip(". ")
            _full_low = f"{_fn_low} {_ln_low}".strip()
            _name_variants = {v for v in [_fn_low, _ln_low, _full_low] if v}
            reason_candidates = [
                p for p in parts
                if not any(c.isdigit() for c in p)
                and p.lower() not in ["male", "female", "other"]
                and p.lower() not in _name_variants
            ]
            # Only treat a part as a reason if it looks like a symptom/medical reason
            # (i.e., has more than one word OR contains a known medical keyword).
            # Single-word non-medical parts during registration are likely just stray name parts.
            _medical_kw = [
                "fever", "cough", "cold", "pain", "ache", "loss", "rash", "itch",
                "vomit", "nausea", "breath", "chest", "head", "consult", "checkup",
                "check-up", "fatigue", "weak", "diarrhea", "bleed", "swelling"
            ]
            valid_reasons = [
                p for p in reason_candidates
                if len(p.split()) > 1 or any(kw in p.lower() for kw in _medical_kw)
            ]
            if valid_reasons:
                reg_fields["reason_for_visit"] = valid_reasons[-1].capitalize()
            # If no valid reason found, leave it None (do not default to "General Consultation"
            # here — we only set a default at DB-insert time if still missing).

        fn = reg_fields.get("first_name")
        ln = reg_fields.get("last_name") or ""
        dob = reg_fields.get("date_of_birth")
        gen = reg_fields.get("gender")
        ph = reg_fields.get("phone")

        if fn and dob and gen and ph:
            state["registration_fields"] = reg_fields
            state["reg_confirmation_pending"] = True

            try:
                dob_obj = datetime.datetime.strptime(dob, "%Y-%m-%d").date()
                formatted_dob = dob_obj.strftime("%d-%b-%Y")
            except Exception:
                formatted_dob = dob

            full_n = f"{fn} {ln}".strip()
            # Build confirmation message. Only show Reason line if an explicit
            # medical reason was provided (Bug 2 fix: never show patient name as reason).
            _reason_display = reg_fields.get("reason_for_visit")
            reason_line = f"📝 Reason: {_reason_display}\n" if _reason_display else ""
            response_text = (
                f"Thank you! 😊\n\n"
                f"I understood your details as:\n\n"
                f"👤 Name: {full_n}\n"
                f"🎂 Date of Birth: {formatted_dob}\n"
                f"👨 Gender: {gen}\n"
                f"📱 Phone: {ph}\n"
                f"{reason_line}\n"
                f"Please confirm your details."
            )
            state["interactive_buttons"] = [
                {"id": "btn_confirm_reg", "title": "Confirm"},
                {"id": "btn_edit_reg", "title": "Edit"}
            ]
        else:
            state["registration_fields"] = reg_fields
            known_list = []
            if fn: known_list.append(f"👤 Name: {fn} {ln}".strip())
            if dob: known_list.append(f"🎂 DOB: {dob}")
            if gen: known_list.append(f"👨 Gender: {gen}")
            if ph: known_list.append(f"📱 Phone: {ph}")

            known_text = "\n".join(known_list) if known_list else ""

            missing_req = []
            if not fn: missing_req.append("Full Name")
            if not dob: missing_req.append("Date of Birth (e.g., 08/09/2004)")
            if not gen: missing_req.append("Gender (Male / Female)")
            if not ph: missing_req.append("Phone Number")

            if known_text:
                detail_heading = "detail" if len(missing_req) == 1 else "details"
                together_suffix = "\n\nYou can send them together (e.g., 08/09/2004, Male)." if len(missing_req) > 1 else "."
                greeting_name = f", *{fn}*" if fn else ""
                response_text = (
                    f"Got it{greeting_name}! 👍\n\n"
                    f"{known_text}\n\n"
                    f"Please provide the remaining {detail_heading}:\n• " + "\n• ".join(missing_req) + together_suffix
                )

            else:
                response_text = (
                    f"Welcome! 😊\n\n"
                    f"To create your patient profile, please send the following details in one message:\n\n"
                    f"• " + "\n• ".join(missing_req) + "\n\n"
                    f"Example:\n"
                    f"Arokiya Gilbrit, 08/09/2004, Male, fever and cough"
                )
            state["interactive_buttons"] = []

        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": intent,
            "response": response_text,
            "missing_information": [],
            "tool_called": None,
            "interactive_buttons": state.get("interactive_buttons", [])
        }

    elif intent in ["EMERGENCY", "EMERGENCY_GUIDANCE"]:
        log_agent_action(conversation_code, "EMERGENCY_DETECTED", {"trigger_message": message_text})
        response_text = (
            "🚨 *HOSPITAL EMERGENCY*\n\n"
            "Hospital provides 24/7 Emergency & Trauma Care.\n\n"
            "📞 *Emergency Helpline:* 044 6666 9999\n"
            "🏥 *Hospital:* Hospital\n"
            "📍 *Address:* #46D, Jawaharlal Nehru Road, 200 Feet Ring Road, Chennai – 600 099\n"
            "☎️ *General Enquiries:* 044 6666 9910\n\n"
            "🚑 Ambulance services are available 24/7.\n\n"
            "*Note:* If this is a life-threatening emergency (such as severe chest pain, extreme shortness of breath, heavy bleeding, stroke, or loss of consciousness), seek immediate emergency medical care and call 044 6666 9999 or 112/108 right away. Do not wait for an appointment for an emergency."
        )
        state["interactive_buttons"] = [
            {"id": "btn_hosp_info", "title": "Hospital Information"},
            {"id": "btn_book_appt", "title": "Book Appointment"}
        ]
        
    elif intent == "FEEDBACK":
        # Typed or spoken feedback requests enter the same AG-05 workflow as the Feedback button.
        return handle_feedback_workflow(conversation_code, state, message_text, current_lang, btn_id, metadata=metadata)

    elif intent == "HUMAN_ESCALATION":
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("UPDATE conversations SET conversation_status = 'ESCALATED' WHERE conversation_code = %s RETURNING id, patient_id;", (conversation_code,))
            row = cur.fetchone()
            if row:
                conv_db_id, pat_db_id = row
                cur.execute("SELECT id FROM escalations WHERE conversation_id = %s AND status = 'OPEN';", (conv_db_id,))
                if not cur.fetchone():
                    cur.execute("""
                        INSERT INTO escalations (conversation_id, patient_id, escalation_reason, patient_question)
                        VALUES (%s, %s, 'Patient requested human staff escalation.', %s);
                    """, (conv_db_id, pat_db_id, message_text))
            conn.commit()
            log_agent_action(conversation_code, "HUMAN_ESCALATION", {"reason": message_text})
        except Exception as e:
            conn.rollback()
            print("Failed to record escalation in database:", e)
        finally:
            cur.close()
            conn.close()

        contact_card = language_service.get_talk_to_staff_contact_response(current_lang)
        response_text = contact_card + "\n\nStatus: 🟡 OPEN\nA hospital staff member will review your request."
        state["interactive_buttons"] = []

    elif intent == "SYMPTOM_GUIDANCE":
        # Use the canonical map_symptom_to_department_name for consistent routing
        resolved_dept = entity_extractor.map_symptom_to_department_name(message_text)

        conn = db_config.get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT id FROM departments WHERE department_name ILIKE %s AND status = 'ACTIVE';", (resolved_dept,))
        row = cur.fetchone()
        dept_id = row[0] if row else None
        cur.close()
        conn.close()

        response_text = language_service.translate_response("SYMPTOM_GUIDANCE", current_lang, dept=resolved_dept)
        state["previous_question"] = "would_you_like_to_check_available_doctors"

        if dept_id:
            state["entities"]["department_id"] = dept_id
        med_reason = llm_route.get("medical_reason") or state.get("appointment_reason") or (extracted.get("symptoms")[0] if extracted.get("symptoms") else None)
        if med_reason:
            state["entities"]["reason"] = med_reason
            state["appointment_reason"] = med_reason
        elif state["entities"].get("reason") is None and not any(w in message_text.lower() for w in ["dr.", "dr ", "pediatrics", "cardiology", "dermatology", "general medicine", "orthopedics"]):
            short_reason = reason_for_visit.clean_reason_for_visit(message_text)
            if short_reason:
                state["entities"]["reason"] = short_reason
                state["appointment_reason"] = short_reason


    elif intent == "DOCTOR_AVAILABILITY":
        state["interactive_buttons"] = []
        msg_lower = (message_text or "").lower()
        is_change_doc_req = any(kw in msg_lower for kw in ["change doctor", "another doctor", "different doctor", "switch doctor", "show another doctor"])

        # Resolve new department if extracted in current turn
        extracted_dept_id = llm_route.get("department_id")
        extracted_dept_name = llm_route.get("department") or extracted.get("department") or entity_extractor.map_symptom_to_department_name(message_text)
        if extracted_dept_id or extracted_dept_name:
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                row = None
                if extracted_dept_id:
                    cur.execute("SELECT id, department_name FROM departments WHERE id = %s AND UPPER(status) = 'ACTIVE';", (extracted_dept_id,))
                    row = cur.fetchone()
                if not row and extracted_dept_name:
                    cur.execute("SELECT id, department_name FROM departments WHERE LOWER(department_name) = LOWER(%s) AND UPPER(status) = 'ACTIVE';", (extracted_dept_name,))
                    row = cur.fetchone()
                if row:
                    state["entities"]["department_id"] = row[0]
                    state["department_name"] = row[1]
                    state["selected_department_name"] = row[1]
                    state["selected_department_id"] = row[0]
            finally:
                cur.close()
                conn.close()

        if is_change_doc_req:
            state["selected_doctor_id"] = None
            state["selected_doctor_name"] = None
            state["entities"]["doctor_id"] = None
            sel_doc_id = None
        else:
            sel_doc_id = extracted.get("doctor_id") or state.get("selected_doctor_id") or state["entities"].get("doctor_id")
            if sel_doc_id:
                sync_selected_doctor_state(state, sel_doc_id)
        
        # Clear stale/historical date (e.g. birth dates) from appointment_date
        appt_date = state["entities"].get("appointment_date")
        if appt_date:
            try:
                today_yr = llm_intent_router._get_ist_now().year
                p_yr = int(appt_date.split("-")[0])
                if p_yr < today_yr:
                    state["entities"]["appointment_date"] = None
            except Exception:
                pass

        dept_id = state["entities"].get("department_id")
        doc_id = state["entities"].get("doctor_id")
        appt_date = state["entities"].get("appointment_date")

        # If doctor_id is present:
        #   - No date supplied → show the doctor's weekly working schedule (explicit availability request)
        #   - Date supplied    → show available slots for that specific date
        if doc_id:
            sync_selected_doctor_state(state, doc_id)
            doc_info = resolve_doctor_details(doc_id)
            dept_id = doc_info["department_id"]
            state["entities"]["department_id"] = dept_id

            if not appt_date:
                # User asked "show doctor availability" / "when is he available?" without a date.
                # Show the doctor's configured weekly schedule from doctor_schedules table.
                response_text = format_doctor_working_schedule_response(doc_id)
                state["previous_question"] = "avail_ask_date"
                state["intent"] = "DOCTOR_AVAILABILITY"
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, "DOCTOR_AVAILABILITY", state)
                return validate_and_enforce_selected_doctor(conversation_code, state, {
                    "response": response_text,
                    "intent": "DOCTOR_AVAILABILITY",
                    "language": current_lang,
                    "interactive_buttons": []
                })

            res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
            slots_list = res_slots.get("slots", []) if res_slots.get("success") else []

            # Try to extract a time from the message — if valid, go straight to confirmation
            time_in_msg = entity_extractor.parse_natural_time(message_text.lower())
            if time_in_msg and time_in_msg in slots_list:
                # Time is valid and available — store it and show confirmation prompt
                state["entities"]["appointment_time"] = time_in_msg
                state["intent"] = "BOOK_APPOINTMENT"
                state["confirmation_pending"] = True
                pat_id = state.get("dependent_patient_id") or state.get("patient_id")
                pat_name = state["entities"].get("patient_name_override") or state.get("dependent_name")
                db_dob = None
                db_gender = None
                db_pat_code = state.get("dependent_patient_code") or state.get("patient_code")
                if pat_id:
                    _conn = db_config.get_db_connection()
                    _cur = _conn.cursor()
                    try:
                        _cur.execute("SELECT first_name, last_name, date_of_birth, gender, patient_code FROM patients WHERE id = %s;", (pat_id,))
                        p_row = _cur.fetchone()
                        if p_row:
                            if not pat_name:
                                pat_name = f"{p_row[0]} {p_row[1] or ''}".strip()
                            db_dob = p_row[2]
                            db_gender = p_row[3]
                            if len(p_row) > 4 and p_row[4]:
                                db_pat_code = p_row[4]
                    finally:
                        _cur.close()
                        _conn.close()
                pat_code_val = db_pat_code or state.get("patient_code") or ""
                pat_code_line = f"Patient ID: {pat_code_val}\n" if pat_code_val else ""
                reason = state["entities"].get("reason") or "General Consultation"
                pat_dob_raw = state["entities"].get("patient_dob") or state.get("dependent_dob") or db_dob
                pat_dob_val = format_safe_dob(pat_dob_raw)
                pat_gender_raw = state["entities"].get("gender") or state.get("dependent_gender") or db_gender
                pat_gender_val = format_safe_gender(pat_gender_raw)

                rel_val_card = state.get("patient_relationship") or state.get("entities", {}).get("relationship")
                rel_line = f"Relationship: {str(rel_val_card).capitalize()}\n" if (rel_val_card and state.get("appointment_for") != "SELF") else ""

                card_details = {
                    "patient_name": pat_name or "Patient",
                    "patient_code": pat_code_val,
                    "dob": pat_dob_val,
                    "gender": pat_gender_val,
                    "reason": reason,
                    "department": doc_info["department"],
                    "doctor": doc_info["name"],
                    "date": appt_date,
                    "time": format_time_12h(time_in_msg)
                }
                response_text = language_service.format_appointment_confirmation_card(card_details, current_lang)
                state["interactive_buttons"] = [
                    language_service.get_translated_button("btn_confirm_appt", current_lang),
                    language_service.get_translated_button("btn_change_appt", current_lang),
                    language_service.get_translated_button("btn_cancel_appt", current_lang)
                ]
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, "BOOK_APPOINTMENT", state)
                return validate_and_enforce_selected_doctor(conversation_code, state, {
                    "response": response_text,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": state["interactive_buttons"]
                })
            else:
                # Show doctor profile + available slots
                details_parts = [
                    f"👨‍⚕️ *{doc_info['name']}*",
                    f"🏥 *Department*: {doc_info['department']}"
                ]
                if doc_info.get("qualification"):
                    details_parts.append(f"🎓 *Qualification*: {doc_info['qualification']}")
                if doc_info.get("experience_years"):
                    details_parts.append(f"💼 *Experience*: {doc_info['experience_years']} years")
                if doc_info.get("consultation_fee"):
                    fee_val = doc_info['consultation_fee']
                    details_parts.append(f"💵 *Consultation Fee*: ₹{fee_val:.0f}" if fee_val.is_integer() else f"💵 *Consultation Fee*: ₹{fee_val:.2f}")

                details_header = "\n".join(details_parts)

                if slots_list:
                    res_p = build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, slots_list, details_header, current_lang, intent)
                    if time_in_msg:
                        res_p["response"] = f"*{doc_info['name']}* is not available at *{format_time_12h(time_in_msg)}* on *{appt_date}*.\n\n" + res_p["response"]
                    return validate_and_enforce_selected_doctor(conversation_code, state, res_p)
                else:
                    res_p = build_verified_date_selection_response(conversation_code, state, doc_id, doc_info, failed_date=appt_date, current_lang=current_lang, intent=intent)
                    return validate_and_enforce_selected_doctor(conversation_code, state, res_p)

        # Step 1: No department/doctor known yet — ask about symptom or department
        elif not dept_id and not doc_id:
            state["previous_question"] = "avail_ask_dept_or_symptom"
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT department_name FROM departments WHERE status='ACTIVE' AND department_name NOT LIKE 'DummyDept%%' ORDER BY id;")
                dept_names = [r[0] for r in cur.fetchall()]
            finally:
                cur.close()
                conn.close()
            dept_list = "  ·  ".join(dept_names)
            response_text = (
                "Sure! To find the right doctor, please tell me:\n\n"
                "*Which department* are you looking for, or *what symptoms/condition* do you have?\n\n"
                f"🏥 Departments: {dept_list}"
            )
            missing_info.append("department_or_symptom")
            state["missing_information"] = missing_info
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": intent,
                "response": response_text,
                "missing_information": missing_info,
                "tool_called": tool_called,
                "interactive_buttons": state.get("interactive_buttons", [])
            }

        # Step 2: Department known, but no date yet — ask for the date
        elif not appt_date:
            dept_label = ""
            if dept_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("SELECT department_name FROM departments WHERE id = %s AND status = 'ACTIVE';", (dept_id,))
                    row = cur.fetchone()
                    dept_label = f" ({row[0]})"
                finally:
                    cur.close()
                    conn.close()

            state["previous_question"] = "avail_ask_date"
            response_text = (
                f"Got it{dept_label}! 📅 Which date would you like to check availability for?\n\n"
                "You can say *today*, *tomorrow*, a *weekday* (e.g. Monday), or a specific date (e.g. 05 Sep)."
            )
            missing_info.append("appointment_date")
            state["missing_information"] = missing_info
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": intent,
                "response": response_text,
                "missing_information": missing_info,
                "tool_called": tool_called,
                "interactive_buttons": state.get("interactive_buttons", [])
            }

        # Step 3: Both department and date known — show available slots per doctor
        else:
            tool_called = "get_doctor_availability"
            response_text = format_doctor_availability_response(dept_id, appt_date, conversation_code)
            state["previous_question"] = None
            state["missing_information"] = missing_info
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": intent,
                "response": response_text,
                "missing_information": missing_info,
                "tool_called": tool_called,
                "interactive_buttons": state.get("interactive_buttons", [])
            }

    elif intent in ["SWITCH_PATIENT", "CHANGE_PATIENT", "SWITCH_PROFILE"]:
        return handle_switch_patient_flow(conversation_code, state, current_lang)

    elif intent in ["PATIENT_DETAILS", "PATIENT_PROFILE", "MY_PROFILE", "PATIENT_ID"]:
        # Reset stale appointment state when entering PATIENT_DETAILS
        state["entities"]["doctor_id"] = None
        state["entities"]["department_id"] = None
        state["entities"]["appointment_date"] = None
        state["entities"]["appointment_time"] = None
        state["entities"]["reason"] = None
        state["confirmation_pending"] = False
        state["previous_question"] = None

        # Get the actual WhatsApp number from conversation
        w_num = conversation_code.replace("WA_", "").split("_")[0]
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
            r = cur.fetchone()
            if r and r[0]:
                w_num = r[0]
        finally:
            cur.close()
            conn.close()

        # Primary parent patient
        id_res = patient_id_service.identify_patient_by_phone(w_num)
        p_dict = id_res.get("patient") or (id_res.get("patients")[0] if id_res.get("patients") else None)
        parent_id = p_dict.get("id") if p_dict else state.get("primary_patient_id") or state.get("patient_id")

        rel_val = llm_route.get("relationship") or state.get("patient_relationship") or ""
        msg_lwr = message_text.lower()
        is_dep_query = (
            llm_route.get("query_for_dependent") or
            extracted.get("query_for_dependent") or
            any(w in msg_lwr for w in ["son", "daughter", "child", "kid", "wife", "husband", "mother", "father", "dependent"])
        )

        # Check if user is responding to a profile dependent clarification prompt or providing Patient ID
        if state.get("pending_stage") == "AWAITING_PROFILE_DEPENDENT_CLARIFICATION" or re.search(r"\b(P\d{3,6}|PAT\d{4,6})\b", message_text, re.IGNORECASE):
            res = patient_id_service.resolve_dependent_by_input(parent_id, w_num, message_text, relationship_hint=rel_val)
            if res.get("found") and not res.get("authorized"):
                resp_err = res.get("reason") or "I couldn't find that patient ID under your registered WhatsApp number. Please check the ID and try again."
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp_err, current_lang, intent, state)
                return {"success": True, "conversation_id": conversation_code, "language": current_lang, "intent": intent, "response": resp_err, "missing_information": [], "tool_called": None}
            elif res.get("found") and res.get("authorized") and res.get("patient"):
                dep = res["patient"]
                dep_name = dep.get("full_name") or f"{dep.get('first_name', '')} {dep.get('last_name', '')}".strip()
                dep_code = dep.get("patient_code") or f"P{dep.get('id')}"
                dep_dob = dep.get("date_of_birth") or "Not recorded"
                dep_gender = dep.get("gender") or "Not recorded"
                state["pending_stage"] = None
                resp_dep = (
                    f"Your dependent's registered details are:\n\n"
                    f"📋 *Registered Patient Details*\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"👤 *Name:* {dep_name}\n"
                    f"🆔 *Patient ID:* `{dep_code}`\n"
                    f"📅 *Date of Birth:* {dep_dob}\n"
                    f"🚻 *Gender:* {dep_gender}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"How else can I assist you today?"
                )
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", resp_dep, current_lang, intent, state)
                return {"success": True, "conversation_id": conversation_code, "language": current_lang, "intent": intent, "response": resp_dep, "missing_information": [], "tool_called": "get_dependent_details"}

        # Dependent Profile Details Query
        if is_dep_query and parent_id:
            matching_deps = patient_id_service.get_matching_dependents(parent_id, w_num, relationship=rel_val)
            rel_word = (rel_val or "child").lower()

            if len(matching_deps) == 0:
                response_text = (
                    f"I couldn't find any registered {rel_word} linked to your account.\n\n"
                    f"If you'd like to book an appointment for a family member, I can register them during the booking process."
                )
            elif len(matching_deps) == 1:
                # Directly show details for that single matching dependent
                dep = matching_deps[0]
                dep_name = dep.get("full_name") or f"{dep.get('first_name', '')} {dep.get('last_name', '')}".strip()
                dep_code = dep.get("patient_code") or f"P{dep.get('id')}"
                dep_dob = dep.get("date_of_birth") or "Not recorded"
                dep_gender = dep.get("gender") or "Not recorded"
                response_text = (
                    f"Your {rel_word}'s registered details are:\n\n"
                    f"📋 *Registered Patient Details*\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"👤 *Name:* {dep_name}\n"
                    f"🆔 *Patient ID:* `{dep_code}`\n"
                    f"📅 *Date of Birth:* {dep_dob}\n"
                    f"🚻 *Gender:* {dep_gender}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"How else can I assist you today?"
                )
            else:
                # 2 or more matching dependents
                extracted_hint = llm_route.get("dependent_name_hint") or llm_route.get("patient_name")
                if extracted_hint:
                    res = patient_id_service.resolve_dependent_by_input(parent_id, w_num, extracted_hint, relationship_hint=rel_val)
                    if res.get("found") and res.get("authorized") and res.get("patient"):
                        dep = res["patient"]
                        dep_name = dep.get("full_name") or f"{dep.get('first_name', '')} {dep.get('last_name', '')}".strip()
                        dep_code = dep.get("patient_code") or f"P{dep.get('id')}"
                        dep_dob = dep.get("date_of_birth") or "Not recorded"
                        dep_gender = dep.get("gender") or "Not recorded"
                        response_text = (
                            f"Your {rel_word}'s registered details are:\n\n"
                            f"📋 *Registered Patient Details*\n"
                            f"━━━━━━━━━━━━━━━━━━━━━━\n"
                            f"👤 *Name:* {dep_name}\n"
                            f"🆔 *Patient ID:* `{dep_code}`\n"
                            f"📅 *Date of Birth:* {dep_dob}\n"
                            f"🚻 *Gender:* {dep_gender}\n"
                            f"━━━━━━━━━━━━━━━━━━━━━━\n"
                            f"How else can I assist you today?"
                        )
                        state_manager.save_conversation_state(conversation_code, state)
                        log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                        return {"success": True, "conversation_id": conversation_code, "language": current_lang, "intent": intent, "response": response_text, "missing_information": [], "tool_called": "get_dependent_details"}

                rel_up = rel_val.upper()
                if rel_up in ("SON", "BOY"):
                    response_text = (
                        "I have more than one son registered under your WhatsApp number.\n\n"
                        "Please provide the Patient ID or name of the son whose details you want to see."
                    )
                elif rel_up in ("DAUGHTER", "GIRL"):
                    response_text = (
                        "I have more than one daughter registered under your WhatsApp number.\n\n"
                        "Please provide the Patient ID or name of the daughter whose details you want to see."
                    )
                else:
                    response_text = (
                        "I have more than one child registered under your WhatsApp number. "
                        "Please provide the child's name or Patient ID."
                    )
                state["pending_stage"] = "AWAITING_PROFILE_DEPENDENT_CLARIFICATION"

            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
            return {
                "success": True,
                "conversation_id": conversation_code,
                "language": current_lang,
                "intent": intent,
                "response": response_text,
                "missing_information": [],
                "tool_called": "get_dependent_details"
            }

        # Self profile details
        else:
            return build_patient_profile_response(conversation_code, state, current_lang)


    elif intent == "CLARIFICATION_REQUIRED":
        response_text = (
            "I'm happy to help! Could you please clarify what you would like to do?\n\n"
            "1. 📅 *Book an appointment*\n"
            "2. 👨‍⚕️ *Check doctor availability*\n"
            "3. 👤 *View registered patient profile*\n"
            "4. 🔄 *Reschedule or cancel an appointment*\n"
            "5. 🏥 *Get hospital information*"
        )
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": intent,
            "response": response_text,
            "missing_information": [],
            "tool_called": "ask_clarification",
            "interactive_buttons": [
                {"id": "btn_book_appt", "title": "Book Appointment"},
                {"id": "btn_doc_avail", "title": "Doctor Availability"},
                {"id": "btn_view_profile", "title": "My Profile"}
            ]
        }

    elif intent == "PATIENT_ID":
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        p_code = None
        p_name = None
        try:
            phone_digits = "".join(c for c in str(conversation_code) if c.isdigit())
            if len(phone_digits) >= 10:
                short_phone = phone_digits[-10:]
                cur.execute(
                    "SELECT patient_code, first_name, last_name FROM patients WHERE (phone LIKE %s OR whatsapp_number LIKE %s) AND status = 'ACTIVE' ORDER BY id ASC LIMIT 1;",
                    (f"%{short_phone}%", f"%{short_phone}%")
                )
                row = cur.fetchone()
                if row:
                    p_code = row[0]
                    p_name = f"{row[1]} {row[2] or ''}".strip()
        finally:
            cur.close()
            conn.close()

        if p_code:
            response_text = (
                f"🏥 *Hospital Patient Desk*\n\n"
                f"Your Patient ID is: *{p_code}* ({p_name}).\n\n"
                f"How can I help you today?"
            )
        else:
            response_text = (
                "I couldn't find a registered patient profile associated with your phone number.\n\n"
                "Would you like to register as a new patient?"
            )
        state_manager.save_conversation_state(conversation_code, state)
        log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
        return {
            "success": True,
            "conversation_id": conversation_code,
            "language": current_lang,
            "intent": intent,
            "response": response_text,
            "missing_information": [],
            "tool_called": "get_patient_id",
            "interactive_buttons": []
        }

    elif intent in ["APPOINTMENT_STATUS", "MY_APPOINTMENTS"]:
        # 1. Reset any stale booking stage & active booking flags
        state["booking_stage"] = None
        state["previous_question"] = None
        state["confirmation_pending"] = False
        state["department_name"] = None
        state["doctor_name"] = None
        state["active_workflow"] = "APPOINTMENT_LOOKUP"

        # 2. Get contact patient ID & WhatsApp number
        # The phone-based re-identification (earlier in this function) always sets
        # state["patient_id"] to the non-dependent primary patient. Anchor it here
        # as primary_patient_id so it won't be confused with any dependent's ID.
        if state.get("patient_id") and not state.get("primary_patient_id"):
            state["primary_patient_id"] = state["patient_id"]
        contact_pat_id = state.get("primary_patient_id") or state.get("patient_id")
        w_num = None
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
            r = cur.fetchone()
            if r and r[0]:
                w_num = r[0]
        finally:
            cur.close()
            conn.close()


        if w_num:
            all_pats = patient_id_service.get_all_patients_by_phone(w_num)
            if len(all_pats) > 1 and not state.get("selected_patient_id") and not state.get("entities", {}).get("booking_id") and not re.search(r"\b(APT-?\d{3,8})\b", message_text, re.IGNORECASE) and not re.search(r"\b(P\d{3,6}|PAT\d{4,6}|TST\d{3,6})\b", message_text, re.IGNORECASE) and not re.search(r"\b(son|daughter|child|kid|boy|girl)\b", message_text, re.IGNORECASE):
                return prompt_patient_selection(conversation_code, state, current_lang, action_intent="MY_APPOINTMENTS")

        # 3. Check for specific Booking ID query (e.g. APT12345)
        booking_id = state.get("entities", {}).get("booking_id")
        if not booking_id:
            m_id = re.search(r"\b(APT-?\d{3,8})\b", message_text, re.IGNORECASE)
            if m_id:
                booking_id = m_id.group(1).upper()
                state["entities"]["booking_id"] = booking_id

        if booking_id:
            tool_called = "get_appointment_status"
            appt_info = fetch_appointment_details_by_booking_id(booking_id) if sender_owns_booking(conversation_code, state, booking_id) else None
            if appt_info:
                response_text = format_single_appointment_card(appt_info)
            else:
                state["entities"]["booking_id"] = None
                response_text = f"Could not find an appointment with Booking ID *{booking_id}*. Please check the ID and try again."
            state["pending_stage"] = None
            state["previous_question"] = None
            state["active_workflow"] = None

        else:
            tool_called = "get_patient_appointments"
            # Extract subject, relationship, patient_reference, time_filter
            # IMPORTANT: Always prefer the CURRENT message (llm_route) over potentially
            # stale state values. State may still hold "patient_relationship = SON" from a
            # previous dependent booking, which would incorrectly return the son's appointments
            # when the parent asks "show my appointments".
            appt_subj = llm_route.get("appointment_subject") or state.get("appointment_subject")

            # rel_val: only inherit stale state relationship if appt_subj is explicitly DEPENDENT
            # (i.e., the current LLM routing says this is a dependent query). Never let old
            # booking state leak into a SELF appointment query.
            llm_rel = llm_route.get("relationship")
            if appt_subj == "SELF":
                # Explicit SELF query — ignore any stale patient_relationship from state
                rel_val = llm_rel
            else:
                rel_val = llm_rel or (state.get("patient_relationship") if appt_subj == "DEPENDENT" else None)

            pat_ref = llm_route.get("patient_reference") or state.get("patient_reference")
            time_filter = llm_route.get("time_filter") or state.get("time_filter") or "ALL"

            # Check if user is replying to pending dependent selection question
            is_replying_dep_selection = (state.get("pending_stage") == "AWAITING_DEPENDENT_SELECTION_APPT")

            target_patient_id = None
            target_name = "your"
            is_dependent_query = False

            # Check if explicit Patient ID or Dependent Name is mentioned in message or reply
            explicit_id_match = re.search(r"\b(P\d{3,6}|PAT\d{4,6}|TST\d{3,6})\b", message_text, re.IGNORECASE)
            if pat_ref or is_replying_dep_selection or explicit_id_match:
                input_to_resolve = pat_ref or (explicit_id_match.group(1) if explicit_id_match else message_text)
                res = patient_id_service.resolve_dependent_by_input(contact_pat_id, w_num, input_to_resolve)
                if not res.get("found") or not res.get("authorized"):
                    response_text = "I couldn't find that patient ID under your registered WhatsApp number. Please check the ID and try again."
                    state["pending_stage"] = None
                    state["previous_question"] = None
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "success": True,
                        "conversation_id": conversation_code,
                        "language": current_lang,
                        "intent": intent,
                        "response": response_text,
                        "interactive_buttons": []
                    }
                else:
                    target_patient_id = res["patient"]["id"]
                    target_name = res["patient"].get("first_name") or res["patient"].get("full_name") or "dependent"
                    is_dependent_query = True
                    state["pending_stage"] = None

            # If not resolved by patient_ref, check relationship (SON, DAUGHTER, CHILD etc.)
            # Only enter this branch when the query is explicitly about a dependent:
            #   - LLM said appt_subj == "DEPENDENT", OR
            #   - relationship keyword is in the CURRENT message text (not stale state)
            # NEVER enter this branch when appt_subj == "SELF".
            msg_has_dependent_keyword = bool(re.search(r"\b(son|daughter|child|kid|boy|girl)\b", message_text, re.IGNORECASE))
            is_explicit_self = (appt_subj == "SELF") or (not msg_has_dependent_keyword and not rel_val and appt_subj != "DEPENDENT")
            if not target_patient_id and not is_explicit_self and (appt_subj == "DEPENDENT" or rel_val or msg_has_dependent_keyword):
                if not rel_val:
                    if re.search(r"\b(son|boy)\b", message_text, re.IGNORECASE):
                        rel_val = "SON"
                    elif re.search(r"\b(daughter|girl)\b", message_text, re.IGNORECASE):
                        rel_val = "DAUGHTER"
                    elif re.search(r"\b(child|kid)\b", message_text, re.IGNORECASE):
                        rel_val = "CHILD"
                    else:
                        rel_val = "DEPENDENT"

                rel_display_map = {
                    "SON": "son",
                    "DAUGHTER": "daughter",
                    "CHILD": "child",
                    "KID": "child",
                    "DEPENDENT": "dependent"
                }
                rel_disp = rel_display_map.get(rel_val.upper(), "child")

                matching_deps = patient_id_service.get_matching_dependents(contact_pat_id, w_num, rel_val)

                if len(matching_deps) == 1:
                    # CASE A: Exactly 1 matching dependent -> auto resolve!
                    target_patient_id = matching_deps[0]["id"]
                    target_name = matching_deps[0].get("first_name") or matching_deps[0].get("full_name") or rel_disp
                    is_dependent_query = True
                elif len(matching_deps) > 1:
                    # CASE B: Multiple matching dependents -> ask clarification!
                    dep_names_str = ", ".join([f"*{d['first_name']}* ({d['patient_code']})" for d in matching_deps])
                    response_text = (
                        f"I have more than one {rel_disp} registered under your WhatsApp number ({dep_names_str}).\n\n"
                        f"Which {rel_disp}'s appointments would you like to see?\n\n"
                        f"Please provide the child's name or Patient ID."
                    )
                    state["pending_stage"] = "AWAITING_DEPENDENT_SELECTION_APPT"
                    state["previous_question"] = "AWAITING_DEPENDENT_SELECTION_APPT"
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "success": True,
                        "conversation_id": conversation_code,
                        "language": current_lang,
                        "intent": intent,
                        "response": response_text,
                        "interactive_buttons": []
                    }
                else:
                    # CASE C: 0 matching dependents
                    response_text = (
                        f"I don't have a {rel_disp} registered under your WhatsApp number.\n\n"
                        f"If you want to check another patient's appointments, please provide the patient's name or Patient ID."
                    )
                    state["pending_stage"] = None
                    state["previous_question"] = None
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "success": True,
                        "conversation_id": conversation_code,
                        "language": current_lang,
                        "intent": intent,
                        "response": response_text,
                        "interactive_buttons": []
                    }

            # Default: Self / Selected Patient Query
            if not target_patient_id:
                target_patient_id = state.get("selected_patient_id") or state.get("dependent_patient_id") or contact_pat_id
                target_name = "your"
                is_dependent_query = False

            # Retrieve appointments from database for target_patient_id
            pat_appts = fetch_patient_appointments(patient_id=target_patient_id, whatsapp_number=None, time_filter=time_filter)

            if pat_appts:
                cards = [format_single_appointment_card(a) for a in pat_appts]
                if is_dependent_query:
                    header = f"Here is {target_name}'s upcoming appointment:\n\n" if len(cards) == 1 else f"Here are {target_name}'s appointments:\n\n"
                else:
                    header = "Here is your upcoming appointment:\n\n" if len(cards) == 1 else "Here are your appointments:\n\n"
                response_text = header + "\n\n---\n\n".join(cards)
                state["interactive_buttons"] = [
                    {"id": "btn_book_appt", "title": "Book Appointment"},
                    {"id": "btn_hosp_info", "title": "Hospital Information"}
                ]
            else:
                if is_dependent_query:
                    response_text = f"{target_name} doesn't have any appointments currently."
                else:
                    response_text = "You don't have any appointments currently."
                state["interactive_buttons"] = [
                    {"id": "btn_book_appt", "title": "Book Appointment"}
                ]

            state["pending_stage"] = None
            state["previous_question"] = None
            state["active_workflow"] = None

    elif intent == "BOOK_APPOINTMENT":
        w_num = conversation_code.replace("WA_", "").split("_")[0]
        conn = db_config.get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
            r = cur.fetchone()
            if r and r[0]:
                w_num = r[0]
        finally:
            cur.close()
            conn.close()

        all_pats = patient_id_service.get_all_patients_by_phone(w_num)
        if len(all_pats) > 1 and not state.get("selected_patient_id"):
            return prompt_patient_selection(conversation_code, state, current_lang, action_intent="BOOK_APPOINTMENT")

        msg_clean = message_text.lower().strip()
        state["interactive_buttons"] = []

        # ─── Handle split time input: '5' then 'PM' in separate messages ───
        # If previous message was a bare digit (stored in pending_time_digit) and
        # this message is 'pm'/'am', combine them.
        msg_lwr = message_text.lower().strip()
        if msg_lwr in ["pm", "am", "p.m.", "a.m."]:
            pending_digit = state.get("pending_time_digit")
            curr_t = state["entities"].get("appointment_time")
            if pending_digit:
                # Combine: pending_digit was stored as HH:00 (possibly wrong period)
                parts_t = str(pending_digit).split(":")
                hh = int(parts_t[0])
                mm = parts_t[1] if len(parts_t) > 1 else "00"
                if "pm" in msg_lwr and hh < 12:
                    hh += 12
                elif "am" in msg_lwr and hh == 12:
                    hh = 0
                state["entities"]["appointment_time"] = f"{hh:02d}:{mm}"
                state["pending_time_digit"] = None
            elif curr_t:
                # Correct already-stored time's AM/PM
                parts_t = curr_t.split(":")
                hh = int(parts_t[0])
                mm = parts_t[1] if len(parts_t) > 1 else "00"
                if "pm" in msg_lwr and hh < 12:
                    hh += 12
                elif "am" in msg_lwr and hh == 12:
                    hh = 0
                state["entities"]["appointment_time"] = f"{hh:02d}:{mm}"
        else:
            state["pending_time_digit"] = None

        # Detect standalone digit (save as pending_time_digit for next AM/PM message)
        _is_standalone_digit = re.match(r"^\d{1,2}$", msg_lwr.strip())
        if _is_standalone_digit:
            _d = int(msg_lwr.strip())
            if 1 <= _d <= 12:
                state["pending_time_digit"] = f"{_d:02d}:00"
            else:
                state["pending_time_digit"] = None
        elif msg_lwr not in ["pm", "am", "p.m.", "a.m."]:
            state["pending_time_digit"] = None

        # 1. Handle explicit confirmation pending state
        if state.get("confirmation_pending"):
            if is_affirmative or msg_clean in ["btn_confirm_appt", "confirm appointment", "confirm"]:
                state["payment_status"] = None
                state["booking_id"] = None
                state["payment_id"] = None
                state["payment_reference"] = None
                state["transaction_reference"] = None
                if isinstance(state.get("entities"), dict):
                    state["entities"]["booking_id"] = None
                if True:
                    doc_id = state["entities"].get("doctor_id")
                    doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General Medicine", "consultation_fee": 800}
                    fee_val = doc_info.get("consultation_fee") or 800
                    fee_str = f"₹{fee_val:.0f}" if (isinstance(fee_val, float) and fee_val.is_integer()) or isinstance(fee_val, int) else f"₹{fee_val}"
                    appt_date = state["entities"].get("appointment_date")
                    appt_time = state["entities"].get("appointment_time")

                    # Revalidate slot before asking for payment
                    if doc_id and appt_date and appt_time:
                        res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                        avail = res_slots.get("slots", []) if res_slots.get("success") else []
                        if appt_time not in avail:
                            state["entities"]["appointment_time"] = None
                            state["confirmation_pending"] = False
                            if avail:
                                res_p = build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, avail, current_lang=current_lang, intent=intent)
                                res_p["response"] = f"Sorry, *{format_time_12h(appt_time)}* is no longer available on *{appt_date}*.\n\n" + res_p["response"]
                                return res_p

                    # Create PENDING payment entry in PostgreSQL payments table
                    pat_id = state.get("dependent_patient_id") or state.get("patient_id")
                    pay_ref = f"PAY{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(1000, 9999)}"
                    pay_db_id = None
                    if pat_id:
                        conn = db_config.get_db_connection()
                        cur = conn.cursor()
                        try:
                            cur.execute("""
                                INSERT INTO payments (payment_reference, patient_id, bill_id, amount, currency, payment_method, payment_status, payment_date, payer_type, created_at, updated_at)
                                VALUES (%s, %s, NULL, %s, 'INR', 'GPAY', 'PENDING', CURRENT_TIMESTAMP, 'PATIENT', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                                RETURNING id;
                            """, (pay_ref, pat_id, fee_val))
                            pay_db_id = cur.fetchone()[0]
                            conn.commit()
                        except Exception as e:
                            print(f"[PAYMENT_DB_ERR] Error creating pending payment: {e}")
                            conn.rollback()
                        finally:
                            cur.close()
                            conn.close()

                    state["payment_id"] = pay_db_id
                    state["payment_reference"] = pay_ref
                    state["payment_amount"] = fee_val
                    state["conversation_state"] = "PAYMENT_METHOD_REQUIRED"
                    state["confirmation_pending"] = False

                    pay_method_buttons = [
                        language_service.get_translated_button("btn_pay_gpay", current_lang),
                        language_service.get_translated_button("btn_pay_phonepe", current_lang),
                        language_service.get_translated_button("btn_pay_paytm", current_lang),
                        language_service.get_translated_button("btn_pay_upi", current_lang),
                        language_service.get_translated_button("btn_pay_netbanking", current_lang),
                        language_service.get_translated_button("btn_pay_desk", current_lang)
                    ]
                    payment_details = {
                        "doctor": doc_info["name"],
                        "department": doc_info["department"],
                        "date": appt_date,
                        "time": format_time_12h(appt_time),
                        "amount": fee_val
                    }
                    response_text = language_service.format_payment_request_card(payment_details, current_lang)
                    state["interactive_buttons"] = pay_method_buttons
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": pay_method_buttons
                    }

                pat_id = state["patient_id"]
                doc_id = state["entities"]["doctor_id"]
                dept_id = state["entities"]["department_id"]

                # Guard: if doctor_id is missing at confirmation, we cannot proceed
                if not doc_id:
                    state["confirmation_pending"] = False
                    state["entities"]["appointment_time"] = None
                    state["entities"]["appointment_date"] = None
                    response_text = (
                        "I'm sorry, I lost track of your doctor selection. "
                        "Let's start over.\n\nWhich doctor or department would you like to book with?"
                    )
                    state["conversation_state"] = "DOCTOR_SELECTION_REQUIRED"
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }

                # Always sync dept_id from doc_id if doc_id is present
                if doc_id:
                    conn = db_config.get_db_connection()
                    cur = conn.cursor()
                    try:
                        cur.execute("SELECT department_id FROM doctors WHERE id = %s;", (doc_id,))
                        row = cur.fetchone()
                        if row:
                            dept_id = row[0]
                            state["entities"]["department_id"] = dept_id
                    finally:
                        cur.close()
                        conn.close()

                appt_date = state["entities"]["appointment_date"]
                appt_time = state["entities"]["appointment_time"]
                reason = state["entities"]["reason"] or "General Checkup"

                if not pat_id:
                    response_text = "Please register or identify yourself before confirming an appointment."
                    state["intent"] = "IDENTIFY_PATIENT"
                    state["interactive_buttons"] = [
                        {"id": "btn_first_time", "title": "First-time Patient"},
                        {"id": "btn_existing", "title": "Existing Patient"}
                    ]
                else:
                    # Resolve patient_id for booking (Self vs Child/Family Member)
                    app_for = state["entities"].get("appointment_for")
                    c_name = state["entities"].get("patient_name") or state["entities"].get("patient_name_override")
                    
                    if (app_for in ["CHILD", "FAMILY_MEMBER"] or c_name) and pat_id:
                        booking_pat_id = resolve_or_create_child_patient(
                            parent_patient_id=pat_id,
                            child_name=c_name or "Family Member",
                            dob_str=state["entities"].get("date_of_birth"),
                            gender=state["entities"].get("gender"),
                            email=state["entities"].get("email"),
                            relationship=state["entities"].get("relationship") or "CHILD"
                        )
                    else:
                        booking_pat_id = pat_id

                    if not appt_date:
                        print(f"[BOOKING_GUARD] STOP: appointment_date is missing from state before calling booking service!")
                        state["confirmation_pending"] = False
                        response_text = language_service.translate_response("ASK_DATE", current_lang) if current_lang != "ENGLISH" else "Appointment date is required. Which date would you like to book?"
                        state["conversation_state"] = "AWAITING_DATE"
                        state_manager.save_conversation_state(conversation_code, state)
                        log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                        return {
                            "response": response_text,
                            "intent": "BOOK_APPOINTMENT",
                            "language": current_lang,
                            "interactive_buttons": []
                        }

                    print(f"[CONFIRMATION_PAYLOAD_VALIDATED] patient_id={booking_pat_id}, doctor_id={doc_id}, department_id={dept_id}, appointment_date={appt_date}, appointment_time={appt_time}, selected_slot_id={state.get('selected_slot_id') or state['entities'].get('selected_slot_id')}, reason={reason}")

                    tool_called = "book_appointment"
                    res = tool_registry.tool_book_appointment(
                        conversation_code=conversation_code,
                        patient_id=booking_pat_id,
                        doctor_id=doc_id,
                        department_id=dept_id,
                        date_str=appt_date,
                        time_str=appt_time,
                        reason=reason,
                        user_id=None
                    )
                    state["confirmation_pending"] = False
                    state["confirmation_details"] = {}

                    if res["success"]:
                        doc_details = resolve_doctor_details(doc_id)
                        display_pat = c_name if (c_name and app_for in ["CHILD", "FAMILY_MEMBER"]) else None
                        display_pat_code = state.get("dependent_patient_code") or state.get("patient_code")
                        conn = db_config.get_db_connection()
                        cur = conn.cursor()
                        try:
                            cur.execute("SELECT first_name, last_name, patient_code FROM patients WHERE id = %s;", (booking_pat_id,))
                            p_row = cur.fetchone()
                            if p_row:
                                if not display_pat:
                                    display_pat = f"{p_row[0]} {p_row[1] or ''}".strip()
                                if len(p_row) > 2 and p_row[2]:
                                    display_pat_code = p_row[2]
                        finally:
                            cur.close()
                            conn.close()

                        pat_code_line = f"Patient ID: {display_pat_code}\n" if display_pat_code else ""
                        email_note = f"\n\nA confirmation email has also been sent to {state['entities'].get('email')}." if state["entities"].get("email") else "\n\nA confirmation email has also been sent."

                        response_text = (
                            f"✅ *Appointment confirmed!*\n\n"
                            f"Patient: {display_pat or 'Patient'}\n"
                            f"{pat_code_line}"
                            f"Doctor: {doc_details['name']}\n"
                            f"Department: {doc_details['department']}\n"
                            f"Date: {appt_date}\n"
                            f"Time: {format_time_12h(appt_time)}\n"
                            f"Appointment ID: {res['data']['booking_id']}"
                            f"{email_note}\n\n"
                            f"Thank you for using Hospital Patient Desk.\n\n"
                            f"Would you like information about:"
                        )
                        state["intent"] = "POST_BOOKING"
                        state["previous_question"] = "post_booking_help"
                        state["entities"] = {
                            "patient_id": state["patient_id"],
                            "doctor_id": None, "department_id": None,
                            "appointment_date": None, "appointment_time": None,
                            "booking_id": None, "reason": None
                        }
                        state["interactive_buttons"] = [
                            {"id": "btn_hosp_info", "title": "Hospital Information"},
                            {"id": "btn_doctor_avail", "title": "Doctor Information"},
                            {"id": "btn_other_services", "title": "Other Services"}
                        ]
                    else:
                        state["confirmation_pending"] = False
                        state["entities"]["appointment_time"] = None
                        doc_id = state["entities"].get("doctor_id")
                        appt_date = state["entities"].get("appointment_date")
                        doc_info = resolve_doctor_details(doc_id)
                        res_alt = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date) if (doc_id and appt_date) else {}
                        avail_slots_str = ", ".join(res_alt.get("slots", [])) if res_alt.get("slots") else "No remaining slots for this date"
                        err_reason = res.get('error', 'The selected appointment slot is no longer available.')
                        response_text = (
                            f"Booking could not be completed: {err_reason}\n\n"
                            f"Available alternative slots for {doc_info['name']} on {appt_date}:\n"
                            f"• {avail_slots_str}\n\n"
                            f"Please reply with your preferred appointment time."
                        )
            elif is_negative or msg_clean in ["btn_cancel_appt", "cancel"]:
                response_text, _ = discard_pending_booking(state)
            elif msg_clean in ["btn_change_appt", "change details", "change"]:
                state["confirmation_pending"] = False
                state["change_pending"] = True
                response_text = language_service.translate_response("CHANGE_DETAILS_PROMPT", current_lang)
                state["interactive_buttons"] = [
                    language_service.get_translated_button("btn_chg_name", current_lang),
                    language_service.get_translated_button("btn_chg_doctor", current_lang),
                    language_service.get_translated_button("btn_chg_date", current_lang),
                    language_service.get_translated_button("btn_chg_time", current_lang),
                    language_service.get_translated_button("btn_chg_reason", current_lang),
                ]
            else:
                response_text = language_service.translate_response("CONFIRM_APPOINTMENT_PROMPT", current_lang)
                state["interactive_buttons"] = [
                    language_service.get_translated_button("btn_confirm_appt", current_lang),
                    language_service.get_translated_button("btn_change_appt", current_lang),
                    language_service.get_translated_button("btn_cancel_appt", current_lang)
                ]
        else:
            rule_ext = entity_extractor.extract_entities(message_text)

            # 0. Check explicit request for available times / slots when doctor/date/dept context exists
            avail_query_kws = [
                "available time", "available times", "available slot", "available slots",
                "what times", "what time", "show time", "show times", "show slot", "show slots",
                "tell available", "can you tell", "list times", "list slots", "time slots",
                "when can i book", "when available"
            ]
            is_asking_slots = any(kw in msg_clean for kw in avail_query_kws)
            doc_id_ctx = state["entities"].get("doctor_id") or rule_ext.get("doctor_id")
            dept_id_ctx = state["entities"].get("department_id") or rule_ext.get("department_id")
            appt_date_ctx = state["entities"].get("appointment_date") or entity_extractor.parse_natural_date(message_text.lower())

            if is_asking_slots and (doc_id_ctx or dept_id_ctx or appt_date_ctx):
                if not appt_date_ctx:
                    appt_date_ctx = entity_extractor.parse_natural_date("tomorrow")
                    state["entities"]["appointment_date"] = appt_date_ctx
                
                if not doc_id_ctx and dept_id_ctx:
                    # Do not auto-select a doctor. Doctor must be selected by patient.
                    doc_id_ctx = None

                if doc_id_ctx:
                    doc_info = resolve_doctor_details(doc_id_ctx)
                    res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id_ctx, appt_date_ctx)
                    slots_list = res_slots.get("slots", []) if res_slots.get("success") else []
                    if slots_list:
                        return build_verified_slot_selection_response(conversation_code, state, doc_id_ctx, doc_info, appt_date_ctx, slots_list, current_lang=current_lang, intent=intent)
                    else:
                        response_text = (
                            f"Sorry, *{doc_info['name']}* has no available slots on *{appt_date_ctx}*. "
                            f"All slots are fully booked for that day.\n\n"
                            f"📅 Please try a different date. Which date would you prefer?"
                        )
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }

            # 1. Check if this is a fresh generic appointment initiation command
            extracted_reason = llm_route.get("medical_reason") or (llm_route.get("symptoms")[0] if llm_route.get("symptoms") else None)
            extracted_dept = llm_route.get("department")

            has_symptom_or_dept_or_doc = bool(
                state.get("entities", {}).get("doctor_id") or
                state.get("entities", {}).get("department_id") or
                extracted_dept or
                extracted_reason or
                state.get("entities", {}).get("reason") or
                state.get("entities", {}).get("symptoms")
            )

            # Generic booking intent phrases — always treated as a fresh start (never as a symptom)
            GENERIC_BOOKING_PHRASES = {
                "book appointment", "btn_book_appt", "book an appointment",
                "i want to book an appointment", "appointment booking", "book appt", "book",
                "new appointment", "new appoinment", "book new appointment", "book new appoinment",
                "new appt", "book a new appointment", "book another appointment",
                "i want an appointment", "i need an appointment", "make appointment",
                "schedule appointment", "set appointment"
            }
            is_explicit_booking_request = (
                btn_id in ["btn_book_appt", "btn_cat_appts"] or
                msg_clean in GENERIC_BOOKING_PHRASES or
                any(phrase in msg_clean for phrase in ["new appointment", "book new", "book another", "new appt"])
            )

            is_awaiting_symptom = (
                state.get("booking_stage") == "AWAITING_SYMPTOM" or
                state.get("previous_question") == "ask_booking_symptom" or
                state.get("conversation_state") == "BOOKING_REASON_REQUIRED"
            )

            is_mid_booking_flow = state.get("booking_stage") in ["AWAITING_DATE", "AWAITING_DOCTOR", "AWAITING_TIME", "AWAITING_CONFIRMATION", "AWAITING_DEPARTMENT_CONFIRM"] or state.get("conversation_state") in ["DOCTOR_SELECTION_REQUIRED", "TIME_SELECTION", "DATE_REQUIRED", "CONFIRMATION"]

            if is_awaiting_symptom and not is_explicit_booking_request:
                is_generic_booking_start = False
            else:
                is_generic_booking_start = (
                    not has_symptom_or_dept_or_doc and
                    not state.get("confirmation_pending") and
                    not is_mid_booking_flow
                )

            if is_generic_booking_start:
                # Clear stale entities for fresh booking (including any leftover cancel reason)
                state["entities"]["doctor_id"] = None
                state["entities"]["department_id"] = None
                state["entities"]["reason"] = None
                state["entities"]["symptoms"] = []
                state["entities"]["appointment_date"] = None
                state["entities"]["appointment_time"] = None
                state["entities"]["booking_id"] = None
                state["conversation_state"] = "BOOKING_REASON_REQUIRED"
                state["booking_stage"] = "AWAITING_SYMPTOM"
                state["previous_question"] = "ask_booking_symptom"

                response_text = language_service.translate_response("ASK_BOOKING_REASON", current_lang)
                state["interactive_buttons"] = []
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                print("[CONVERSATION_STATE] Fresh appointment flow initiated. State: BOOKING_REASON_REQUIRED")
                return {
                    "response": response_text,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": []
                }

            # 1b. Check for ambiguous symptom (Requirement 10 & Scenarios 12/13)
            msg_lower_check = message_text.lower().strip()
            specific_body_part_or_dept = any(b in msg_lower_check for b in [
                "chest", "heart", "knee", "joint", "back", "bone", "skin", "hair", "ear", "throat",
                "nose", "eye", "stomach", "fever", "cough", "cold", "acne", "rash", "pregnant", "pregnancy"
            ])
            is_ambiguous_symptom = (
                msg_lower_check in ["i have pain", "pain", "my pain", "i don't feel well", "not feeling well", "don't feel well", "unwell", "ill", "having pain", "feel sick"] or
                (any(phrase in msg_lower_check for phrase in ["i have pain", "don't feel well", "not feeling well", "feel unwell"]) and not specific_body_part_or_dept)
            ) and not state["entities"].get("doctor_id")

            if is_ambiguous_symptom:
                if "pain" in msg_lower_check:
                    response_text = "Could you tell me where you are experiencing the pain, such as chest, stomach, back, knee, or somewhere else?"
                else:
                    response_text = "Could you please describe what symptom or health issue you are experiencing (e.g., fever, cold, skin rash, joint pain)?"
                state["conversation_state"] = "BOOKING_REASON_REQUIRED"
                state["previous_question"] = "ask_booking_symptom"
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                print("[CONVERSATION_STATE] Ambiguous symptom prompt sent. State: BOOKING_REASON_REQUIRED")
                return {
                    "response": response_text,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": []
                }

            # 2. Handle patient response to symptom/cause prompt
            if (state.get("booking_stage") == "AWAITING_SYMPTOM" or state.get("previous_question") == "ask_booking_symptom" or state.get("conversation_state") == "BOOKING_REASON_REQUIRED") and detected_intent != "GREETING":
                # Guard: if user is re-stating a booking intent (not a real symptom), re-ask for symptom
                _generic_booking_kws = [
                    "new appointment", "new appoinment", "book appointment", "book new",
                    "book another", "new appt", "appointment", "book appt", "make appointment"
                ]
                if any(kw in msg_clean for kw in _generic_booking_kws) and not extracted_reason:
                    response_text = language_service.translate_response("ASK_BOOKING_REASON", current_lang)
                    state["booking_stage"] = "AWAITING_SYMPTOM"
                    state["previous_question"] = "ask_booking_symptom"
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }

                state["booking_stage"] = None
                state["previous_question"] = None

                # Department mapping reads the patient's full answer; the stored and displayed
                # reason is the concise complaint extracted from it, never the raw sentence.
                if message_text and not message_text.strip().lower().startswith("btn_") and message_text.strip().lower() not in _generic_booking_kws:
                    symptom_source_text = message_text.strip()
                else:
                    symptom_source_text = extracted_reason or "consultation"
                symptom_input = resolve_reason_for_visit(llm_route, symptom_source_text) or "Consultation"

                extracted_dept_id = llm_route.get("department_id")
                dept_name = extracted_dept or entity_extractor.map_symptom_to_department_name(symptom_source_text)

                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    row = None
                    if extracted_dept_id:
                        cur.execute("SELECT id, department_name FROM departments WHERE id = %s AND UPPER(status) = 'ACTIVE';", (extracted_dept_id,))
                        row = cur.fetchone()
                    if not row and dept_name:
                        cur.execute("SELECT id, department_name FROM departments WHERE LOWER(department_name) = LOWER(%s) AND UPPER(status) = 'ACTIVE';", (dept_name,))
                        row = cur.fetchone()
                    if not row and dept_name:
                        cur.execute("SELECT id, department_name FROM departments WHERE department_name ILIKE %s AND UPPER(status) = 'ACTIVE';", (f"%{dept_name}%",))
                        row = cur.fetchone()
                    if not row:
                        response_text = (
                            f"Could you tell me a bit more about your *{symptom_source_text}* problem "
                            f"so I can connect you with the right specialist?"
                        )
                        state["booking_stage"] = "AWAITING_SYMPTOM"
                        state["conversation_state"] = "AWAITING_REASON"
                        state_manager.save_conversation_state(conversation_code, state)
                        log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                        return {
                            "response": response_text,
                            "intent": "BOOK_APPOINTMENT",
                            "language": current_lang,
                            "interactive_buttons": [
                                {"id": "btn_another_dept", "title": "Choose Department"},
                                {"id": "btn_front_desk", "title": "Contact Front Desk"}
                            ]
                        }

                    dept_id, resolved_dept_name = row[0], row[1]
                    print(f"[DATABASE_LOOKUP] Querying active doctors for department_id={dept_id} ({resolved_dept_name})")
                    cur.execute("SELECT id, display_name, specialization FROM doctors WHERE department_id = %s AND UPPER(status) = 'ACTIVE' ORDER BY id;", (dept_id,))
                    docs = cur.fetchall()
                finally:
                    cur.close()
                    conn.close()

                if not docs:
                    response_text = (
                        f"For *{symptom_input}*, our *\"{resolved_dept_name}\"* department currently has no active doctors listed for online booking.\n\n"
                        f"You can contact our hospital front desk directly or select a different department."
                    )
                    state["conversation_state"] = "AWAITING_REASON"
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": [
                            {"id": "btn_another_dept", "title": "Choose Department"},
                            {"id": "btn_front_desk", "title": "Contact Front Desk"}
                        ]
                    }

                state["entities"]["department_id"] = dept_id
                state["department_name"] = resolved_dept_name
                state["selected_department_name"] = resolved_dept_name
                state["selected_department_id"] = dept_id
                state["entities"]["reason"] = symptom_input
                state["entities"]["doctor_id"] = None
                state["doctor_name"] = None
                state["selected_doctor_id"] = None
                state["selected_doctor_name"] = None

                target_date = state["entities"].get("appointment_date")

                # Build doctor listing & slots
                spec_singular, spec_plural = get_specialist_titles(resolved_dept_name)
                doctor_listings = []
                buttons = []
                for doc_id, doc_name, doc_spec in docs:
                    doc_name_clean = doc_name.replace("Dr. Dr.", "Dr.").strip() if doc_name else "Doctor"
                    if target_date:
                        res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, target_date)
                        slots = res_slots.get("slots", []) if res_slots.get("success") else []
                        slots_str = ", ".join([format_time_12h(s) for s in slots[:6]]) if slots else "No remaining slots on this date"
                        doctor_listings.append(f"• *{doc_name_clean}* — {resolved_dept_name} (Available slots on {target_date}:\n  {slots_str})")
                    else:
                        info = get_doctor_working_info_and_next_slots(doc_id, llm_intent_router._get_ist_date_str())
                        doctor_listings.append(f"• *{doc_name_clean}* — {resolved_dept_name} ({info['working_days_str']})")
                    buttons.append({"id": f"btn_doc_{doc_id}", "title": doc_name_clean[:24]})

                doc_text_block = "\n".join(doctor_listings)

                if current_lang == "TAMIL":
                    response_text = (
                        f"*{symptom_input}* பிரச்சினைக்காக, எங்கள் *\"{resolved_dept_name}\"* துறையை அணுக வேண்டும்.\n\n"
                        f"கிடைக்கக்கூடிய மருத்துவர்கள்:\n"
                        f"{doc_text_block}\n\n"
                        f"எந்த மருத்துவரை அணுக விரும்புகிறீர்கள்?"
                    )
                elif current_lang == "HINDI":
                    response_text = (
                        f"*{symptom_input}* की समस्या के लिए, आपको हमारे *\"{resolved_dept_name}\"* विभाग से परामर्श करना चाहिए।\n\n"
                        f"उपलब्ध डॉक्टर:\n"
                        f"{doc_text_block}\n\n"
                        f"आप किस डॉक्टर से परामर्श करना चाहते हैं?"
                    )
                elif current_lang == "TELUGU":
                    response_text = (
                        f"*{symptom_input}* సమస్య కొరకు, మీరు మా *\"{resolved_dept_name}\"* విభాగాన్ని సంప్రదించాలి.\n\n"
                        f"అందుబాటులో ఉన్న డాక్టర్లు:\n"
                        f"{doc_text_block}\n\n"
                        f"మీరు ఏ డాక్టర్‌ను సంప్రదించాలనుకుంటున్నారు?"
                    )
                elif current_lang == "MALAYALAM":
                    response_text = (
                        f"*{symptom_input}* എന്ന പ്രശ്നത്തിന്, ഞങ്ങളുടെ *\"{resolved_dept_name}\"* വിഭാഗവുമായി ബന്ധപ്പെടുക.\n\n"
                        f"ലഭ്യമായ ഡോക്ടർമാർ:\n"
                        f"{doc_text_block}\n\n"
                        f"ഏത് ഡോക്ടറെയാണ് കാണേണ്ടത്?"
                    )
                elif current_lang == "KANNADA":
                    response_text = (
                        f"*{symptom_input}* ಸಮಸ್ಯೆಗೆ, ನೀವು ನಮ್ಮ *\"{resolved_dept_name}\"* ವಿಭಾಗವನ್ನು ಸಂಪರ್ಕಿಸಬೇಕು.\n\n"
                        f"ಲಭ್ಯವಿರುವ ವೈದ್ಯರು:\n"
                        f"{doc_text_block}\n\n"
                        f"ಯಾವ ವೈದ್ಯರನ್ನು ಸಂಪರ್ಕಿಸಲು ಬಯಸುತ್ತೀರಿ?"
                    )
                elif current_lang == "URDU":
                    response_text = (
                        f"*{symptom_input}* کے مسئلے کے لیے، آپ کو ہمارے *\"{resolved_dept_name}\"* شعبہ سے مشورہ کرنا چاہیے۔\n\n"
                        f"دستیاب ڈاکٹر:\n"
                        f"{doc_text_block}\n\n"
                        f"آپ کس ڈاکٹر سے مشورہ کرنا چاہتے ہیں؟"
                    )
                else:
                    response_text = (
                        f"For *{symptom_input}*, you should consult our *\"{resolved_dept_name}\"* department.\n\n"
                        f"Here are the available {spec_plural}:\n"
                        f"{doc_text_block}\n\n"
                        f"Which doctor would you like to consult?"
                    )

                state["conversation_state"] = "DOCTOR_SELECTION_REQUIRED"
                state["interactive_buttons"] = buttons[:3]
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                print(f"[DOCTOR_SELECTION] Displayed {len(docs)} doctor options for {resolved_dept_name}. State: DOCTOR_SELECTION_REQUIRED")
                return {
                    "response": response_text,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": state["interactive_buttons"]
                }

            # 3. Handle value entry if we are waiting for a specific updated field from Change Details
            if state.get("change_pending_field"):
                field_type = state["change_pending_field"]
                state["change_pending_field"] = None
                state["change_pending"] = False
                val = message_text.strip()
                if val and not entity_extractor.is_command_phrase(val):
                    if field_type == "patient_name":
                        state["entities"]["patient_name_override"] = val
                    elif field_type == "reason":
                        new_reason = resolve_reason_for_visit(llm_route, val)
                        if new_reason:
                            state["entities"]["reason"] = new_reason
                    elif field_type == "time":
                        parsed_t = entity_extractor.parse_natural_time(val.lower())
                        if parsed_t:
                            state["entities"]["appointment_time"] = parsed_t
                    elif field_type == "date":
                        norm_d, _, _ = date_normalizer.parse_and_normalize_date(val)
                        if norm_d:
                            state["entities"]["appointment_date"] = norm_d

            # 2. Handle change_pending field selection prompt response
            elif state.get("change_pending"):
                state["change_pending"] = False
                if any(w in msg_clean for w in ["name", "patient", "person"]):
                    state["change_pending_field"] = "patient_name"
                    response_text = "Please enter the updated patient full name:"
                    state["interactive_buttons"] = []
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }
                elif any(w in msg_clean for w in ["reason", "problem", "symptom", "issue", "why"]):
                    state["change_pending_field"] = "reason"
                    response_text = "Please enter your updated reason for visit:"
                    state["interactive_buttons"] = []
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }
                elif any(w in msg_clean for w in ["time", "slot", "timing", "hour", "clock"]):
                    state["change_pending_field"] = "time"
                    state["entities"]["appointment_time"] = None
                    doc_id = state["entities"].get("doctor_id")
                    appt_date = state["entities"].get("appointment_date")
                    if doc_id and appt_date:
                        res_alt = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                        slots_list = res_alt.get("slots", []) if res_alt.get("success") else []
                        if slots_list:
                            doc_info = resolve_doctor_details(doc_id)
                            return build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, slots_list, current_lang=current_lang, intent=intent)
                    response_text = "Please enter your updated preferred appointment time:"
                    state["interactive_buttons"] = []
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }
                elif any(w in msg_clean for w in ["date", "day", "tomorrow", "today", "when"]):
                    state["change_pending_field"] = "date"
                    state["entities"]["appointment_date"] = None
                    state["entities"]["appointment_time"] = None
                    response_text = "Please enter your updated preferred appointment date (e.g. tomorrow, 2026-09-03):"
                    state["interactive_buttons"] = []
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }
                elif any(w in msg_clean for w in ["doctor", "dept", "department", "specialist", "dr"]):
                    state["entities"]["doctor_id"] = None
                    state["entities"]["department_id"] = None
                    state["entities"]["appointment_date"] = None
                    state["entities"]["appointment_time"] = None
                    response_text = "Which doctor or department would you like to switch to?"
                    state["interactive_buttons"] = []
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }
                else:
                    state["change_pending"] = True
                    response_text = "Please specify which detail you would like to change: Patient Name, Doctor, Date, Time, or Reason."
                    state["interactive_buttons"] = []
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }

            # 2. Handle explicit available time/slots query
            avail_query_kws = [
                "available time", "available times", "available slot", "available slots",
                "what times", "what time", "show time", "show times", "show slot", "show slots",
                "show the available", "can you show", "when will", "when is", "when does",
                "when can", "when.*available", "available.*time"
            ]
            if any(kw in msg_clean for kw in avail_query_kws):
                doc_id = state["entities"].get("doctor_id")
                appt_date = state["entities"].get("appointment_date")
                if doc_id and appt_date:
                    doc_info = resolve_doctor_details(doc_id)
                    res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                    slots_list = res_slots.get("slots", []) if res_slots.get("success") else []
                    if slots_list:
                        return build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, slots_list, current_lang=current_lang, intent="BOOK_APPOINTMENT")
                    else:
                        # No slots — clear the date and ask for another
                        state["entities"]["appointment_date"] = None
                        response_text = (
                            f"Sorry, *{doc_info['name']}* has no available slots on *{appt_date}*. "
                            f"All slots are fully booked for that day.\n\n"
                            f"📅 Please try a different date. Which date would you prefer?"
                        )
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }

            # 3. Extract multi-field entities via LLM / Rule Extractor
            llm_info = llm_service.extract_structured_info(message_text, state, current_lang)
            rule_ext = entity_extractor.extract_entities(message_text)

            # ── Symptom / LLM → Department mapping & stale context clearing ──
            target_dept_name = llm_route.get("department") or llm_info.get("department") or entity_extractor.map_symptom_to_department_name(message_text)
            if target_dept_name and isinstance(target_dept_name, str):
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("SELECT id FROM departments WHERE department_name ILIKE %s AND status='ACTIVE';", (target_dept_name.strip(),))
                    dept_row = cur.fetchone()
                    if dept_row:
                        new_dept_id = dept_row[0]
                        curr_dept_id = state["entities"].get("department_id")
                        if new_dept_id != curr_dept_id and (target_dept_name != "General Medicine" or not curr_dept_id):
                            rule_ext["department_id"] = new_dept_id
                            state["entities"]["department_id"] = new_dept_id
                            state["department_name"] = target_dept_name
                            state["entities"]["doctor_id"] = None
                            state["selected_doctor_id"] = None
                            state["selected_doctor_name"] = None
                            state["doctor_name"] = None
                        elif not curr_dept_id:
                            rule_ext["department_id"] = new_dept_id
                            state["entities"]["department_id"] = new_dept_id
                            state["department_name"] = target_dept_name
                finally:
                    cur.close()
                    conn.close()

            # Handle change_pending_field for patient_name
            if state.get("change_pending_field") == "patient_name":
                state["change_pending_field"] = None
                new_name = message_text.strip()
                if new_name and not entity_extractor.is_command_phrase(new_name):
                    state["entities"]["patient_name_override"] = new_name

            # Handle standalone "am" / "pm" when time digit was sent previously
            msg_clean_time = message_text.lower().strip()
            if msg_clean_time in ["am", "pm", "a.m.", "p.m."]:
                curr_t = state["entities"].get("appointment_time")
                if curr_t:
                    parts = curr_t.split(":")
                    hh = int(parts[0])
                    mm = parts[1]
                    if "pm" in msg_clean_time and hh < 12:
                        hh += 12
                    elif "am" in msg_clean_time and hh == 12:
                        hh = 0
                    state["entities"]["appointment_time"] = f"{hh:02d}:{mm}"

            # Doctor & Department matching
            if rule_ext.get("doctor_id"):
                state["entities"]["doctor_id"] = rule_ext["doctor_id"]
            elif llm_info.get("doctor") and rule_ext.get("doctor_id"):
                state["entities"]["doctor_id"] = rule_ext["doctor_id"]

            if rule_ext.get("department_id") and not state["entities"].get("doctor_id"):
                state["entities"]["department_id"] = rule_ext["department_id"]
            elif llm_info.get("department") and not state["entities"].get("department_id") and not state["entities"].get("doctor_id"):
                if rule_ext.get("department_id"):
                    state["entities"]["department_id"] = rule_ext["department_id"]

            # Always sync department_id from doctor_id if doctor_id is present
            if state["entities"].get("doctor_id"):
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("SELECT department_id FROM doctors WHERE id = %s;", (state["entities"]["doctor_id"],))
                    row = cur.fetchone()
                    if row:
                        state["entities"]["department_id"] = row[0]
                finally:
                    cur.close()
                    conn.close()

            # Do NOT auto-resolve doctor from department. Doctor selection must be explicitly requested or selected by patient.


            # Date Normalization & Ambiguity Check (STRICT: Reject past dates and birth dates)
            # FIX: Guard against secondary LLM extraction overwriting a confirmed appointment_date
            existing_confirmed_date = state["entities"].get("appointment_date")
            date_candidate = llm_info.get("appointment_date") or rule_ext.get("appointment_date")
            if existing_confirmed_date and date_candidate:
                # Only allow overwrite if the user explicitly mentioned a date in THIS message
                user_explicitly_mentioned_date = bool(
                    entity_extractor.parse_natural_date(message_text.lower())
                    or re.search(r"\b\d{4}-\d{2}-\d{2}\b", message_text)
                    or re.search(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b", message_text)
                )
                if not user_explicitly_mentioned_date:
                    print(f"[DATE_GUARD] Preserving confirmed date={existing_confirmed_date}, "
                          f"ignoring secondary extraction date={date_candidate}")
                    date_candidate = None

            if not date_candidate and (state.get("previous_question") in ["avail_ask_date", "DATE_REQUIRED"] or state.get("conversation_state") == "DATE_REQUIRED"):
                if not any(g in message_text.lower() for g in ["male", "female"]) and not re.search(r"\b(fever|cough|pain|fall|rash|loss)\b", message_text.lower()):
                    date_candidate = message_text.strip()

            if date_candidate:
                is_valid, norm_date, date_err = date_normalizer.validate_appointment_date(date_candidate)
                if not is_valid and date_err and "already passed" in date_err:
                    print(f"[DATE_VALIDATION]\nToday: {date_normalizer.get_current_kolkata_date()}\nRequested: {norm_date or date_candidate}\nStatus: REJECTED_PAST_DATE")
                    state["entities"]["appointment_date"] = None
                    response_text = date_err
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }
                elif is_valid and norm_date:
                    print(f"[DATE_VALIDATION]\nToday: {date_normalizer.get_current_kolkata_date()}\nRequested: {norm_date}\nStatus: PASSED_FUTURE_DATE")
                    state["entities"]["appointment_date"] = norm_date

            # Time parsing (Rule extractor + LLM)
            user_explicitly_mentioned_time = bool(
                re.search(r"\b(1[0-2]|0?[1-9])(?::[0-5]\d)?\s*(?:am|pm)\b", message_text.lower())
                or re.search(r"\b([01]?\d|2[0-3]):[0-5]\d\b", message_text)
                or re.search(r"\b(morning|afternoon|evening|night|noon|midnight)\b", message_text.lower())
                or re.search(r"\bat\s+(1[0-2]|0?[1-9])\b", message_text.lower())
            )
            parsed_time = entity_extractor.parse_natural_time(message_text.lower()) if user_explicitly_mentioned_time else None
            if parsed_time:
                state["entities"]["appointment_time"] = parsed_time
            elif user_explicitly_mentioned_time and llm_info.get("appointment_time"):
                state["entities"]["appointment_time"] = llm_info["appointment_time"]
            elif not user_explicitly_mentioned_time and not (btn_id and btn_id.startswith("btn_slot_")):
                if not state.get("confirmation_pending") and state.get("conversation_state") != "CONFIRMATION_REQUIRED":
                    state["entities"]["appointment_time"] = None
            print(f"[DATE_STATE_DEBUG] After time parsing: doctor_id={state['entities'].get('doctor_id')}, "
                  f"appointment_date={state['entities'].get('appointment_date')}, "
                  f"appointment_time={state['entities'].get('appointment_time')}, "
                  f"stage={state.get('conversation_state')}")

            # Immediate validation of appointment_time against doctor's available slots (Fix 2)
            c_doc_id = state["entities"].get("doctor_id")
            c_appt_date = state["entities"].get("appointment_date")
            c_appt_time = state["entities"].get("appointment_time")
            if c_doc_id and c_appt_date and c_appt_time:
                res_slots = tool_registry.tool_get_available_slots(conversation_code, c_doc_id, c_appt_date)
                avail_slots = res_slots.get("slots", []) if res_slots.get("success") else []
                if c_appt_time not in avail_slots:
                    doc_info = resolve_doctor_details(c_doc_id)
                    state["entities"]["appointment_time"] = None
                    if avail_slots:
                        res_p = build_verified_slot_selection_response(conversation_code, state, c_doc_id, doc_info, c_appt_date, avail_slots, current_lang=current_lang, intent=intent)
                        res_p["response"] = f"*{doc_info['name']}* is not available at *{format_time_12h(c_appt_time)}* on *{c_appt_date}*.\n\n" + res_p["response"]
                        return res_p
                    else:
                        return build_verified_date_selection_response(conversation_code, state, c_doc_id, doc_info, failed_date=c_appt_date, current_lang=current_lang, intent=intent)
            
            # Sanitize and preserve reason entity
            curr_reason = state["entities"].get("reason")
            is_doc_or_dept = any(kw in (message_text or "").lower() for kw in ["dr.", "dr ", "doctor", "pediatrics", "cardiology", "dermatology", "orthopedics", "general medicine", "neurology"])
            is_demographic = any(kw in (message_text or "").lower() for kw in ["male", "female", "years", "old", "dob", "born"])
            if not curr_reason and not is_demographic and not is_doc_or_dept:
                med_reason_val = llm_route.get("medical_reason") or (extracted.get("symptoms")[0] if extracted.get("symptoms") else None)
                if med_reason_val:
                    state["entities"]["reason"] = med_reason_val
                else:
                    short_reason = reason_for_visit.clean_reason_for_visit(message_text)
                    if short_reason:
                        state["entities"]["reason"] = short_reason

            pat_id = state["patient_id"]
            doc_id = state["entities"]["doctor_id"]
            dept_id = state["entities"]["department_id"]
            appt_date = state["entities"]["appointment_date"]
            appt_time = state["entities"]["appointment_time"]
            reason = state.setdefault("entities", {}).get("reason") or "General Consultation"
            state["entities"]["reason"] = reason

            if doc_id and not dept_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("SELECT department_id FROM doctors WHERE id = %s;", (doc_id,))
                    row = cur.fetchone()
                    if row:
                        dept_id = row[0]
                        state["entities"]["department_id"] = dept_id
                finally:
                    cur.close()
                    conn.close()

            # --- Stage 1: Doctor Selection Required ---
            if dept_id and not doc_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                docs = []
                dept_name = None
                try:
                    cur.execute("SELECT department_name FROM departments WHERE id = %s AND status = 'ACTIVE';", (dept_id,))
                    d_row = cur.fetchone()
                    if d_row and d_row[0]:
                        dept_name = d_row[0]
                        state["department_name"] = dept_name

                    if not dept_name:
                        dept_name = state.get("department_name") or "Department"

                    print(f"[DATABASE_LOOKUP] Querying active doctors for department_id={dept_id}")
                    cur.execute("SELECT id, display_name, specialization FROM doctors WHERE department_id = %s AND status = 'ACTIVE' ORDER BY id;", (dept_id,))
                    docs = cur.fetchall()
                finally:
                    cur.close()
                    conn.close()

                if not docs:
                    response_text = f"I can help you with {dept_name}. There are currently no active doctors available in {dept_name}."
                    state_manager.save_conversation_state(conversation_code, state)
                    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                    return {
                        "response": response_text,
                        "intent": "BOOK_APPOINTMENT",
                        "language": current_lang,
                        "interactive_buttons": []
                    }

                spec_singular, spec_plural = get_specialist_titles(dept_name)
                target_date = state["entities"].get("appointment_date")
                doctor_listings = []
                buttons = []
                for d_id, d_name, d_spec in docs:
                    d_name_clean = d_name.replace("Dr. Dr.", "Dr.").strip() if d_name else "Doctor"
                    if target_date:
                        res_slots = tool_registry.tool_get_available_slots(conversation_code, d_id, target_date)
                        slots = res_slots.get("slots", []) if res_slots.get("success") else []
                        slots_str = ", ".join([format_time_12h(s) for s in slots[:4]]) if slots else "No remaining slots"
                        doctor_listings.append(f"• *{d_name_clean}* (Available slots on {target_date}:\n  {slots_str})")
                    else:
                        info = get_doctor_working_info_and_next_slots(d_id, llm_intent_router._get_ist_date_str())
                        doctor_listings.append(f"• *{d_name_clean}* ({info['working_days_str']})")
                    buttons.append({"id": f"btn_doc_{d_id}", "title": d_name_clean[:24]})

                doc_text_block = "\n".join(doctor_listings)
                reason_val = state["entities"].get("reason") or message_text.strip()

                response_text = (
                    f"For *{reason_val.capitalize()}*, you should consult our *\"{dept_name}\"* department.\n\n"
                    f"Here are the available {spec_plural}:\n"
                    f"{doc_text_block}\n\n"
                    f"Which doctor would you like to consult?"
                )
                state["conversation_state"] = "DOCTOR_SELECTION_REQUIRED"
                state["interactive_buttons"] = buttons[:3]
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                print(f"[DOCTOR_SELECTION] Doctor selection prompt sent for department {dept_name}. State: DOCTOR_SELECTION_REQUIRED")
                return {
                    "response": response_text,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": state["interactive_buttons"]
                }

            # --- Stage 2: Doctor Selected (Show Doctor Details & Available Slots) ---
            if doc_id and not appt_date:
                doc_info = resolve_doctor_details(doc_id)
                # FIX: Instead of silently defaulting to "tomorrow", show verified available dates
                # This prevents arbitrary date assignment when the upstream bug cleared a confirmed date
                print(f"[DATE_STATE_DEBUG] Stage 2: doc_id={doc_id}, no appt_date — showing verified available dates")
                return build_verified_date_selection_response(conversation_code, state, doc_id, doc_info, current_lang=current_lang, intent=intent)

            # --- Stage 3: Preferred Time Required ---
            if doc_id and appt_date and not appt_time:
                doc_info = resolve_doctor_details(doc_id)
                res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                available_slots = res_slots.get("slots", []) if res_slots.get("success") else []

                if available_slots:
                    return build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, available_slots, current_lang=current_lang, intent=intent)
                else:
                    return build_verified_date_selection_response(conversation_code, state, doc_id, doc_info, failed_date=appt_date, current_lang=current_lang, intent=intent)

            else:
                # Hard business validation: Never allow confirmation unless appt_time is explicitly set!
                if not appt_time:
                    doc_info = resolve_doctor_details(doc_id)
                    res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                    available_slots = res_slots.get("slots", []) if res_slots.get("success") else []
                    if available_slots:
                        return build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, available_slots, current_lang=current_lang, intent=intent)
                    else:
                        return build_verified_date_selection_response(conversation_code, state, doc_id, doc_info, failed_date=appt_date, current_lang=current_lang, intent=intent)
                # All required fields present -> check real DB slot availability
                tool_called = "get_available_slots"
                res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                doc_info = resolve_doctor_details(doc_id)

                available_slots = res_slots.get("slots", []) if res_slots.get("success") else []
                if appt_time in available_slots:
                    state["confirmation_pending"] = True
                    pat_id = state.get("dependent_patient_id") or state.get("patient_id")
                    pat_name = state["entities"].get("patient_name_override") or state.get("dependent_name")
                    db_dob = None
                    db_gender = None
                    db_pat_code = state.get("dependent_patient_code") or state.get("patient_code")
                    if pat_id:
                        conn = db_config.get_db_connection()
                        cur = conn.cursor()
                        try:
                            cur.execute("SELECT first_name, last_name, date_of_birth, gender, patient_code FROM patients WHERE id = %s;", (pat_id,))
                            p_row = cur.fetchone()
                            if p_row:
                                if not pat_name:
                                    pat_name = f"{p_row[0]} {p_row[1] or ''}".strip()
                                db_dob = p_row[2]
                                db_gender = p_row[3]
                                if len(p_row) > 4 and p_row[4]:
                                    db_pat_code = p_row[4]
                        finally:
                            cur.close()
                            conn.close()

                    pat_code_val = db_pat_code or state.get("patient_code") or ""
                    pat_code_line = f"Patient ID: {pat_code_val}\n" if pat_code_val else ""
                    pat_dob_raw = state["entities"].get("patient_dob") or state.get("dependent_dob") or state.get("registration_fields", {}).get("date_of_birth") or db_dob
                    pat_dob_val = format_safe_dob(pat_dob_raw)
                    pat_gender_raw = state["entities"].get("gender") or state.get("dependent_gender") or state.get("registration_fields", {}).get("gender") or db_gender
                    pat_gender_val = format_safe_gender(pat_gender_raw)

                    rel_val_card = state.get("patient_relationship") or state.get("entities", {}).get("relationship")
                    rel_line = f"Relationship: {str(rel_val_card).capitalize()}\n" if (rel_val_card and state.get("appointment_for") != "SELF") else ""

                    card_details = {
                        "patient_name": pat_name,
                        "patient_code": pat_code_val,
                        "dob": pat_dob_val,
                        "gender": pat_gender_val,
                        "reason": reason,
                        "department": doc_info["department"],
                        "doctor": doc_info["name"],
                        "date": appt_date,
                        "time": format_time_12h(appt_time)
                    }
                    response_text = language_service.format_appointment_confirmation_card(card_details, current_lang)
                    state["interactive_buttons"] = [
                        language_service.get_translated_button("btn_confirm_appt", current_lang),
                        language_service.get_translated_button("btn_change_appt", current_lang),
                        language_service.get_translated_button("btn_cancel_appt", current_lang)
                    ]
                else:
                    state["entities"]["appointment_time"] = None
                    state["confirmation_pending"] = False
                    if available_slots:
                        res_p = build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, available_slots, current_lang=current_lang, intent=intent)
                        res_p["response"] = f"*{doc_info['name']}* is not available at *{format_time_12h(appt_time)}* on *{appt_date}*. That slot is already booked.\n\n" + res_p["response"]
                        return res_p
                    else:
                        info = get_doctor_working_info_and_next_slots(doc_id, appt_date)
                        state["entities"]["appointment_date"] = None
                        if info.get("next_date"):
                            state["entities"]["appointment_date"] = info["next_date"]
                            return build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, info["next_date"], info["next_slots"], details_header=f"*{doc_info['name']}* is not scheduled to work on *{appt_date}* ({info['day_name']}).\n🏥 Working days: *{info['working_days_str']}*.", current_lang=current_lang, intent=intent)
                        else:
                            return build_verified_date_selection_response(conversation_code, state, doc_id, doc_info, failed_date=appt_date, current_lang=current_lang, intent=intent)

    elif intent == "DEPENDENT_PATIENT":
        """
        DEPENDENT_PATIENT flow:
        Turn 1: Patient says 'book for my son'
        Turn 2 (if needed): Collect dependent's name, DOB, gender, symptoms
        Turn 3: Create child patient record → proceed to BOOK_APPOINTMENT
        """
        state["interactive_buttons"] = []
        msg_raw = message_text.strip()

        # Extract relationship from message
        rel_info = entity_extractor.extract_relationship(message_text)
        if rel_info.get("relationship"):
            state["patient_relationship"] = rel_info["relationship"]
            state["appointment_for"] = rel_info["appointment_for"]

        dep_stage = state.get("dependent_collection_stage")
        rel = state.get("patient_relationship") or "family member"

        # Also extract any symptom from the current message
        symptom_dept_name = entity_extractor.map_symptom_to_department_name(message_text)
        if symptom_dept_name:
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT id FROM departments WHERE department_name ILIKE %s AND status='ACTIVE';", (symptom_dept_name,))
                d_row = cur.fetchone()
                if d_row:
                    state["entities"]["department_id"] = d_row[0]
                    dep_reason = resolve_reason_for_visit(llm_route, msg_raw)
                    if dep_reason:
                        state["entities"]["reason"] = dep_reason
            finally:
                cur.close()
                conn.close()

        if dep_stage is None:
            # Turn 1: We just detected DEPENDENT_PATIENT. Ask for their name.
            rel_label = rel.lower() if rel else "family member"
            state["dependent_collection_stage"] = "AWAITING_NAME"
            response_text = (
                f"Sure! I'll help you book an appointment for your {rel_label}. 😊\n\n"
                f"Please share your {rel_label}'s details in one message:\n"
                f"• Full Name\n"
                f"• Date of Birth (e.g., 12/05/2010)\n"
                f"• Gender (Male / Female)\n"
                f"• Main symptoms or reason for visit\n\n"
                f"Example: Ravi Kumar, 12/05/2010, Male, fever and cough"
            )

        elif dep_stage == "AWAITING_NAME":
            # Turn 2: Parse provided fields
            llm_dep = llm_service.extract_structured_info(message_text, state, current_lang)

            actual_name = llm_dep.get("first_name") or llm_dep.get("patient_name")
            dob = llm_dep.get("date_of_birth")
            gender = llm_dep.get("gender")
            symptom_text = msg_raw

            # Try comma-separated fallback extraction
            if not actual_name:
                parts = [p.strip() for p in re.split(r"[,;]+", msg_raw) if p.strip()]
                if parts:
                    actual_name = parts[0]
                if len(parts) > 1:
                    dob = dob or parts[1]
                if len(parts) > 2:
                    gender_raw = parts[2].lower()
                    if "male" in gender_raw or "boy" in gender_raw or "man" in gender_raw:
                        gender = "Male"
                    elif "female" in gender_raw or "girl" in gender_raw or "woman" in gender_raw:
                        gender = "Female"
                if len(parts) > 3:
                    symptom_text = parts[3]

            # Normalize DOB
            if dob:
                norm_dob, _, _ = date_normalizer.parse_and_normalize_date(dob)
                dob = norm_dob or dob

            state["actual_patient_name"] = actual_name
            state["entities"]["date_of_birth"] = dob
            state["entities"]["gender"] = gender

            # Map symptom → department
            dep_symptom_dept = entity_extractor.map_symptom_to_department_name(symptom_text)
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT id FROM departments WHERE department_name ILIKE %s AND status='ACTIVE';", (dep_symptom_dept,))
                d_row = cur.fetchone()
                if d_row:
                    state["entities"]["department_id"] = d_row[0]
                    dep_reason = resolve_reason_for_visit(llm_route, symptom_text)
                    if dep_reason:
                        state["entities"]["reason"] = dep_reason
            finally:
                cur.close()
                conn.close()

            if not actual_name:
                # Still missing name — ask again
                response_text = (
                    f"I couldn't catch the name. Could you please share your {rel.lower()}'s full name?\n\n"
                    f"(Example: Ravi Kumar, 12/05/2010, Male, fever)"
                )
            else:
                # Sufficient info — create or look up dependent patient
                parent_id = state.get("patient_id")
                if parent_id:
                    dep_patient_id = resolve_or_create_child_patient(
                        parent_patient_id=parent_id,
                        child_name=actual_name,
                        dob_str=dob,
                        gender=gender,
                        relationship=state.get("patient_relationship") or "CHILD"
                    )
                    state["actual_patient_id"] = dep_patient_id
                    state["entities"]["appointment_for"] = state.get("appointment_for", "CHILD")
                    state["entities"]["patient_name_override"] = actual_name

                    # Now switch to BOOK_APPOINTMENT flow
                    state["dependent_collection_stage"] = None
                    state["intent"] = "BOOK_APPOINTMENT"
                    dept_id_now = state["entities"].get("department_id")
                    spec_label = "doctor"
                    if dept_id_now:
                        conn = db_config.get_db_connection()
                        cur = conn.cursor()
                        try:
                            cur.execute("SELECT department_name FROM departments WHERE id=%s AND status='ACTIVE';", (dept_id_now,))
                            dn = cur.fetchone()
                            if dn:
                                spec_label = entity_extractor.map_symptom_to_department_name(symptom_text)
                                sing, _ = get_specialist_titles(dn[0])
                                spec_label = sing
                        finally:
                            cur.close()
                            conn.close()

                    response_text = (
                        f"Got it! I'll book an appointment for *{actual_name}* (your {rel.lower()}).\n\n"
                        f"Condition/Reason: {symptom_text.capitalize()}\n\n"
                        f"What date and time would you prefer? \n"
                        f"(Example: tomorrow 10 AM, or Monday 3 PM)"
                    )
                    state["booking_stage"] = None
                else:
                    # Parent not registered — ask to register first
                    response_text = (
                        "To book an appointment for your family member, I need your own patient profile first.\n\n"
                        "Are you registered with us?"
                    )
                    state["interactive_buttons"] = [
                        {"id": "btn_first_time", "title": "Register Now"},
                        {"id": "btn_existing", "title": "Existing Patient"}
                    ]

    elif intent == "THANK_YOU":
        state["interactive_buttons"] = language_service.get_main_menu_buttons(current_lang)
        response_text = (
            "You're very welcome! 😊\n\n"
            "Is there anything else I can help you with today?"
        )
        state["intent"] = "GREETING"

    elif intent == "GOODBYE":
        pat_id = state.get("selected_patient_id") or state.get("patient_id")
        pat_name = state.get("patient_name") or state.get("full_name") or state.get("dependent_name")
        if pat_id:
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT first_name FROM patients WHERE id = %s;", (pat_id,))
                r_row = cur.fetchone()
                if r_row and r_row[0]:
                    pat_name = r_row[0]
            finally:
                cur.close()
                conn.close()

        pat_name = language_service.sanitize_patient_name(pat_name)
        response_text = language_service.get_farewell_response(current_lang, pat_name)
        state["interactive_buttons"] = []
        state["conversation_state"] = None
        state["previous_question"] = None
        state["intent"] = "GOODBYE"

    elif intent == "APPOINTMENT_CONFIRMATION":
        # Treat as BOOK_APPOINTMENT confirmation
        state["intent"] = "BOOK_APPOINTMENT"
        # Re-route as confirmation
        if state.get("confirmation_pending"):
            return process_agent_message(conversation_code, patient_code, "confirm", language_override)
        else:
            response_text = "I don't have a pending appointment to confirm. Would you like to book one?"
            state["interactive_buttons"] = [{"id": "btn_book_appt", "title": "Book Appointment"}]

    elif intent == "SYMPTOM_GUIDANCE":
        # Use the canonical map_symptom_to_department_name for consistent routing
        resolved_dept = entity_extractor.map_symptom_to_department_name(message_text)

        conn = db_config.get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT id FROM departments WHERE department_name ILIKE %s AND status = 'ACTIVE';", (resolved_dept,))
        row = cur.fetchone()
        dept_id = row[0] if row else None
        cur.close()
        conn.close()

        response_text = language_service.translate_response("SYMPTOM_GUIDANCE", current_lang, dept=resolved_dept)
        state["previous_question"] = "would_you_like_to_check_available_doctors"

        if dept_id:
            state["entities"]["department_id"] = dept_id
        if state["entities"].get("reason") is None and not any(kw in message_text.lower() for kw in ["dr.", "dr ", "doctor", "pediatrics", "cardiology", "dermatology"]):
            short_reason = resolve_reason_for_visit(llm_route, message_text)
            if short_reason:
                state["entities"]["reason"] = short_reason


    elif intent == "DOCTOR_AVAILABILITY":
        state["interactive_buttons"] = []
        dept_id = state["entities"].get("department_id")
        doc_id = state["entities"].get("doctor_id")
        appt_date = state["entities"].get("appointment_date")

        # Fast path: doctor known, no date → show weekly working schedule
        if doc_id and not appt_date:
            response_text = format_doctor_working_schedule_response(doc_id)
            state["previous_question"] = "avail_ask_date"
            state["intent"] = "DOCTOR_AVAILABILITY"
            missing_info = []

        # Step 1: No department/doctor known yet — ask about symptom or department
        elif not dept_id and not doc_id:
            state["previous_question"] = "avail_ask_dept_or_symptom"
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT department_name FROM departments WHERE status='ACTIVE' AND department_name NOT LIKE 'DummyDept%%' ORDER BY id;")
                dept_names = [r[0] for r in cur.fetchall()]
            finally:
                cur.close()
                conn.close()
            dept_list = "  ·  ".join(dept_names)
            response_text = (
                "Sure! To find the right doctor, please tell me:\n\n"
                "*Which department* are you looking for, or *what symptoms/condition* do you have?\n\n"
                f"🏥 Departments: {dept_list}"
            )
            missing_info.append("department_or_symptom")

        # Step 2: Department/doctor known, but no date yet — ask for the date
        elif not appt_date:
            # Resolve dept from doc if only doc is known
            if doc_id and not dept_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("SELECT department_id FROM doctors WHERE id = %s;", (doc_id,))
                    row = cur.fetchone()
                    if row:
                        dept_id = row[0]
                        state["entities"]["department_id"] = dept_id
                finally:
                    cur.close()
                    conn.close()

            dept_label = ""
            if dept_id:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("SELECT department_name FROM departments WHERE id = %s AND status = 'ACTIVE';", (dept_id,))
                    row = cur.fetchone()
                    dept_label = f" ({row[0]})"
                finally:
                    cur.close()
                    conn.close()

            state["previous_question"] = "avail_ask_date"
            response_text = (
                f"Got it{dept_label}! 📅 Which date would you like to check availability for?\n\n"
                "You can say *today*, *tomorrow*, a *weekday* (e.g. Monday), or a specific date (e.g. 05 Sep)."
            )
            missing_info.append("appointment_date")

        # Step 3: Both department and date known — show available slots per doctor
        else:
            tool_called = "get_doctor_availability"
            response_text = format_doctor_availability_response(dept_id, appt_date, conversation_code)
            state["previous_question"] = None

    elif intent == "APPOINTMENT_STATUS":
        booking_id = state["entities"]["booking_id"]
        if not booking_id:
            response_text = language_service.translate_response("ASK_BOOKING_ID", current_lang)
            missing_info.append("booking_id")
        else:
            tool_called = "get_appointment_status"
            # Get status (verify patient lookup security restriction)
            res = tool_registry.tool_get_appointment_status(conversation_code, booking_id, state["patient_id"])
            if res["success"]:
                appt_data = res["data"]
                # Format time
                appt_time_str = appt_data["appointment_time"]
                response_text = language_service.translate_response(
                    "STATUS_RESPONSE", current_lang,
                    booking_id=booking_id,
                    doctor=appt_data["doctor_name"],
                    date=str(appt_data["appointment_date"]),
                    time=appt_time_str,
                    status=appt_data["status"]
                )
            else:
                if res.get("error_code") == "ACCESS_DENIED":
                    response_text = language_service.translate_response("ACCESS_DENIED", current_lang)
                else:
                    response_text = f"Could not find appointment with booking ID {booking_id}."

    elif intent == "BOOK_APPOINTMENT":
        pat_id = state["patient_id"]
        doc_id = state["entities"]["doctor_id"]
        dept_id = state["entities"]["department_id"]
        appt_date = state["entities"]["appointment_date"]
        appt_time = state["entities"]["appointment_time"]
        reason = state["entities"]["reason"] or "General Checkup"
        
        if not dept_id and not doc_id:
            response_text = language_service.translate_response("ASK_DEPT_OR_DOCTOR", current_lang)
            missing_info.append("department_or_doctor")
        elif not appt_date:
            response_text = language_service.translate_response("ASK_DATE", current_lang)
            missing_info.append("appointment_date")
        elif not appt_time:
            # Date is present but time is missing. Let's present available slots!
            if doc_id:
                tool_called = "get_available_slots"
                res = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                doc_info = resolve_doctor_details(doc_id)
                if res["success"] and res["slots"]:
                    return build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, res["slots"], current_lang=current_lang, intent="BOOK_APPOINTMENT")
                else:
                    response_text = language_service.translate_response(
                        "NO_SLOTS", current_lang,
                        date=appt_date,
                        doctor=doc_info["name"]
                    )
            else:
                response_text = "Please select a doctor to see available time slots."
                missing_info.append("doctor")
            missing_info.append("appointment_time")
        elif not pat_id:
            if re.search(r"\b(p\d+)\b", message_text.lower()):
                response_text = language_service.translate_response("PATIENT_NOT_FOUND", current_lang)
            else:
                response_text = language_service.translate_response("ASK_PATIENT_CODE", current_lang)
            missing_info.append("patient_id")
        else:
            # We have all slots. Verify payment status before booking!
            state["payment_status"] = None
            if True:
                doc_info = resolve_doctor_details(doc_id) if doc_id else {"name": "Doctor", "department": "General Medicine", "consultation_fee": 800}
                fee_val = doc_info.get("consultation_fee") or 800
                fee_str = f"₹{fee_val:.0f}" if (isinstance(fee_val, float) and fee_val.is_integer()) or isinstance(fee_val, int) else f"₹{fee_val}"

                # Revalidate slot before asking for payment
                if doc_id and appt_date and appt_time:
                    res_slots = tool_registry.tool_get_available_slots(conversation_code, doc_id, appt_date)
                    avail = res_slots.get("slots", []) if res_slots.get("success") else []
                    if appt_time not in avail:
                        state["entities"]["appointment_time"] = None
                        state["confirmation_pending"] = False
                        if avail:
                            res_p = build_verified_slot_selection_response(conversation_code, state, doc_id, doc_info, appt_date, avail, current_lang=current_lang, intent=intent)
                            res_p["response"] = f"Sorry, *{format_time_12h(appt_time)}* is no longer available on *{appt_date}*.\n\n" + res_p["response"]
                            return res_p
                        else:
                            return build_verified_date_selection_response(conversation_code, state, doc_id, doc_info, failed_date=appt_date, current_lang=current_lang, intent=intent)

                # Create PENDING payment entry in PostgreSQL payments table
                pay_ref = f"PAY{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(1000, 9999)}"
                pay_db_id = None
                if pat_id:
                    conn = db_config.get_db_connection()
                    cur = conn.cursor()
                    try:
                        cur.execute("""
                            INSERT INTO payments (payment_reference, patient_id, bill_id, amount, currency, payment_method, payment_status, payment_date, payer_type, created_at, updated_at)
                            VALUES (%s, %s, NULL, %s, 'INR', 'GPAY', 'PENDING', CURRENT_TIMESTAMP, 'PATIENT', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                            RETURNING id;
                        """, (pay_ref, pat_id, fee_val))
                        pay_db_id = cur.fetchone()[0]
                        conn.commit()
                    except Exception as e:
                        print(f"[PAYMENT_DB_ERR] Error creating pending payment: {e}")
                        conn.rollback()
                    finally:
                        cur.close()
                        conn.close()

                state["payment_id"] = pay_db_id
                state["payment_reference"] = pay_ref
                state["payment_amount"] = fee_val
                state["conversation_state"] = "PAYMENT_METHOD_REQUIRED"
                state["confirmation_pending"] = False

                pay_method_buttons = [
                    language_service.get_translated_button("btn_pay_gpay", current_lang),
                    language_service.get_translated_button("btn_pay_phonepe", current_lang),
                    language_service.get_translated_button("btn_pay_paytm", current_lang),
                    language_service.get_translated_button("btn_pay_upi", current_lang),
                    language_service.get_translated_button("btn_pay_netbanking", current_lang),
                    language_service.get_translated_button("btn_pay_desk", current_lang)
                ]
                payment_details = {
                    "doctor": doc_info["name"],
                    "department": doc_info["department"],
                    "date": appt_date,
                    "time": format_time_12h(appt_time),
                    "amount": fee_val
                }
                response_text = language_service.format_payment_request_card(payment_details, current_lang)
                state["interactive_buttons"] = pay_method_buttons
                state_manager.save_conversation_state(conversation_code, state)
                log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                return {
                    "response": response_text,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": pay_method_buttons
                }

            if not doc_id:
                response_text = "Doctor selection is required before completing the booking."
                return {
                    "response": response_text,
                    "intent": "BOOK_APPOINTMENT",
                    "language": current_lang,
                    "interactive_buttons": []
                }
                
            tool_called = "book_appointment"
            res = tool_registry.tool_book_appointment(
                conversation_code=conversation_code,
                patient_id=pat_id,
                doctor_id=doc_id,
                department_id=dept_id,
                date_str=appt_date,
                time_str=appt_time,
                reason=reason,
                user_id=None # Patient booked themselves
            )
            if res["success"]:
                doc_details = resolve_doctor_details(doc_id)
                booking_id_code = res["data"].get("booking_id", "APT000")
                log_agent_action(conversation_code, "APPOINTMENT_CONFIRMED", {"booking_id": booking_id_code, "doctor_id": doc_id, "date": appt_date, "time": appt_time})
                response_text = (
                    f"🎉 Appointment Confirmed!\n\n"
                    f"Booking ID: {booking_id_code}\n"
                    f"Doctor: {doc_details['name']}\n"
                    f"Department: {doc_details['department']}\n"
                    f"Date: {appt_date}\n"
                    f"Time: {appt_time}\n\n"
                    f"Please arrive 10–15 minutes before your appointment.\n\n"
                    f"Thank you for choosing Hospital. 🙏"
                )
                state["interactive_buttons"] = []
                # Clear state slots to allow clean future workflows
                state["entities"] = {
                    "patient_id": None,
                    "doctor_id": None,
                    "department_id": None,
                    "appointment_date": None,
                    "appointment_time": None,
                    "booking_id": None,
                    "reason": None
                }
                state["confirmation_pending"] = False
                state["intent"] = "POST_BOOKING"
            else:
                if res.get("error_code") == "APPOINTMENT_SLOT_UNAVAILABLE":
                    response_text = f"I'm sorry, {appt_time} is not available for {resolve_doctor_details(doc_id)['name']} on {appt_date}. Please select another time slot."
                else:
                    response_text = f"Booking failed: {res.get('error', 'Unknown error')}"

    elif intent == "CANCEL_APPOINTMENT":
        booking_id = state["entities"]["booking_id"]
        reason = state["entities"]["reason"]
        
        if not booking_id:
            # Look up active booking for this patient automatically
            if state.get("patient_id"):
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("""
                        SELECT booking_id, doctor_id, appointment_date, appointment_time
                        FROM appointments
                        WHERE patient_id = %s AND status IN ('CONFIRMED', 'PENDING', 'SCHEDULED')
                        ORDER BY appointment_date ASC LIMIT 1;
                    """, (state["patient_id"],))
                    b_row = cur.fetchone()
                    if b_row:
                        booking_id = b_row[0]
                        state["entities"]["booking_id"] = booking_id
                        doc_n = resolve_doctor_details(b_row[1])["name"]
                        response_text = (
                            f"I found your upcoming appointment:\n\n"
                            f"{booking_id}\n"
                            f"{doc_n}\n"
                            f"{b_row[2]} at {b_row[3]}\n\n"
                            f"Would you like to cancel this appointment?"
                        )
                        state["interactive_buttons"] = [
                            {"id": "btn_confirm_cancel", "title": "Cancel Appointment"},
                            {"id": "btn_keep_appt", "title": "Keep Appointment"}
                        ]
                        state_manager.save_conversation_state(conversation_code, state)
                        log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
                        return {
                            "success": True,
                            "conversation_id": conversation_code,
                            "language": current_lang,
                            "intent": intent,
                            "response": response_text,
                            "missing_information": [],
                            "tool_called": None,
                            "interactive_buttons": state["interactive_buttons"]
                        }
                finally:
                    cur.close()
                    conn.close()

            response_text = "Please enter your Booking ID (e.g. APT86554) to cancel your appointment:"
            missing_info.append("booking_id")
            state["pending_stage"] = "AWAITING_BOOKING_ID"
            state["previous_question"] = "AWAITING_BOOKING_ID"
        elif not sender_owns_booking(conversation_code, state, booking_id):
            response_text = reject_unowned_booking(state, booking_id, current_lang)
        elif not reason and not any(w in message_text.lower() for w in ["confirm", "cancel appointment", "btn_confirm_cancel"]):
            response_text = f"Please provide the reason for cancelling appointment {booking_id}:"
            missing_info.append("reason")
            state["pending_stage"] = "AWAITING_CANCEL_REASON"
            state["previous_question"] = "AWAITING_CANCEL_REASON"
        else:
            cancel_reason = reason or "Patient requested cancellation via WhatsApp"
            tool_called = "cancel_appointment"
            res = tool_registry.tool_cancel_appointment(
                conversation_code=conversation_code,
                booking_id=booking_id,
                reason=cancel_reason,
                user_id=None
            )
            if res["success"]:
                log_agent_action(conversation_code, "APPOINTMENT_CANCELLED", {"booking_id": booking_id, "reason": cancel_reason})
                response_text = f"Your appointment {booking_id} has been cancelled successfully.\n\nWould you like to book another appointment?"
                state["interactive_buttons"] = language_service.get_main_menu_buttons(current_lang)
                state["entities"] = {
                    "patient_id": None,
                    "doctor_id": None,
                    "department_id": None,
                    "appointment_date": None,
                    "appointment_time": None,
                    "booking_id": None,
                    "reason": None
                }
                state["intent"] = "GREETING"
            else:
                response_text = f"Cancellation failed: {res.get('error', 'Appointment not found')}"
                # Reset cancel state so subsequent messages don't retry the same failed cancellation
                state["entities"]["booking_id"] = None
                state["entities"]["reason"] = None
                state["pending_stage"] = None
                state["previous_question"] = None
                state["booking_stage"] = None
                state["conversation_state"] = None
                state["intent"] = "GREETING"
                state["interactive_buttons"] = language_service.get_main_menu_buttons(current_lang)

    elif intent == "RESCHEDULE_APPOINTMENT":
        booking_id = state["entities"]["booking_id"]
        new_date = state["entities"]["appointment_date"]
        new_time = state["entities"]["appointment_time"]
        reason = state["entities"]["reason"] or "Rescheduled via WhatsApp"
        
        if not booking_id:
            # Auto-lookup active appointment
            if state.get("patient_id"):
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("""
                        SELECT booking_id FROM appointments
                        WHERE patient_id = %s AND status IN ('CONFIRMED', 'PENDING', 'SCHEDULED')
                        ORDER BY appointment_date ASC LIMIT 1;
                    """, (state["patient_id"],))
                    r = cur.fetchone()
                    if r:
                        booking_id = r[0]
                        state["entities"]["booking_id"] = booking_id
                finally:
                    cur.close()
                    conn.close()

        if not booking_id:
            response_text = "Please provide your Booking ID (e.g. APT86554) to reschedule:"
            missing_info.append("booking_id")
        elif not sender_owns_booking(conversation_code, state, booking_id):
            response_text = reject_unowned_booking(state, booking_id, current_lang)
        elif not new_date:
            response_text = f"Please provide your preferred new date to reschedule appointment {booking_id} (e.g. next Monday, 2026-09-10):"
            missing_info.append("appointment_date")
        elif not new_time:
            # Query doctor slots for new date
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            doc_id = None
            try:
                cur.execute("SELECT doctor_id FROM appointments WHERE booking_id = %s;", (booking_id,))
                r = cur.fetchone()
                if r:
                    doc_id = r[0]
            finally:
                cur.close()
                conn.close()

            if doc_id:
                tool_called = "get_available_slots"
                res = tool_registry.tool_get_available_slots(conversation_code, doc_id, new_date)
                doc_name = resolve_doctor_details(doc_id)["name"]
                if res["success"] and res["slots"]:
                    formatted_slots = "\n• " + "\n• ".join(res["slots"])
                    response_text = f"Available slots for {doc_name} on {new_date}:\n{formatted_slots}\n\nPlease select your preferred time."
                else:
                    response_text = f"No available slots for {doc_name} on {new_date}. Please select another date."
            else:
                response_text = f"Please select your preferred time for {new_date} (e.g. 10:30 AM):"
            missing_info.append("appointment_time")
        else:
            tool_called = "reschedule_appointment"
            res = tool_registry.tool_reschedule_appointment(
                conversation_code=conversation_code,
                booking_id=booking_id,
                new_date_str=new_date,
                new_time_str=new_time,
                reason=reason,
                user_id=None
            )
            if res["success"]:
                log_agent_action(conversation_code, "APPOINTMENT_RESCHEDULED", {"booking_id": booking_id, "new_date": new_date, "new_time": new_time})
                response_text = f"Your appointment {booking_id} has been rescheduled successfully to {new_date} at {new_time}. 🎉"
                state["entities"] = {
                    "patient_id": None,
                    "doctor_id": None,
                    "department_id": None,
                    "appointment_date": None,
                    "appointment_time": None,
                    "booking_id": None,
                    "reason": None
                }
                state["intent"] = "GREETING"
            else:
                err_msg = res.get("error", "")
                response_text = f"Rescheduling failed: {err_msg}. Please select another date or time."
                state["entities"]["appointment_time"] = None
                    
    elif intent == "HOSPITAL_INFORMATION":
        # Use knowledge retrieval (RAG) to answer hospital information questions
        tool_called = "search_knowledge"
        try:
            kb_result = knowledge_service.answer_knowledge_question(
                query=message_text,
                language=current_lang,
                top_k=3
            )
            if kb_result["found"]:
                response_text = kb_result["response"]
                # Store source context in state for audit traceability
                state["knowledge_context"] = kb_result.get("source_context", [])
            else:
                response_text = knowledge_service.NO_KNOWLEDGE_RESPONSE
                state["knowledge_context"] = []
        except Exception as e:
            print(f"[Agent] HOSPITAL_INFORMATION knowledge retrieval error: {e}")
            response_text = knowledge_service.NO_KNOWLEDGE_RESPONSE
            state["knowledge_context"] = []

    elif intent == "PATIENT_REPORTS":
        return process_agent_message(conversation_code, patient_code, "btn_my_reports", current_lang, "btn_my_reports")

    elif intent in ("BILLING_AND_PAYMENTS", "BILLING", "PAYMENT"):
        return process_agent_message(conversation_code, patient_code, "btn_cat_billing", current_lang, "btn_cat_billing")

    elif intent in ("PATIENT_DOCUMENTS", "DISCHARGE_SUMMARY"):
        return process_agent_message(conversation_code, patient_code, "btn_my_documents", current_lang, "btn_my_documents")

    elif intent == "PRE_ADMISSION":
        log_agent_action(conversation_code, "PRE_ADMISSION_REQUESTED")
        msg_lower = message_text.lower().strip()

        conn = db_config.get_db_connection()
        cur = conn.cursor()
        pa_record = None
        target_patient_id = state.get("patient_id")
        wa_number = None

        try:
            cur.execute("SELECT patient_id, whatsapp_number FROM conversations WHERE conversation_code = %s;", (conversation_code,))
            c_row = cur.fetchone()
            if c_row:
                if not target_patient_id and c_row[0]:
                    target_patient_id = c_row[0]
                wa_number = c_row[1]

            if not target_patient_id and wa_number:
                cur.execute("SELECT id FROM patients WHERE whatsapp_number = %s OR phone = %s ORDER BY id DESC LIMIT 1;", (wa_number, wa_number))
                p_row = cur.fetchone()
                if p_row:
                    target_patient_id = p_row[0]
                    state["patient_id"] = target_patient_id

            cur.execute("""
                SELECT pa.id, pa.pre_admission_code, pa.expected_admission_date, pa.expected_checkin_time,
                       pa.admission_type, pa.status, pa.pending_documents, pa.submitted_documents,
                       pa.instructions, pa.remarks, d.display_name as doctor_name, dept.department_name,
                       (p.first_name || ' ' || COALESCE(p.last_name, '')) as patient_name
                FROM pre_admissions pa
                JOIN patients p ON pa.patient_id = p.id
                JOIN doctors d ON pa.doctor_id = d.id
                JOIN departments dept ON pa.department_id = dept.id
                WHERE (pa.patient_id = %s OR (%s IS NOT NULL AND (p.phone = %s OR p.whatsapp_number = %s)))
                  AND pa.status NOT IN ('COMPLETED', 'CANCELLED')
                ORDER BY pa.id DESC LIMIT 1;
            """, (target_patient_id, wa_number, wa_number, wa_number))
            row = cur.fetchone()
            if row:
                pa_record = {
                    "id": row[0],
                    "code": row[1],
                    "date": str(row[2]),
                    "checkin": str(row[3]) if row[3] else None,
                    "type": row[4],
                    "status": row[5],
                    "pending_docs": row[6],
                    "submitted_docs": row[7],
                    "instructions": row[8],
                    "remarks": row[9],
                    "doctor": row[10],
                    "department": row[11],
                    "patient_name": row[12]
                }
        except Exception as query_err:
            print(f"[PRE_ADMISSION] Error retrieving pre-admission record: {query_err}")
        finally:
            cur.close()
            conn.close()

        # Check intent triggers (buttons or text phrases)
        is_yes = btn_id == "btn_confirm_admission" or any(w in msg_lower for w in ["yes", "confirm", "confirm admission", "i will come", "sure", "coming", "agreed", "btn_confirm"])
        is_no = btn_id == "btn_cancel_admission" or any(w in msg_lower for w in ["no", "cancel", "cancel admission", "cannot come", "not coming", "won't come", "btn_cancel"])
        is_insurance_escalation = btn_id == "btn_admission_help" or any(w in msg_lower for w in ["human", "agent", "receptionist", "speak to staff", "call me", "human help", "talk to staff", "escalate", "staff help"])
        is_doc_query = any(w in msg_lower for w in ["document", "bring", "require", "need", "id", "card", "proof", "what to bring"])

        raw_doc = pa_record.get('doctor', '') if pa_record else ''
        doc_disp = raw_doc if (raw_doc and raw_doc.startswith("Dr.")) else f"Dr. {raw_doc}"

        if is_yes:
            import preadmission_service
            if pa_record:
                preadmission_service.update_pre_admission_status(pa_record["id"], status="CONFIRMED")
                p_name_str = f" {pa_record['patient_name']}" if pa_record.get('patient_name') else ""
                response_text = (
                    f"✅ Thank you{p_name_str}! Your pre-admission registration (*{pa_record['code']}*) for *{pa_record['date']}* "
                    f"under {doc_disp} ({pa_record['department']}) has been *CONFIRMED*.\n\n"
                    f"📋 *Required Documents to Bring:*\n{pa_record['pending_docs'] or 'Government ID, Health Insurance Card, Doctor Referral Note'}\n\n"
                    f"📍 Please report to the Ground Floor Admission Desk by *{pa_record['checkin'] or '09:00 AM'}*."
                )
            else:
                response_text = (
                    "✅ Thank you! Your pre-admission confirmation has been recorded successfully.\n\n"
                    "Our Admission Desk team will verify your details and assist you upon arrival."
                )

        elif is_no:
            import preadmission_service
            if pa_record:
                preadmission_service.update_pre_admission_status(pa_record["id"], status="CANCELLED")
                response_text = (
                    f"❌ Your pre-admission record (*{pa_record['code']}*) has been *CANCELLED* as requested.\n\n"
                    f"If you need to reschedule your admission or consult with {doc_disp}, please let us know."
                )
            else:
                response_text = (
                    "❌ Your pre-admission cancellation request has been recorded.\n\n"
                    "If you need further assistance or wish to reschedule, please feel free to reach out to us."
                )

        elif is_insurance_escalation:
            # Create Escalation entry & set status to ESCALATED
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            esc_id = None
            try:
                cur.execute("""
                    INSERT INTO escalations (
                        patient_id, conversation_id, escalation_type, reason, status, created_at
                    ) VALUES (
                        %s, (SELECT id FROM conversations WHERE conversation_code = %s LIMIT 1),
                        'PRE_ADMISSION_ASSISTANCE', %s, 'OPEN', CURRENT_TIMESTAMP
                    ) RETURNING id;
                """, (state.get("patient_id"), conversation_code, f"Pre-Admission help request: {message_text[:100]}"))
                esc_id = cur.fetchone()[0]
                conn.commit()
            except Exception as esc_err:
                conn.rollback()
                print(f"[PRE_ADMISSION] Escalation logging error: {esc_err}")
            finally:
                cur.close()
                conn.close()

            if pa_record:
                import preadmission_service
                preadmission_service.update_pre_admission_status(pa_record["id"], status="ESCALATED", remarks=f"Escalated query: {message_text[:100]}")

            response_text = (
                "👩‍⚕️ I have escalated your request regarding insurance/admission assistance to our Admission Desk Coordinator.\n\n"
                "A hospital representative will call you directly to verify your details and assist you with the paperwork. 🙏"
            )

        elif pa_record and not is_doc_query:
            # Display current pre-admission record details
            pend_docs_fmt = pa_record['pending_docs'] or "Government ID, Insurance Card"
            response_text = (
                f"📋 *Your Pre-Admission Details:*\n\n"
                f"🆔 *Code:* {pa_record['code']}\n"
                f"📅 *Admission Date:* {pa_record['date']}\n"
                f"⏰ *Check-in Time:* {pa_record['checkin'] or '09:00 AM'}\n"
                f"🏥 *Department:* {pa_record['department']}\n"
                f"👨‍⚕️ *Doctor:* {doc_disp}\n"
                f"🛋️ *Type:* {pa_record['type']}\n"
                f"📊 *Status:* {pa_record['status']}\n\n"
                f"📝 *Instructions:* {pa_record['instructions'] or 'Fast 8 hours prior if instructed.'}\n"
                f"📄 *Pending Documents:* {pend_docs_fmt}\n\n"
                f"Reply *YES* to confirm your admission or *NO* to cancel."
            )

        else:
            # Fallback to RAG knowledge retrieval for admission document questions
            tool_called = "search_knowledge"
            try:
                cat_hint = "ADMISSION_DOCUMENTS" if is_doc_query else "PRE_ADMISSION"
                kb_result = knowledge_service.answer_knowledge_question(
                    query=message_text,
                    language=current_lang,
                    category_hint=cat_hint,
                    top_k=3
                )
                if kb_result["found"]:
                    response_text = kb_result["response"]
                    state["knowledge_context"] = kb_result.get("source_context", [])
                else:
                    response_text = (
                        "📋 *General Admission Preparation Guidelines:*\n\n"
                        "1. *Required Documents:* Government Photo ID (Aadhaar/Passport/DL), Health Insurance Card & pre-authorization form, Referral letter/Doctor notes.\n"
                        "2. *Personal Items:* Essential toiletries, comfortable clothing, regular prescription medications.\n"
                        "3. *Check-in:* Please report to the Ground Floor Admission Desk at your scheduled check-in time.\n\n"
                        "How else can I assist you with your admission?"
                    )
                    state["knowledge_context"] = []
            except Exception as e:
                print(f"[Agent] PRE_ADMISSION knowledge retrieval error: {e}")
                response_text = "Please bring your Photo ID and Insurance card to the Admission Desk upon arrival."
                state["knowledge_context"] = []

    elif intent == "POST_BOOKING":
        msg_clean = message_text.lower().strip()
        state["interactive_buttons"] = []
        if any(w in msg_clean for w in ["no", "thanks", "thank you", "bye", "btn_no_thanks"]):
            response_text = "You're very welcome! 😊\n\nThank you for choosing Hospital.\n\nHave a great day! 🙏"
            state["intent"] = "GREETING"
        elif any(w in msg_clean for w in ["hospital", "btn_hosp_info"]):
            state["intent"] = "HOSPITAL_INFORMATION"
            return process_agent_message(conversation_code, patient_code, "Tell me about Hospital")
        elif any(w in msg_clean for w in ["book", "appointment", "btn_book_another"]):
            state["intent"] = "BOOK_APPOINTMENT"
            return process_agent_message(conversation_code, patient_code, "Book Appointment")
        elif any(w in msg_clean for w in ["yes", "sure", "options", "help", "info"]):
            response_text = (
                "✅ Your appointment has been completed successfully.\n\n"
                "Thank you for using Hospital AI Patient Desk. 🙏\n\n"
                "Is there anything else you'd like to know about Hospital?"
            )
            state["interactive_buttons"] = [
                {"id": "btn_hosp_info", "title": "Hospital Information"},
                {"id": "btn_doctors", "title": "Doctors & Depts"},
                {"id": "btn_book_another", "title": "Book Appointment"},
                {"id": "btn_no_thanks", "title": "No, Thank You"}
            ]
        else:
            response_text = (
                "✅ Your appointment has been completed successfully.\n\n"
                "Thank you for using Hospital AI Patient Desk. 🙏\n\n"
                "Is there anything else you'd like to know about Hospital?"
            )
            state["interactive_buttons"] = [
                {"id": "btn_hosp_info", "title": "Hospital Information"},
                {"id": "btn_doctors", "title": "Doctors & Depts"},
                {"id": "btn_book_another", "title": "Book Appointment"},
                {"id": "btn_no_thanks", "title": "No, Thank You"}
            ]

    else:
        # ── Check for ambiguous symptom in UNKNOWN intent fallback ────────────
        msg_l_feat = message_text.lower().strip()
        specific_body_part_or_dept = any(b in msg_l_feat for b in [
            "chest", "heart", "knee", "joint", "back", "bone", "skin", "hair", "ear", "throat",
            "nose", "eye", "stomach", "fever", "cough", "cold", "acne", "rash", "pregnant", "pregnancy"
        ])
        is_ambig_symptom = (
            msg_l_feat in ["i have pain", "pain", "my pain", "i don't feel well", "not feeling well", "don't feel well", "unwell", "ill", "having pain", "feel sick"] or
            (any(phrase in msg_l_feat for phrase in ["i have pain", "don't feel well", "not feeling well", "feel unwell"]) and not specific_body_part_or_dept)
        )
        if is_ambig_symptom:
            if "pain" in msg_l_feat:
                response_text = "Could you tell me where you are experiencing the pain, such as chest, stomach, back, knee, or somewhere else?"
            else:
                response_text = "Could you please describe what symptom or health issue you are experiencing (e.g., fever, cold, skin rash, joint pain)?"
            state["conversation_state"] = "BOOKING_REASON_REQUIRED"
            state["previous_question"] = "ask_booking_symptom"
            state_manager.save_conversation_state(conversation_code, state)
            log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)
            return {
                "response": response_text,
                "intent": "BOOK_APPOINTMENT",
                "language": current_lang,
                "interactive_buttons": []
            }

        # ── LLM-powered fallback for UNKNOWN / unmatched intents ────────────
        is_features_query = any(w in msg_l_feat for w in [
            "feature", "features", "available features", "what can you do",
            "what do you do", "capabilities", "help me", "how can you help",
            "what can i do", "options", "menu"
        ])

        if is_features_query:
            state["interactive_buttons"] = []
            response_text = (
                "Here's what I can help you with at Hospital:\n\n"
                "📅 *Book Appointment* — Schedule a consultation with any doctor\n"
                "👨‍⚕️ *Doctor Availability* — Check which doctors are on duty\n"
                "🏥 *Hospital Information* — Location, departments, facilities, timings\n"
                "❌ *Cancel Appointment* — Cancel an existing booking\n"
                "🔄 *Reschedule Appointment* — Change your appointment date/time\n"
                "📋 *Appointment Status* — Check your booking status\n"
                "🩺 *Pre-Admission Guidance* — Documents and steps for hospital admission\n"
                "🆕 *Register as New Patient* — Create your patient profile\n\n"
                "Just tell me what you need and I'll take care of it!"
            )
        elif llm_service.is_llm_active():
            # Load recent conversation history for context
            conv_history = []
            try:
                conn = db_config.get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("SELECT id FROM conversations WHERE conversation_code = %s;", (conversation_code,))
                    conv_row = cur.fetchone()
                    if conv_row:
                        cur.execute("""
                            SELECT sender_type, message_text FROM messages
                            WHERE conversation_id = %s
                              AND message_type = 'TEXT'
                              AND sender_type IN ('PATIENT', 'AI_AGENT')
                            ORDER BY id DESC LIMIT 10;
                        """, (conv_row[0],))
                        rows = cur.fetchall()
                        conv_history = [{"sender": r[0], "text": r[1]} for r in reversed(rows)]
                finally:
                    cur.close()
                    conn.close()
            except Exception as hist_err:
                print(f"[LLM Fallback] Could not load history: {hist_err}")

            # Call LLM for intent classification + response
            print(f"[LLM Fallback] Calling LLM for: '{message_text[:80]}'")
            llm_result = llm_service.llm_classify_intent_and_respond(
                message_text=message_text,
                current_state=state,
                language=current_lang,
                conversation_history=conv_history
            )

            llm_intent = llm_result.get("intent", "UNKNOWN")
            llm_response = llm_result.get("response")
            llm_route = llm_result.get("route_to_handler", False)
            llm_dept = llm_result.get("detected_department")
            llm_doctor = llm_result.get("detected_doctor")
            llm_date = llm_result.get("detected_date")
            llm_time = llm_result.get("detected_time")

            ROUTABLE_INTENTS = {
                "BOOK_APPOINTMENT", "CANCEL_APPOINTMENT", "RESCHEDULE_APPOINTMENT",
                "DOCTOR_AVAILABILITY", "APPOINTMENT_STATUS", "REGISTER_PATIENT",
                "HOSPITAL_INFORMATION", "PRE_ADMISSION", "SYMPTOM_GUIDANCE",
                "GREETING", "HUMAN_ESCALATION"
            }

            if llm_intent in ROUTABLE_INTENTS:
                # Update state intent so next turn routes correctly
                state["intent"] = llm_intent
                intent = llm_intent

                # Inject any entities the LLM detected
                if llm_dept and not state["entities"].get("department_id"):
                    try:
                        conn = db_config.get_db_connection()
                        cur = conn.cursor()
                        try:
                            cur.execute(
                                "SELECT id FROM departments WHERE LOWER(department_name) = LOWER(%s) AND status='ACTIVE' LIMIT 1;",
                                (llm_dept,)
                            )
                            dept_row = cur.fetchone()
                            if dept_row:
                                state["entities"]["department_id"] = dept_row[0]
                        finally:
                            cur.close()
                            conn.close()
                    except Exception:
                        pass

                if llm_doctor and not state["entities"].get("doctor_id"):
                    try:
                        conn = db_config.get_db_connection()
                        cur = conn.cursor()
                        try:
                            doc_search = llm_doctor.replace("Dr.", "").replace("Dr ", "").strip()
                            cur.execute(
                                "SELECT id FROM doctors WHERE LOWER(display_name) LIKE LOWER(%s) AND status='ACTIVE' LIMIT 1;",
                                (f"%{doc_search}%",)
                            )
                            doc_row = cur.fetchone()
                            if doc_row:
                                state["entities"]["doctor_id"] = doc_row[0]
                        finally:
                            cur.close()
                            conn.close()
                    except Exception:
                        pass

                if llm_date and not state["entities"].get("appointment_date"):
                    from agent import entity_extractor as _ee
                    parsed_date = _ee.parse_natural_date(llm_date.lower())
                    if parsed_date:
                        state["entities"]["appointment_date"] = parsed_date

                if llm_time and not state["entities"].get("appointment_time"):
                    from agent import entity_extractor as _ee
                    parsed_time = _ee.parse_natural_time(llm_time.lower())
                    if parsed_time:
                        state["entities"]["appointment_time"] = parsed_time

                # Use LLM response directly (it handles both routed and informational cases)
                response_text = llm_response or language_service.translate_response("UNKNOWN", current_lang)
            else:
                response_text = llm_response or language_service.translate_response("UNKNOWN", current_lang)
        else:
            # LLM not configured — static fallback
            response_text = language_service.translate_response("UNKNOWN", current_lang)

    # 6. Save updated state and log response message
    intent = state["intent"]
    state["missing_information"] = missing_info
    state["last_action"] = tool_called
    
    # Save session state changes
    state_manager.save_conversation_state(conversation_code, state)
    
    # Insert AI message to DB, attaching state as metadata JSONB
    log_message_to_db(conversation_code, "AI_AGENT", response_text, current_lang, intent, state)

    res_payload = {
        "success": True,
        "conversation_id": conversation_code,
        "language": current_lang,
        "intent": intent,
        "response": response_text,
        "missing_information": missing_info,
        "tool_called": tool_called,
        "interactive_buttons": state.get("interactive_buttons", [])
    }
    if intent in ["GREETING", "WELCOME"] or "welcome back" in response_text.lower() or "welcome to hospital" in response_text.lower():
        res_payload["has_welcome_image"] = True
        res_payload["welcome_image"] = "/welcome_banner.jpg"

    return response_validator.validate_pre_dispatch(state, res_payload)
