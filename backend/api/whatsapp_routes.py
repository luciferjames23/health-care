"""
whatsapp_routes.py
==================
Meta WhatsApp Cloud API Webhook routing for Hospital.

GET /api/whatsapp/webhook: Webhook verification challenge
POST /api/whatsapp/webhook: Webhook message delivery (text & voice)

Step 5.3 — Real WhatsApp Channel Layer Integration
"""

from fastapi import APIRouter, Query, HTTPException, Request, Response, BackgroundTasks
from starlette.concurrency import run_in_threadpool

from pydantic import BaseModel
from typing import Optional, List, Tuple
import sys
import os
import uuid
import json
import hmac
import hashlib
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import time
import traceback

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if backend_dir not in sys.path:
    sys.path.append(backend_dir)

import db_config
import agent.agent_service as agent_service
import agent.response_validator as response_validator
import agent.message_aggregator as message_aggregator
import voice.speech_to_text as speech_to_text
import voice.text_to_speech as text_to_speech
import voice.whatsapp_client as whatsapp_client
import services.registration_flow_service as registration_flow_service
from utils.phone_utils import normalize_phone

# Module-level aggregator singleton — 3 s debounce window
_aggregator = message_aggregator.get_aggregator(window_seconds=1.5)
_processed_test_wamids = set()
_wamid_lock = threading.Lock()
_processing_wamids = set()
_processing_lock = threading.Lock()
_idempotency_table_created = False

router = APIRouter(prefix="/api/whatsapp", tags=["WhatsApp Webhook"])


VERIFY_TOKEN = os.getenv("META_WHATSAPP_VERIFY_TOKEN", os.getenv("WHATSAPP_VERIFY_TOKEN", "hospital_token"))
META_APP_SECRET = os.getenv("META_APP_SECRET")


def ensure_idempotency_table_exists():
    global _idempotency_table_created
    if _idempotency_table_created:
        return
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS processed_inbound_wamids (
                wamid VARCHAR(255) PRIMARY KEY,
                processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        conn.commit()
        _idempotency_table_created = True
    except Exception as e:
        print(f"[ERROR] Failed creating processed_inbound_wamids table: {e}")
    finally:
        cur.close()
        conn.close()


def claim_inbound_wamid(msg_id: str) -> bool:
    """
    Atomically claims an inbound WhatsApp message ID (wamid) in PostgreSQL table processed_inbound_wamids.
    Returns True if successfully claimed (first time seen), False if already claimed (duplicate).
    """
    if not msg_id:
        return True

    # 1. Fast in-memory check
    with _wamid_lock:
        if msg_id in _processed_test_wamids:
            return False
        _processed_test_wamids.add(msg_id)
        if len(_processed_test_wamids) > 5000:
            _processed_test_wamids.clear()

    # 2. Atomic PostgreSQL claim
    ensure_idempotency_table_exists()
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            INSERT INTO processed_inbound_wamids (wamid, processed_at)
            VALUES (%s, CURRENT_TIMESTAMP)
            ON CONFLICT (wamid) DO NOTHING;
        """, (msg_id,))
        conn.commit()
        claimed = (cur.rowcount > 0)
        return claimed
    except Exception as e:
        print(f"[ERROR] claim_inbound_wamid database execution error for {msg_id}: {e}")
        return True
    finally:
        cur.close()
        conn.close()


def is_duplicate_message(msg_id: str) -> bool:
    """Returns True if this msg_id was already processed or is currently being processed."""
    if not msg_id:
        return False
    with _wamid_lock:
        if msg_id in _processed_test_wamids:
            return True
    ensure_idempotency_table_exists()
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT 1 FROM processed_inbound_wamids WHERE wamid = %s;", (msg_id,))
        if cur.fetchone() is not None:
            return True
        cur.execute("""
            SELECT id FROM messages 
            WHERE metadata::text LIKE %s;
        """, (f"%{msg_id}%",))
        return cur.fetchone() is not None
    except Exception as e:
        print("Error checking message duplicate:", e)
        return False
    finally:
        cur.close()
        conn.close()


def record_whatsapp_message_id(session_id: str, msg_id: str):
    """Records the processed message ID in the database messages table."""
    if not msg_id:
        return
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT id FROM conversations WHERE conversation_code = %s;", (session_id,))
        row = cur.fetchone()
        if row:
            conv_id = row[0]
            cur.execute("""
                INSERT INTO messages (conversation_id, sender_type, message_type, message_text, metadata)
                VALUES (%s, 'PATIENT', 'SYSTEM', 'WhatsApp message receipt tracker', %s);
            """, (conv_id, json.dumps({"whatsapp_message_id": msg_id})))
            conn.commit()
    except Exception as e:
        print("Failed to record WhatsApp message ID:", e)
    finally:
        cur.close()
        conn.close()


def record_outbound_wamid(session_code: str, outbound_wamid: str):
    """Associates outbound WhatsApp message ID (wamid) and initial SENT status with the latest AI_AGENT message."""
    if not outbound_wamid or not session_code:
        return
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            UPDATE messages
            SET metadata = CASE 
                WHEN metadata IS NULL OR metadata = '' THEN jsonb_build_object('whatsapp_message_id', %s::text, 'whatsapp_status', 'SENT', 'status_updated_at', CURRENT_TIMESTAMP::text)::text
                WHEN metadata ~ '^\\s*\\{' THEN (metadata::jsonb || jsonb_build_object('whatsapp_message_id', %s::text, 'whatsapp_status', 'SENT', 'status_updated_at', CURRENT_TIMESTAMP::text))::text
                ELSE jsonb_build_object('raw', metadata, 'whatsapp_message_id', %s::text, 'whatsapp_status', 'SENT', 'status_updated_at', CURRENT_TIMESTAMP::text)::text
            END
            WHERE id = (
                SELECT id FROM messages 
                WHERE conversation_id = (SELECT id FROM conversations WHERE conversation_code = %s)
                AND sender_type = 'AI_AGENT'
                ORDER BY id DESC LIMIT 1
            );
        """, (outbound_wamid, outbound_wamid, outbound_wamid, session_code))
        conn.commit()
        print(f"[WHATSAPP_MESSAGE_SENT] wamid={outbound_wamid}")
    except Exception as e:
        print("[ERROR] record_outbound_wamid failed:", e)
    finally:
        cur.close()
        conn.close()


import time
from datetime import datetime, timezone, timedelta

def get_or_create_whatsapp_session(whatsapp_number: str) -> str:
    """Finds active conversation code for the whatsapp number or creates a new unique one."""
    if not whatsapp_number:
        return f"WA_919999999999_{int(time.time())}"

    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        norm_wnum = normalize_phone(whatsapp_number)
        # Only find sessions that have last_message_at set (real sessions, not test/orphaned ones)
        cur.execute("""
            SELECT id, conversation_code, last_message_at FROM conversations 
            WHERE (
                whatsapp_number = %s OR 
                (whatsapp_number IS NOT NULL AND RIGHT(REGEXP_REPLACE(whatsapp_number, '[^0-9]', '', 'g'), 10) = %s AND %s <> '')
            ) AND conversation_status = 'ACTIVE'
              AND last_message_at IS NOT NULL
              AND COALESCE(channel, '') <> 'MOBILE_APP'
            ORDER BY last_message_at DESC, id DESC LIMIT 1;
        """, (whatsapp_number, norm_wnum, norm_wnum))
        row = cur.fetchone()
        if row:
            conv_id, conv_code, last_msg_at = row[0], row[1], row[2]
            # Check 24-hour inactivity timeout
            now_utc = datetime.now(timezone.utc)
            if last_msg_at.tzinfo is None:
                last_msg_at = last_msg_at.replace(tzinfo=timezone.utc)
            if (now_utc - last_msg_at) > timedelta(hours=24):
                cur.execute("UPDATE conversations SET conversation_status = 'COMPLETED', ended_at = CURRENT_TIMESTAMP WHERE id = %s;", (conv_id,))
                conn.commit()
            else:
                # Update last_message_at to now so session stays alive
                cur.execute("UPDATE conversations SET last_message_at = CURRENT_TIMESTAMP WHERE id = %s;", (conv_id,))
                conn.commit()
                return conv_code

        # Generate a unique session ID if none active
        new_code = f"WA_{whatsapp_number}_{int(time.time())}"
        return new_code
    finally:
        cur.close()
        conn.close()




def resolve_context_aware_interactive_titles(agent_res: dict) -> Tuple[str, str]:
    """
    Dynamically resolves context-aware list_button_title and section_title for Meta WhatsApp Interactive List Messages.
    Ensures every list message displays an explicit, context-matched button label on WhatsApp UI.
    """
    explicit_list_title = agent_res.get("list_button_title")
    explicit_sec_title = agent_res.get("section_title")
    
    intent = (agent_res.get("intent") or "").upper()
    buttons = agent_res.get("interactive_buttons") or []
    
    btn_ids = [b.get("id", "") for b in buttons if isinstance(b, dict)]
    btn_ids_str = " ".join(btn_ids).lower()
    btn_titles_str = " ".join(b.get("title", "") for b in buttons if isinstance(b, dict)).lower()
    comb_str = f"{intent} {btn_ids_str} {btn_titles_str}".lower()

    # 1. Resolve list_button_title (must be max 20 chars per Meta WhatsApp spec)
    list_title = explicit_list_title
    if not list_title or list_title.strip().lower() in ["select option", "select an option", "select", "options"]:
        # Check Main Menu first (8 category buttons: btn_cat_appts, btn_cat_doctors, etc. or GREETING intent)
        if intent in ["GREETING", "MAIN_MENU"] or any(k in btn_ids_str for k in ["btn_cat_appts", "btn_cat_doctors", "btn_cat_inquiries", "btn_cat_health", "btn_cat_billing", "btn_cat_voice_lang", "btn_cat_staff", "btn_cat_emergency"]):
            list_title = "Main Menu"
        elif any(k in btn_ids_str for k in ["btn_slot_"]) or "slot" in comb_str or any(t in btn_titles_str for t in ["10:00", "11:00", "09:00", "02:00"]):
            list_title = "Choose a Time Slot"
        elif any(k in btn_ids_str for k in ["btn_date_"]) or (intent in ["BOOK_APPOINTMENT", "DOCTOR_AVAILABILITY"] and any(d in btn_titles_str for d in ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"])):
            list_title = "Select Date"
        elif any(k in btn_ids_str for k in ["btn_dept_"]) or "department" in comb_str:
            list_title = "Select Department"
        elif any(k in btn_ids_str for k in ["btn_doc_"]) or "doctor" in comb_str or "dr." in btn_titles_str:
            list_title = "Select Doctor"
        elif any(k in btn_ids_str for k in ["btn_pay_"]) or "pay" in comb_str or "upi" in btn_titles_str or "card" in btn_titles_str:
            list_title = "Payment Method"
        elif any(k in btn_ids_str for k in ["btn_update_", "btn_change_profile", "btn_edit_profile"]):
            list_title = "Select Field"
        elif any(k in btn_ids_str for k in ["btn_my_reports", "btn_my_documents", "btn_preadmission"]):
            list_title = "Select Record Type"
        elif any(k in btn_ids_str for k in ["btn_cancel_", "btn_reschedule_"]):
            list_title = "Select Action"
        elif any(k in btn_ids_str for k in ["btn_hosp_info", "btn_reg_inq", "btn_billing_inq"]):
            list_title = "Select Topic"
        elif any(k in btn_ids_str for k in ["btn_change_language", "btn_lang_"]):
            list_title = "Select Language"
        elif any(k in btn_ids_str for k in ["btn_appt_id_"]):
            list_title = "Select Appointment"
        elif any(k in btn_ids_str for k in ["btn_view_bill", "btn_balance", "btn_insurance", "btn_payment_history", "btn_pay_bill"]):
            list_title = "Billing Options"
        elif any(k in btn_ids_str for k in ["btn_report_", "btn_xray_", "btn_send_xray", "btn_view_rad"]):
            list_title = "Select Report"
        elif any(k in btn_ids_str for k in ["btn_discharge_", "btn_send_discharge"]):
            list_title = "Discharge Summary"
        elif any(k in btn_ids_str for k in ["btn_select_pat_", "btn_family_"]):
            list_title = "Select Patient"
        else:
            list_title = "Main Menu"

    if list_title and list_title.strip() == "Select Payment Method":
        list_title = "Payment Method"
    else:
        list_title = list_title[:20] if list_title else "Main Menu"

    # 2. Resolve section_title (max 24 chars per Meta WhatsApp spec)
    sec_title = explicit_sec_title
    if not sec_title or sec_title.strip().lower() in ["options", "select option", "select an option"]:
        if list_title == "Main Menu":
            sec_title = "Main Menu Options"
        elif list_title in ["Choose a Time Slot", "Choose a Time"]:
            sec_title = "Available Time Slots"
        elif list_title in ["Select Date", "Available Dates"]:
            sec_title = "Available Booking Dates"
        elif list_title == "Select Department":
            sec_title = "Hospital Departments"
        elif list_title == "Select Doctor":
            sec_title = "Available Doctors"
        elif list_title in ["Select Payment Method", "Payment Method"]:
            sec_title = "Payment Gateways"
        elif list_title == "Select Field":
            sec_title = "Profile Attributes"
        elif list_title in ["Select Record Type", "Select Record"]:
            sec_title = "Health Records"
        elif list_title == "Select Action":
            sec_title = "Appointment Actions"
        elif list_title == "Select Topic":
            sec_title = "Information Topics"
        elif list_title == "Select Language":
            sec_title = "Supported Languages"
        elif list_title == "Select Patient":
            sec_title = "Registered Patients"
        else:
            sec_title = "Menu Options"

    sec_title = sec_title[:24] if sec_title else "Menu Options"

    return list_title, sec_title

    return list_title, sec_title


def process_and_send_reply(session_code: str, sender_num: str, message_id: str, body_text: str, button_id: str = None, language_override: str = None):
    t_total_start = time.monotonic()
    masked_num = f"***{sender_num[-4:]}" if sender_num and len(sender_num) >= 4 else "****"
    print(f"[TRACE_WH] [PROCESS_REPLY_ENTER] wamid={message_id} | session={session_code} | text_len={len(body_text or '')} | button_id={button_id}")

    if message_id:
        with _processing_lock:
            if message_id in _processing_wamids:
                print(f"[TRACE_WH] [PROCESS_REPLY_BLOCKED] wamid={message_id} is already actively processing in another worker thread")
                return None
            _processing_wamids.add(message_id)

    try:
        # AG-11 Follow-up Agent response interceptor
        is_ag11_btn = bool(button_id and button_id.startswith("ag11_"))
        txt_lower = (body_text or "").lower().strip()
        is_ag11_text = any(k in txt_lower for k in [
            "feeling well", "recovering great", "fully recovered",
            "pain/symptoms", "need callback", "medication issue", "book review appt"
        ])
        
        if is_ag11_btn or is_ag11_text:
            try:
                import services.ag11_followup_service as ag11_service
                resolve_res = ag11_service.resolve_patient_for_whatsapp(sender_num, session_code)
                
                if resolve_res.get("status") == "EXPLICIT":
                    pid = resolve_res["patient_id"]
                    eval_res = ag11_service.evaluate_patient_response(pid, body_text, button_id, message_id)
                    if eval_res.get("handled"):
                        reply_txt = eval_res.get("reply_message")
                        whatsapp_client.send_text_message(sender_num, reply_txt)
                        record_whatsapp_message_id(session_code, message_id)
                        return {"response": reply_txt, "intent": "AG11_FOLLOWUP"}

                elif resolve_res.get("status") == "AMBIGUOUS":
                    # Save pending action for AG11 followup
                    import agent.state_manager as state_manager
                    state = state_manager.get_conversation_state(session_code)
                    state["pending_action_intent"] = "AG11_FOLLOWUP"
                    state["pending_ag11_button_id"] = button_id
                    state["pending_ag11_text"] = body_text
                    state_manager.save_conversation_state(session_code, state)

                    pat_buttons = []
                    for p in resolve_res.get("patients", [])[:3]:
                        p_name = p.get("full_name") or f"Patient {p.get('id')}"
                        pat_buttons.append({"id": f"btn_select_pat_{p['id']}", "title": p_name[:20]})

                    prompt_msg = "Multiple patient profiles are registered under this phone number. Please select who this recovery check-in is for:"
                    whatsapp_client.send_button_message(sender_num, prompt_msg, pat_buttons)
                    record_whatsapp_message_id(session_code, message_id)
                    return {"response": prompt_msg, "intent": "AG11_PATIENT_SELECTION"}
            except Exception as ag11_err:
                print(f"[AG11_INTERCEPT_WARN] {ag11_err}")

        t_agent_start = time.monotonic()
        agent_res = agent_service.process_agent_message(
            conversation_code=session_code,
            patient_code=None,
            message_text=body_text,
            language_override=language_override,
            interactive_id=button_id
        )
        t_agent_ms = int((time.monotonic() - t_agent_start) * 1000)

        # Send Welcome Banner Image first if this is a welcome greeting response
        is_welcome = (
            agent_res.get("has_welcome_image") is True or
            agent_res.get("intent") in ["GREETING", "WELCOME"] or
            "welcome back" in agent_res.get("response", "").lower() or
            "welcome to hospital" in agent_res.get("response", "").lower()
        )
        if is_welcome:
            welcome_img_path = os.path.join(backend_dir, "static", "welcome_banner.jpg")
            if os.path.exists(welcome_img_path):
                print(f"[TRACE_WH] [SENDING_WELCOME_IMAGE] wamid={message_id}")
                whatsapp_client.send_image_message(sender_num, welcome_img_path)

        # Dispatch media image (e.g. X-Ray image) if attached in response
        if agent_res.get("media_image"):
            img = agent_res["media_image"]
            img_path = img.get("path") if isinstance(img, dict) else (img if isinstance(img, str) else None)
            img_caption = img.get("caption") if isinstance(img, dict) else None
            if img_path and os.path.exists(img_path):
                print(f"[TRACE_WH] [DISPATCHING_MEDIA_IMAGE] wamid={message_id} | path={img_path}")
                whatsapp_client.send_image_message(sender_num, img_path, caption=img_caption)

        # Dispatch media document (e.g. Discharge Summary PDF) if attached in response
        if agent_res.get("media_document"):
            doc = agent_res["media_document"]
            doc_path = doc.get("path") if isinstance(doc, dict) else (doc if isinstance(doc, str) else None)
            doc_filename = doc.get("filename") if isinstance(doc, dict) else (os.path.basename(doc_path) if doc_path else "document.pdf")
            doc_caption = doc.get("caption") if isinstance(doc, dict) else None
            if doc_path and os.path.exists(doc_path):
                print(f"[TRACE_WH] [DISPATCHING_MEDIA_DOCUMENT] wamid={message_id} | path={doc_path}")
                whatsapp_client.send_document_message(sender_num, doc_path, filename=doc_filename, caption=doc_caption)

        t_send_start = time.monotonic()
        print(f"[TRACE_WH] [DISPATCHING_RESPONSE] wamid={message_id} | intent={agent_res.get('intent')} | type={agent_res.get('interactive_type')}")
        # Payment link (Razorpay): CTA URL button, text fallback, optional follow-up buttons.
        payment_res = _send_payment_link(sender_num, agent_res) if agent_res.get("payment_link") else None
        # New-patient registration: native WhatsApp form when enabled; otherwise (or if it
        # cannot be sent) the chat registration prompt below, whose state is already set.
        flow_sent = None
        flow_opts = agent_res.get("registration_flow") if payment_res is None else None
        if flow_opts:
            opts = flow_opts if isinstance(flow_opts, dict) else {}
            reply_lang = agent_res.get("language", "ENGLISH")
            flow_sent = registration_flow_service.send_registration_flow(
                sender_num, session_code, reply_lang,
                body_key=opts.get("body_key") or "REG_FLOW_BODY", body_prefix=opts.get("body_prefix")
            )
            if not flow_sent.get("success"):
                # Visible WARNING + conversational registration; its prompt replaces the form text.
                reason = f"form send failed ({flow_sent.get('reason')}: {flow_sent.get('error') or 'n/a'})"
                agent_res = registration_flow_service.fallback_to_chat_registration(session_code, reply_lang, reason)
        if payment_res is not None:
            send_res = payment_res
        elif flow_sent and flow_sent.get("success"):
            send_res = flow_sent
        elif agent_res.get("interactive_type") == "flow":
            send_res = whatsapp_client.send_registration_flow_message(
                sender_num,
                text=agent_res.get("response"),
                current_lang=agent_res.get("language", "ENGLISH")
            )
        elif agent_res.get("interactive_buttons"):
            agent_res = response_validator.normalize_interactive_type(agent_res)
            list_title, sec_title = resolve_context_aware_interactive_titles(agent_res)
            send_res = whatsapp_client.send_button_message(
                sender_num,
                agent_res["response"],
                agent_res["interactive_buttons"],
                list_button_title=list_title,
                section_title=sec_title,
                interactive_type=agent_res.get("interactive_type")
            )
        else:
            send_res = whatsapp_client.send_text_message(sender_num, agent_res["response"])
        t_send_ms = int((time.monotonic() - t_send_start) * 1000)

        t_total_ms = int((time.monotonic() - t_total_start) * 1000)
        print(
            f"[PERF] num={masked_num} intent={agent_res.get('intent','?')} | "
            f"agent={t_agent_ms}ms  wa_send={t_send_ms}ms  total={t_total_ms}ms"
        )

        outbound_wamid = send_res.get("message_id") if isinstance(send_res, dict) else None
        if outbound_wamid:
            record_outbound_wamid(session_code, outbound_wamid)

        record_whatsapp_message_id(session_code, message_id)
        print(f"[TRACE_WH] [PROCESS_REPLY_COMPLETE] wamid={message_id} | outbound_wamid={outbound_wamid}")
        return agent_res
    except Exception as e:
        t_total_ms = int((time.monotonic() - t_total_start) * 1000)
        print(f"[ERROR] Background WhatsApp message dispatch failed after {t_total_ms}ms: {e}")
        import traceback
        traceback.print_exc()
        if sender_num:
            try:
                whatsapp_client.send_text_message(
                    sender_num,
                    "I encountered an issue processing your request. Please try again or type 'main menu'."
                )
            except Exception as _err_send:
                print(f"[ERROR] Failed to send fallback error reply: {_err_send}")
        return None
    finally:
        if message_id:
            with _processing_lock:
                _processing_wamids.discard(message_id)


def _global_whatsapp_flush_callback(phone_num: str, merged_text: str, metadata: dict = None):
    """
    Module-level callback triggered when the message aggregator timer expires for a phone number.
    Resolves session ID dynamically to ensure thread-safety and correct session state.
    """
    try:
        msg_id = (metadata or {}).get("msg_id") if metadata else None
        session_id = get_or_create_whatsapp_session(phone_num)
        process_and_send_reply(session_id, phone_num, msg_id, merged_text)
    except Exception as exc:
        print(f"[ERROR] Global WhatsApp flush callback error for {phone_num}: {exc}")
        import traceback
        traceback.print_exc()


_aggregator.set_flush_callback(_global_whatsapp_flush_callback)


# Voice path configuration. STT runs on a dedicated pool so a hard deadline can be
# enforced; on expiry the patient receives a fallback reply instead of an endless "typing...".
_VOICE_STT_TIMEOUT_SECONDS = float(os.getenv("VOICE_STT_TIMEOUT_SECONDS", "25"))
_voice_stt_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="voice-stt")

_VOICE_RETRY_BUTTONS = [
    {"id": "btn_try_again_voice", "title": "Try Again"},
    {"id": "btn_type_message", "title": "Type Message"}
]

_VOICE_FALLBACK_MESSAGES = {
    "MEDIA_UNAVAILABLE": {
        "ENGLISH": "Sorry, I couldn't access your voice message. Please try again.",
        "TAMIL": "மன்னிக்கவும், உங்கள் குரல் செய்தியை அணுக முடியவில்லை. மீண்டும் முயற்சிக்கவும்.",
        "HINDI": "क्षमा करें, मैं आपका वॉयस संदेश प्राप्त नहीं कर सका। कृपया फिर से प्रयास करें।",
        "TELUGU": "క్షమించండి, మీ వాయిస్ సందేశాన్ని పొందలేకపోయాను. దయచేసి మళ్లీ ప్రయత్నించండి.",
        "MALAYALAM": "ക്ഷമിക്കണം, നിങ്ങളുടെ വോയ്സ് സന്ദേശം ലഭ്യമാക്കാൻ കഴിഞ്ഞില്ല. ദയവായി വീണ്ടും ശ്രമിക്കുക.",
        "KANNADA": "ಕ್ಷಮಿಸಿ, ನಿಮ್ಮ ಧ್ವನಿ ಸಂದೇಶವನ್ನು ಪಡೆಯಲು ಸಾಧ್ಯವಾಗಲಿಲ್ಲ. ದಯವಿಟ್ಟು ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ.",
        "URDU": "معذرت، میں آپ کا وائس پیغام حاصل نہیں کر سکا۔ براہ کرم دوبارہ کوشش کریں۔"
    },
    "NOT_UNDERSTOOD": {
        "ENGLISH": "Sorry, I couldn't understand your voice message. Please try again.",
        "TAMIL": "மன்னிக்கவும், உங்கள் குரல் செய்தியைப் புரிந்துகொள்ள முடியவில்லை. மீண்டும் முயற்சிக்கவும்.",
        "HINDI": "क्षमा करें, मैं आपका वॉयस संदेश समझ नहीं सका। कृपया फिर से प्रयास करें।",
        "TELUGU": "క్షమించండి, మీ వాయిస్ సందేశాన్ని అర్థం చేసుకోలేకపోయాను. దయచేసి మళ్లీ ప్రయత్నించండి.",
        "MALAYALAM": "ക്ഷമിക്കണം, നിങ്ങളുടെ വോയ്സ് സന്ദേശം മനസ്സിലാക്കാൻ കഴിഞ്ഞില്ല. ദയവായി വീണ്ടും ശ്രമിക്കുക.",
        "KANNADA": "ಕ್ಷಮಿಸಿ, ನಿಮ್ಮ ಧ್ವನಿ ಸಂದೇಶವನ್ನು ಅರ್ಥಮಾಡಿಕೊಳ್ಳಲು ಸಾಧ್ಯವಾಗಲಿಲ್ಲ. ದಯವಿಟ್ಟು ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ.",
        "URDU": "معذرت، میں آپ کا وائس پیغام سمجھ نہیں سکا۔ براہ کرم دوبارہ کوشش کریں۔"
    }
}


def _get_session_language(session_id: str) -> str:
    """Returns the conversation's current language, used to localize voice fallback replies."""
    try:
        import agent.state_manager as state_manager
        state = state_manager.get_conversation_state(session_id)
        return str(state.get("language") or "ENGLISH").upper()
    except Exception as exc:
        print(f"[VOICE_LANGUAGE_LOOKUP_FAILED] session={session_id} | error={exc}")
        return "ENGLISH"


def _send_voice_fallback(session_id: str, from_number: str, msg_id: str, reason_key: str):
    """Sends a localized fallback reply. Any outbound message also clears the typing indicator."""
    messages = _VOICE_FALLBACK_MESSAGES[reason_key]
    language = _get_session_language(session_id)
    text = messages.get(language, messages["ENGLISH"])
    whatsapp_client.send_button_message(from_number, text, _VOICE_RETRY_BUTTONS)
    record_whatsapp_message_id(session_id, msg_id)


def _transcribe_with_deadline(audio_path: str) -> dict:
    """Runs STT on the voice pool and enforces an overall deadline across provider fallbacks."""
    future = _voice_stt_executor.submit(speech_to_text.get_stt_provider().transcribe, audio_path)
    try:
        return future.result(timeout=_VOICE_STT_TIMEOUT_SECONDS)
    except FuturesTimeoutError:
        print(f"[VOICE_TRANSCRIPTION_TIMEOUT] path={os.path.basename(audio_path)} | deadline={_VOICE_STT_TIMEOUT_SECONDS}s")
        return {"success": False, "text": "", "language": None, "confidence": 0.0, "error": "STT_TIMEOUT"}


def process_voice_reply(session_id: str, from_number: str, msg_id: str, audio_data: dict):
    """
    Voice message pipeline (runs as a background task, after the webhook has returned 200
    and the read receipt + typing indicator have been sent):
    download -> speech-to-text -> shared text reply pipeline (process_and_send_reply).
    Every exit path sends exactly one reply, so the typing indicator always ends.
    """
    t_start = time.perf_counter()
    timings = {}
    outcome = "error"
    media_id = audio_data.get("id")
    temp_audio_path = None
    masked_from = f"***{from_number[-4:]}" if from_number and len(from_number) >= 4 else "****"
    print(f"[VOICE_MESSAGE_RECEIVED] wamid={msg_id}, media_id={media_id}, from={masked_from}")

    def _mark(stage: str, since: float) -> float:
        now = time.perf_counter()
        timings[stage] = int((now - since) * 1000)
        return now

    try:
        if not media_id:
            outcome = "missing_media_id"
            _send_voice_fallback(session_id, from_number, msg_id, "MEDIA_UNAVAILABLE")
            return {"status": "error", "detail": "Missing voice media id"}

        t = time.perf_counter()
        temp_audio_path = whatsapp_client.download_media(media_id)
        t = _mark("download", t)
        if not temp_audio_path or not os.path.exists(temp_audio_path) or os.path.getsize(temp_audio_path) == 0:
            print(f"[VOICE_MEDIA_DOWNLOAD_FAILED] media_id={media_id}")
            outcome = "download_failed"
            _send_voice_fallback(session_id, from_number, msg_id, "MEDIA_UNAVAILABLE")
            return {"status": "error", "detail": "Media download failed"}

        print(f"[VOICE_TRANSCRIPTION_STARTED] media_id={media_id}")
        stt_res = _transcribe_with_deadline(temp_audio_path)
        t = _mark("stt", t)

        transcript = (stt_res.get("text") or "").strip() if stt_res.get("success") else ""
        detected_lang = stt_res.get("language") or "ENGLISH"

        invalid_transcripts = ["", "voice", "audio", "message", "none", "null"]
        if not stt_res.get("success") or not transcript or transcript.lower() in invalid_transcripts:
            print(f"[VOICE_TRANSCRIPTION_FAILED] media_id={media_id}, error={stt_res.get('error')}")
            outcome = "stt_failed"
            _send_voice_fallback(session_id, from_number, msg_id, "NOT_UNDERSTOOD")
            return {"status": "error", "detail": "STT transcription failed"}

        print(f"[VOICE_TRANSCRIPTION_COMPLETED] media_id={media_id}, chars={len(transcript)}, lang={detected_lang}")

        # Log incoming VOICE message in DB
        agent_service.log_message_to_db(
            conversation_code=session_id,
            sender_type="PATIENT",
            message_text=transcript,
            language=detected_lang,
            intent="VOICE_MESSAGE",
            metadata={
                "whatsapp_message_id": msg_id,
                "media_id": media_id,
                "mime_type": audio_data.get("mime_type", "audio/ogg"),
                "message_type": "VOICE"
            },
            message_type="VOICE"
        )
        t = _mark("db_log", t)

        # Same reply pipeline as typed text, so voice and text behave identically.
        # It sends its own error reply if the agent fails, so the typing indicator still ends.
        agent_res = process_and_send_reply(session_id, from_number, msg_id, transcript, language_override=detected_lang)
        t = _mark("reply", t)
        if not agent_res:
            outcome = "reply_failed"
            return {"status": "error", "detail": "Reply pipeline failed"}

        print(f"[AI_RESPONSE_GENERATED] intent={agent_res.get('intent')}, lang={agent_res.get('language')}")
        response_text = agent_res.get("response", "")
        final_lang = agent_res.get("language", detected_lang)

        # Spoken reply follows the text reply, only when a real (non-simulated) TTS provider is configured.
        tts_res = text_to_speech.get_tts_provider().synthesize(response_text, language=final_lang)
        if tts_res.get("success") and tts_res.get("audio_data") and not tts_res.get("simulated"):
            whatsapp_client.send_audio_message(from_number, tts_res["audio_data"])
        _mark("tts", t)

        outcome = "success"
        return {
            "status": "success",
            "message_id": msg_id,
            "session_id": session_id,
            "transcript": transcript,
            "intent": agent_res.get("intent"),
            "language": final_lang,
            "response": response_text
        }
    except Exception as exc:
        outcome = "exception"
        print(f"[VOICE_PIPELINE_ERROR] wamid={msg_id} | error={exc}")
        traceback.print_exc()
        try:
            _send_voice_fallback(session_id, from_number, msg_id, "NOT_UNDERSTOOD")
        except Exception as send_exc:
            print(f"[VOICE_FALLBACK_SEND_FAILED] wamid={msg_id} | error={send_exc}")
        return {"status": "error", "detail": "Voice pipeline error"}
    finally:
        if temp_audio_path and os.path.exists(temp_audio_path):
            try:
                os.remove(temp_audio_path)
            except OSError as cleanup_exc:
                print(f"[VOICE_TEMP_CLEANUP_FAILED] path={temp_audio_path} | error={cleanup_exc}")
        stages = " ".join(f"{k}={v}ms" for k, v in timings.items())
        total_ms = int((time.perf_counter() - t_start) * 1000)
        print(f"[VOICE_PERF] wamid={msg_id} outcome={outcome} {stages} total={total_ms}ms")


def _send_payment_link(sender_num: str, agent_res: dict) -> Optional[dict]:
    """
    Delivers an agent reply that carries a payment link:

        agent_res["payment_link"] = {
            "url": "https://rzp.io/...",          # required, https only
            "display_text": "Pay ₹800",           # CTA button label (cut to 20 chars)
            "body": "...",                        # optional, defaults to agent_res["response"]
            "follow_up": {"text": "...", "buttons": [...]},   # optional second message
        }

    Sends a CTA URL message; if that fails, a plain text message with the URL in it. Then
    the follow-up message, if any. Returns the result of the link message, or None when
    payment_link is unusable (the caller then delivers the reply the usual way).
    """
    link = agent_res.get("payment_link")
    if not isinstance(link, dict):
        return None
    url = link.get("url")
    if not (isinstance(url, str) and url.startswith("https://")):
        print("[PAYMENT_LINK] payment_link without a valid https url; sending the reply without it")
        return None

    body = link.get("body") or agent_res.get("response") or ""
    display_text = link.get("display_text") or "Pay now"
    send_res = whatsapp_client.send_cta_url_message(sender_num, body, display_text, url)
    if not send_res.get("success"):
        print(f"[PAYMENT_LINK] CTA message failed ({send_res.get('error')}); sending the link as text")
        text = f"{body}\n\n{display_text}: {url}" if body else f"{display_text}: {url}"
        send_res = whatsapp_client.send_text_message(sender_num, text)

    follow_up = link.get("follow_up")
    if isinstance(follow_up, dict) and follow_up.get("text"):
        if follow_up.get("buttons"):
            whatsapp_client.send_button_message(sender_num, follow_up["text"], follow_up["buttons"])
        else:
            whatsapp_client.send_text_message(sender_num, follow_up["text"])
    return send_res


def _send_agent_response(sender_num: str, agent_res: dict) -> dict:
    """Delivers an agent reply (text or interactive buttons/list) like process_and_send_reply does."""
    if not agent_res or not agent_res.get("response"):
        return {}
    if agent_res.get("payment_link"):
        payment_res = _send_payment_link(sender_num, agent_res)
        if payment_res is not None:
            return payment_res
    if agent_res.get("interactive_buttons"):
        agent_res = response_validator.normalize_interactive_type(agent_res)
        list_title, sec_title = resolve_context_aware_interactive_titles(agent_res)
        return whatsapp_client.send_button_message(
            sender_num,
            agent_res["response"],
            agent_res["interactive_buttons"],
            list_button_title=list_title,
            section_title=sec_title,
            interactive_type=agent_res.get("interactive_type")
        )
    return whatsapp_client.send_text_message(sender_num, agent_res["response"])


def process_registration_flow_reply(session_id: str, from_number: str, msg_id: str, form: dict):
    """Background task for a submitted WhatsApp registration form (interactive nfm_reply)."""
    try:
        registration_flow_service.process_registration_flow_reply(session_id, from_number, msg_id, form, _send_agent_response)
    except Exception as exc:
        print(f"[REG_FLOW_ERROR] wamid={msg_id} | error={exc}")
        traceback.print_exc()
        whatsapp_client.send_text_message(
            from_number,
            "I encountered an issue processing your request. Please try again or type 'main menu'."
        )
    finally:
        record_whatsapp_message_id(session_id, msg_id)


@router.get("/webhook")
def verify_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
    hub_verify_token: str = Query(None, alias="hub.verify_token")
):
    """
    Handle Meta webhook verification challenge.
    GET /api/whatsapp/webhook?hub.mode=subscribe&hub.challenge=1158201444&hub.verify_token=hospital_token
    """
    verify_token = os.getenv("META_WHATSAPP_VERIFY_TOKEN", os.getenv("WHATSAPP_VERIFY_TOKEN", "hospital_token"))
    if hub_mode == "subscribe" and hub_verify_token == verify_token:
        return Response(content=hub_challenge, media_type="text/plain")
        
    raise HTTPException(status_code=403, detail="Verification token mismatch")


def signature_required() -> bool:
    """WEBHOOK_REQUIRE_SIGNATURE=1 rejects unsigned webhooks. Default off: they are only logged."""
    return (os.getenv("WEBHOOK_REQUIRE_SIGNATURE") or "0").strip().lower() in ("1", "true", "yes")


def signature_is_valid(app_secret: str, raw_body: bytes, header: Optional[str]) -> bool:
    expected = "sha256=" + hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode("utf-8"), (header or "").strip().encode("utf-8"))


@router.post("/webhook")
async def receive_webhook(request: Request, background_tasks: BackgroundTasks):
    """
    Receive incoming WhatsApp messages (text, voice, delivery logs).
    POST /api/whatsapp/webhook
    """
    # Security Verification: Validate X-Hub-Signature-256 header using the Meta App Secret
    is_mock = whatsapp_client.is_mock_mode()
    
    meta_app_secret = os.getenv("META_APP_SECRET")
    if not is_mock and not meta_app_secret:
        print("[SECURITY] WhatsApp webhook signature validation failed: META_APP_SECRET is missing in real Meta API configuration")
        raise HTTPException(status_code=403, detail="App secret not configured")

    if not is_mock and signature_required():
        if not signature_is_valid(meta_app_secret, await request.body(), request.headers.get("X-Hub-Signature-256")):
            print("[SECURITY] WhatsApp webhook rejected: missing or invalid X-Hub-Signature-256")
            raise HTTPException(status_code=403, detail="Invalid webhook signature")
    elif meta_app_secret:
        signature_header = request.headers.get("X-Hub-Signature-256")
        if not signature_header:
            print("[SECURITY WARNING] WhatsApp webhook missing X-Hub-Signature-256 header (continuing processing)")
        elif not signature_header.startswith("sha256="):
            print("[SECURITY WARNING] WhatsApp webhook invalid signature format (continuing processing)")
        else:
            try:
                expected_signature = signature_header.split("sha256=")[1]
                raw_body = await request.body()
                calculated_signature = hmac.new(
                    meta_app_secret.encode("utf-8"),
                    raw_body,
                    hashlib.sha256
                ).hexdigest()
                if not hmac.compare_digest(calculated_signature, expected_signature):
                    print(f"[SECURITY WARNING] WhatsApp webhook signature mismatch.")
            except Exception as e:
                print(f"[SECURITY WARNING] Signature verification exception: {e}")

    try:
        payload = await request.json()
    except Exception as e:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    # The handler does synchronous DB and file work; run it off the event loop.
    return await run_in_threadpool(handle_whatsapp_webhook, payload, background_tasks)


def handle_whatsapp_webhook(payload: dict, background_tasks: Optional[BackgroundTasks] = None) -> dict:
    """
    Process verified WhatsApp webhook payload (status updates and inbound messages).
    Callable both from FastAPI route handler and test harnesses.
    """
    if background_tasks is None:
        background_tasks = BackgroundTasks()

    # Log payload for auditing
    scratch_dir = os.path.join(backend_dir, "scratch")
    os.makedirs(scratch_dir, exist_ok=True)
    with open(os.path.join(scratch_dir, "whatsapp_webhook_received.log"), "a", encoding="utf-8") as log_f:
        log_f.write(json.dumps(payload) + "\n")

    entry = payload.get("entry", [])
    if not entry:
        return {"status": "ok", "detail": "Empty entries payload"}
        
    changes = entry[0].get("changes", [])
    if not changes:
        return {"status": "ok", "detail": "Empty changes payload"}
        
    value = changes[0].get("value", {})
    statuses = value.get("statuses", [])
    messages = value.get("messages", [])

    # Handle WhatsApp Message Status Updates (sent, delivered, read, failed)
    if statuses:
        status_obj = statuses[0]
        wamid = status_obj.get("id")
        raw_status = status_obj.get("status")
        recipient_id = status_obj.get("recipient_id")
        status_upper = str(raw_status).upper() if raw_status else "UNKNOWN"
        
        print(f"[WHATSAPP_STATUS_RECEIVED] wamid={wamid}, status={status_upper}, recipient={recipient_id}")
        
        err_msg = None
        if status_upper == "FAILED":
            errors_list = status_obj.get("errors") or []
            if errors_list:
                e0 = errors_list[0]
                code = e0.get("code")
                title = e0.get("title") or ""
                desc = e0.get("message") or ""
                err_msg = f"Meta Error #{code}: {title} - {desc}".strip(" -")
            else:
                err_msg = "Meta delivery failed (no error detail provided)"

        if wamid and status_upper in ["SENT", "DELIVERED", "READ", "FAILED"]:
            conn = db_config.get_db_connection()
            cur = conn.cursor()
            try:
                # 1. Update messages metadata
                cur.execute("""
                    UPDATE messages
                    SET metadata = CASE 
                        WHEN metadata IS NULL OR metadata = '' THEN jsonb_build_object('whatsapp_status', %s::text)::text
                        WHEN metadata ~ '^\\s*\\{' THEN jsonb_set(metadata::jsonb, '{whatsapp_status}', to_jsonb(%s::text))::text
                        ELSE jsonb_build_object('raw', metadata, 'whatsapp_status', %s::text)::text
                    END
                    WHERE metadata LIKE %s;
                """, (status_upper, status_upper, status_upper, f'%{wamid}%'))

                # 2. Idempotently update notifications record
                cur.execute("""
                    UPDATE notifications
                    SET status = %s,
                        sent_at = CASE WHEN %s = 'SENT' AND sent_at IS NULL THEN CURRENT_TIMESTAMP ELSE sent_at END,
                        delivered_at = CASE WHEN %s = 'DELIVERED' AND delivered_at IS NULL THEN CURRENT_TIMESTAMP ELSE delivered_at END,
                        read_at = CASE WHEN %s = 'READ' AND read_at IS NULL THEN CURRENT_TIMESTAMP ELSE read_at END,
                        failed_at = CASE WHEN %s = 'FAILED' AND failed_at IS NULL THEN CURRENT_TIMESTAMP ELSE failed_at END,
                        reason = CASE WHEN %s = 'FAILED' AND %s IS NOT NULL THEN %s ELSE reason END
                    WHERE external_message_id = %s;
                """, (status_upper, status_upper, status_upper, status_upper, status_upper, status_upper, err_msg, err_msg, wamid))

                # 3. Update pre_admissions record if delivered, read, or failed
                if status_upper in ["DELIVERED", "READ"]:
                    cur.execute("""
                        UPDATE pre_admissions
                        SET status = 'CONTACTED'
                        WHERE id IN (
                            SELECT (metadata::jsonb->>'pre_admission_id')::bigint
                            FROM messages
                            WHERE metadata ~ '^\\s*\\{'
                              AND metadata::jsonb->>'whatsapp_message_id' = %s
                              AND metadata::jsonb->>'pre_admission_id' IS NOT NULL
                        ) AND status = 'PENDING';
                    """, (wamid,))
                elif status_upper == "FAILED" and err_msg:
                    remark_text = f"WhatsApp clearance FAILED: {err_msg[:200]}"
                    cur.execute("""
                        UPDATE pre_admissions
                        SET remarks = CASE WHEN remarks IS NULL OR remarks = '' THEN %s ELSE remarks || '; ' || %s END
                        WHERE id IN (
                            SELECT (metadata::jsonb->>'pre_admission_id')::bigint
                            FROM messages
                            WHERE metadata ~ '^\\s*\\{'
                              AND metadata::jsonb->>'whatsapp_message_id' = %s
                              AND metadata::jsonb->>'pre_admission_id' IS NOT NULL
                        );
                    """, (remark_text, remark_text, wamid))

                conn.commit()
                if status_upper == "SENT":
                    print(f"[WHATSAPP_MESSAGE_SENT] wamid={wamid}")
                elif status_upper == "DELIVERED":
                    print(f"[WHATSAPP_MESSAGE_DELIVERED] wamid={wamid}")
                elif status_upper == "READ":
                    print(f"[WHATSAPP_MESSAGE_READ] wamid={wamid}")
                elif status_upper == "FAILED":
                    print(f"[WHATSAPP_MESSAGE_FAILED] wamid={wamid} | reason={err_msg}")
            except Exception as e:
                conn.rollback()
                print(f"[ERROR] Failed to update message/notification status for {wamid}: {e}")
            finally:
                cur.close()
                conn.close()

        return {"status": "ok", "detail": f"Status update processed ({status_upper})"}


    if not messages:
        return {"status": "ok", "detail": "No messages or statuses in change value"}

    message_data = messages[0]
    from_number = message_data.get("from")
    msg_type = message_data.get("type")
    msg_id = message_data.get("id")

    if not from_number:
        return {"status": "ok", "detail": "Missing sender WaID"}

    masked_from = f"***{from_number[-4:]}" if from_number and len(from_number) >= 4 else "****"
    print(f"[WHATSAPP_MESSAGE_RECEIVED] wamid={msg_id}, type={msg_type}, from={masked_from}")

    trace_id = f"tr_{uuid.uuid4().hex[:8]}"
    print(f"[TRACE_WH] [WEBHOOK_HIT] trace_id={trace_id} | wamid={msg_id} | type={msg_type} | from={masked_from}")

    # Layer 1 Idempotency Guard: Atomic PostgreSQL & In-Memory Claim at Entry Point
    if msg_id:
        claimed = claim_inbound_wamid(msg_id)
        print(f"[TRACE_WH] [ATOMIC_CLAIM] trace_id={trace_id} | wamid={msg_id} | claimed={claimed}")
        if not claimed:
            print(f"[TRACE_WH] [DUPLICATE_REJECTED] trace_id={trace_id} | wamid={msg_id} | reason=already_claimed")
            return {
                "status": "success",
                "message_id": msg_id,
                "detail": "Duplicate message ignored"
            }

    # Centralized Typing Indicator & Read Status Trigger (Meta WhatsApp Cloud API Requirement)
    if msg_id:
        background_tasks.add_task(whatsapp_client.send_typing_indicator, msg_id)

    try:
        session_id = get_or_create_whatsapp_session(from_number)

        # 1. Text or Interactive Message flow
        if msg_type in ["text", "interactive"]:
            interactive_id = None
            if msg_type == "interactive":
                interactive_obj = message_data.get("interactive", {})
                i_type = interactive_obj.get("type")
                if i_type == "button_reply":
                    interactive_id = interactive_obj.get("button_reply", {}).get("id", "")
                    text_body = interactive_obj.get("button_reply", {}).get("title") or interactive_id
                elif i_type == "list_reply":
                    interactive_id = interactive_obj.get("list_reply", {}).get("id", "")
                    text_body = interactive_obj.get("list_reply", {}).get("title") or interactive_id
                elif i_type == "nfm_reply":
                    # Submitted WhatsApp Flow (native form), e.g. new-patient registration
                    form = registration_flow_service.parse_flow_reply(interactive_obj)
                    if form is None:
                        return {"status": "ok", "detail": "Unreadable flow response"}
                    background_tasks.add_task(process_registration_flow_reply, session_id, from_number, msg_id, form)
                    return {
                        "status": "success",
                        "message_id": msg_id,
                        "session_id": session_id,
                        "detail": "Flow response queued"
                    }
                else:
                    text_body = ""
            else:
                text_body = message_data.get("text", {}).get("body", "").strip()

            if not text_body:
                return {"status": "ok", "detail": "Empty message body"}



            if msg_type == "interactive":
                background_tasks.add_task(process_and_send_reply, session_id, from_number, msg_id, text_body, interactive_id)
                return {
                    "status": "success",
                    "message_id": msg_id,
                    "session_id": session_id
                }

            result = _aggregator.add(from_number, text_body, metadata={"msg_id": msg_id, "session_id": session_id})
            if result is not None:
                background_tasks.add_task(process_and_send_reply, session_id, from_number, msg_id, result)

            return {
                "status": "success",
                "message_id": msg_id,
                "session_id": session_id
            }

        # 2. Voice/Audio Message flow
        elif msg_type in ["audio", "voice"]:
            audio_data = message_data.get("audio") or message_data.get("voice") or {}
            # Queued after the typing indicator task: Meta gets 200 immediately and the
            # patient sees "typing..." before download/transcription begins.
            background_tasks.add_task(process_voice_reply, session_id, from_number, msg_id, audio_data)
            return {
                "status": "success",
                "message_id": msg_id,
                "session_id": session_id,
                "detail": "Voice message queued"
            }

        return {"status": "ok", "detail": f"Unsupported message type: {msg_type}"}

    except Exception as e:
        print("[ERROR] Exception occurred while processing incoming webhook message:")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Internal processing error: {str(e)}")
