"""
Books the appointment of a verified Razorpay payment (Test Mode, WhatsApp new appointments).

The webhook marks the payment SUCCESS and then calls on_payment_confirmed(); the reconcile
job (reconcile_paid_unbooked_payments) retries payments whose booking did not finish.

Rules:
- One booking per payment. The payments row is locked FOR UPDATE while booking, and the
  appointment is linked (payments.appointment_id) in that same transaction, so a second or
  concurrent call waits and then finds the appointment already there.
- A paid payment is never lost: when the slot is gone or booking keeps failing, the payment
  is marked booking_status = 'FAILED' and, in the same transaction, a full refund is queued
  and staff are alerted (razorpay_refund_service). After the commit the patient is told in the
  channel of the checkout and the refund is sent to Razorpay.
- Messages, conversation state and the bill sync run after the commit; their failure never
  undoes the booking.

Bills and reschedule balances are not paid online yet: only checkout_context type
NEW_APPOINTMENT is booked here. Logs hold ids and error codes only, never patient details.
"""
import json
import logging
import os

import psycopg2.extras

import db_config
from services import razorpay_refund_service

logger = logging.getLogger(__name__)

GATEWAY = "razorpay"
NEW_APPOINTMENT = "NEW_APPOINTMENT"

BOOKED, RETRY, FAILED = "BOOKED", "RETRY", "FAILED"  # payments.booking_status

# on_payment_confirmed() results
OUTCOME_BOOKED = "booked"
OUTCOME_ALREADY_BOOKED = "already_booked"
OUTCOME_RETRY = "retry"
OUTCOME_FAILED = "failed"
OUTCOME_SKIPPED = "skipped"
OUTCOME_NOT_FOUND = "not_found"
OUTCOME_ERROR = "error"

MAX_BOOKING_ATTEMPTS = int(os.getenv("RAZORPAY_MAX_BOOKING_ATTEMPTS", "5"))
RECONCILE_BATCH_SIZE = 20

SLOT_UNAVAILABLE = "APPOINTMENT_SLOT_UNAVAILABLE"
# Errors that may pass on their own (database, network). Every other booking error is a
# business rule (slot taken, past time, doctor not working...) and will not change on retry.
TRANSIENT_ERRORS = {"UNKNOWN_ERROR", "BOOKING_ID_GENERATION_FAILED", "PATIENT_RESOLUTION_FAILED"}
REQUIRED_FIELDS = ("patient_id", "doctor_id", "department_id", "appointment_date", "appointment_time")
PLACEHOLDER_NUMBER = "919999999999"
APP_CONVERSATION_PREFIX = "APP_"  # conversation codes of the mobile app chat (chat_adapter)


# ─── Database ──────────────────────────────────────────────────────────────────

def _lock_payment(cur, payment_id: int):
    cur.execute(
        """
        SELECT id, payment_reference, patient_id, appointment_id, amount, currency,
               payment_status, payment_method, gateway, gateway_payment_id,
               checkout_context, booking_status, booking_attempts,
               (SELECT patient_code FROM patients WHERE id = payments.patient_id) AS patient_code
        FROM payments WHERE id = %s FOR UPDATE
        """,
        (payment_id,),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _set_booking(cur, payment_id: int, status: str, attempts: int, error, appointment_id=None) -> None:
    cur.execute(
        """
        UPDATE payments
        SET booking_status = %s, booking_attempts = %s, booking_error = %s,
            appointment_id = COALESCE(%s, appointment_id),
            booking_updated_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
        WHERE id = %s
        """,
        (status, attempts, error, appointment_id, payment_id),
    )
    if cur.rowcount != 1:
        raise RuntimeError("Payment row could not be updated.")


def _find_own_appointment(cur, payment_id: int, patient_id: int, ctx: dict):
    """
    An active appointment for exactly this patient, doctor, date and time that no other
    successful payment has paid for. It is what an earlier attempt booked if the process
    stopped before linking it, or the same slot booked another way: linked instead of
    reporting the slot as gone.
    """
    cur.execute(
        """
        SELECT a.id, a.booking_id
        FROM appointments a
        WHERE a.patient_id = %s AND a.doctor_id = %s
          AND a.appointment_date = %s::date AND a.appointment_time = %s::time
          AND a.status NOT IN ('CANCELLED', 'RESCHEDULED')
          AND NOT EXISTS (
              SELECT 1 FROM payments p
              WHERE p.appointment_id = a.id AND p.payment_status = 'SUCCESS' AND p.id <> %s
          )
        ORDER BY a.id DESC LIMIT 1
        """,
        (patient_id, int(ctx["doctor_id"]), str(ctx["appointment_date"]), str(ctx["appointment_time"]), payment_id),
    )
    row = cur.fetchone()
    return {"appointment_id": row["id"], "booking_id": row["booking_id"]} if row else None


def _record_exception(payment_id: int, error_name: str):
    """Counts an attempt that raised, so a repeating error stops at MAX_BOOKING_ATTEMPTS.
    Returns the follow-up for _after_failed() when that was the last attempt, else None."""
    follow_up = None
    conn = db_config.get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                UPDATE payments
                SET booking_attempts = COALESCE(booking_attempts, 0) + 1,
                    booking_status = CASE WHEN COALESCE(booking_attempts, 0) + 1 >= %s
                                          THEN 'FAILED' ELSE 'RETRY' END,
                    booking_error = %s,
                    booking_updated_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE id = %s AND appointment_id IS NULL
                  AND (booking_status IS NULL OR booking_status = 'RETRY')
                RETURNING booking_status, booking_attempts
                """,
                (MAX_BOOKING_ATTEMPTS, f"EXCEPTION:{error_name}"[:200], payment_id),
            )
            row = cur.fetchone()
            if row and row["booking_status"] == FAILED:
                attempts = row["booking_attempts"]
                payment = _lock_payment(cur, payment_id)
                follow_up = _failed(cur, payment, _context(payment), f"EXCEPTION:{error_name}", attempts)
        conn.commit()
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        logger.error("Razorpay booking: could not record the failed attempt for payment %s (%s)",
                     payment_id, type(e).__name__)
        return None
    finally:
        conn.close()
    return follow_up


def _failed(cur, row: dict, ctx: dict, error: str, attempts: int) -> dict:
    """Queues the refund and the staff alert of a booking that failed for good, in the transaction
    that marks it FAILED. Returns the follow-up for _after_failed()."""
    refund_id = razorpay_refund_service.open_auto_refund(
        cur, row["id"], razorpay_refund_service.BOOKING_FAILED_REASON, f"booking failed ({error})")
    return {"kind": FAILED, "row": row, "ctx": ctx, "error": error, "attempts": attempts, "refund_id": refund_id}


# ─── Booking ───────────────────────────────────────────────────────────────────

def _context(row: dict) -> dict:
    ctx = row.get("checkout_context") or {}
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx)
        except ValueError:
            ctx = {}
    return ctx if isinstance(ctx, dict) else {}


def _booking_patient_id(ctx: dict) -> int:
    """The patient the appointment is for: the account holder or the saved dependent."""
    dependent = ctx.get("dependent") or None
    if not dependent:
        return int(ctx["patient_id"])
    if dependent.get("patient_id"):
        return int(dependent["patient_id"])
    from agent.agent_service import resolve_or_create_child_patient
    return int(resolve_or_create_child_patient(
        parent_patient_id=int(ctx["patient_id"]),
        child_name=dependent.get("name"),
        dob_str=dependent.get("date_of_birth"),
        gender=dependent.get("gender"),
        email=dependent.get("email"),
        relationship=dependent.get("relationship") or "CHILD",
    ))


def _book(payment_id: int, ctx: dict) -> dict:
    """Books through the normal booking tool (CONFIRMED, notification row, emails). The bill
    sync is left to the caller: it writes this payments row, which is locked here."""
    from agent import tool_registry
    try:
        patient_id = _booking_patient_id(ctx)
    except Exception as e:
        logger.warning("Razorpay booking: patient lookup failed for payment %s (%s)", payment_id, type(e).__name__)
        return {"success": False, "error_code": "PATIENT_RESOLUTION_FAILED"}
    res = tool_registry.tool_book_appointment(
        conversation_code=ctx.get("conversation_code") or f"RAZORPAY_PAYMENT_{payment_id}",
        patient_id=patient_id,
        doctor_id=int(ctx["doctor_id"]),
        department_id=int(ctx["department_id"]),
        date_str=str(ctx["appointment_date"]),
        time_str=str(ctx["appointment_time"]),
        reason=ctx.get("reason") or "General Consultation",
        user_id=None,
        payment_id=payment_id,
        sync_billing=False,
    )
    res["patient_id"] = patient_id
    return res


def _book_locked(cur, payment_id: int):
    """Runs with the payments row locked. Returns (outcome, follow-up or None)."""
    row = _lock_payment(cur, payment_id)
    if not row:
        logger.warning("Razorpay booking: payment %s not found", payment_id)
        return OUTCOME_NOT_FOUND, None
    if row["appointment_id"]:
        return OUTCOME_ALREADY_BOOKED, None
    if str(row["payment_status"] or "").upper() != "SUCCESS" or row["gateway"] != GATEWAY:
        logger.warning("Razorpay booking: payment %s is not a paid Razorpay payment; nothing booked", payment_id)
        return OUTCOME_SKIPPED, None
    if row["booking_status"] == FAILED:
        return OUTCOME_SKIPPED, None

    ctx = _context(row)
    if ctx.get("type") != NEW_APPOINTMENT:
        logger.warning("Razorpay booking: payment %s has no new-appointment checkout; nothing booked", payment_id)
        return OUTCOME_SKIPPED, None

    attempts = (row["booking_attempts"] or 0) + 1
    if not all(ctx.get(k) for k in REQUIRED_FIELDS):
        _set_booking(cur, payment_id, FAILED, attempts, "MISSING_BOOKING_DETAILS")
        return OUTCOME_FAILED, _failed(cur, row, ctx, "MISSING_BOOKING_DETAILS", attempts)

    res = _book(payment_id, ctx)
    booked = None
    if res.get("success"):
        data = res.get("data") or {}
        booked = {"appointment_id": data["appointment_id"], "booking_id": data.get("booking_id")}
    else:
        code = res.get("error_code") or "UNKNOWN_ERROR"
        if code == SLOT_UNAVAILABLE and res.get("patient_id"):
            booked = _find_own_appointment(cur, payment_id, res["patient_id"], ctx)
            if booked:
                logger.warning("Razorpay booking: payment %s linked to existing appointment %s for the same "
                               "patient and slot", payment_id, booked["appointment_id"])

    if booked:
        _set_booking(cur, payment_id, BOOKED, attempts, None, appointment_id=booked["appointment_id"])
        return OUTCOME_BOOKED, {"kind": BOOKED, "row": row, "ctx": ctx, **booked}

    if code in TRANSIENT_ERRORS and attempts < MAX_BOOKING_ATTEMPTS:
        _set_booking(cur, payment_id, RETRY, attempts, code)
        logger.warning("Razorpay booking: payment %s attempt %s failed (%s); will retry", payment_id, attempts, code)
        return OUTCOME_RETRY, None

    _set_booking(cur, payment_id, FAILED, attempts, code)
    return OUTCOME_FAILED, _failed(cur, row, ctx, code, attempts)


def on_payment_confirmed(payment_id: int) -> str:
    """
    Book the appointment saved with a paid Razorpay payment. Idempotent: does nothing when
    the payment already has an appointment, is not paid, or its booking already failed.
    Returns one of the OUTCOME_* values.
    """
    conn = db_config.get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            outcome, follow_up = _book_locked(cur, payment_id)
        conn.commit()
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        conn.close()
        logger.error("Razorpay booking: attempt for payment %s raised %s", payment_id, type(e).__name__)
        follow_up = _record_exception(payment_id, type(e).__name__)
        if follow_up:
            _after_failed(payment_id, follow_up)
        return OUTCOME_ERROR
    conn.close()

    logger.info("Razorpay booking: payment %s -> %s", payment_id, outcome)
    if follow_up and follow_up["kind"] == BOOKED:
        _after_booked(payment_id, follow_up)
    elif follow_up and follow_up["kind"] == FAILED:
        _after_failed(payment_id, follow_up)
    return outcome


# ─── After commit: bill, WhatsApp, conversation ───────────────────────────────

def _log_staff_failure(payment_id: int, error: str, attempts, refund_id) -> None:
    logger.error(
        "RAZORPAY_BOOKING_FAILED payment=%s reason=%s attempts=%s: payment received but the appointment "
        "was NOT booked. %s",
        payment_id, error, attempts,
        f"Automatic refund {refund_id} started." if refund_id else "Staff: refund it manually.",
    )


def _amount_text(amount) -> str:
    try:
        from services.payment_gateway_service import rupees_to_paise
        rupees, paise = divmod(rupees_to_paise(amount), 100)
        return f"₹{rupees}.{paise:02d}" if paise else f"₹{rupees}"
    except Exception:
        return f"₹{amount}"


def _whatsapp_number(ctx: dict):
    """The number the patient checked out from: the conversation saved with the checkout."""
    code = ctx.get("conversation_code")
    if not code:
        return None
    number = None
    conn = db_config.get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT whatsapp_number FROM conversations WHERE conversation_code = %s", (code,))
            row = cur.fetchone()
            number = row[0] if row else None
    finally:
        conn.close()
    if not number or str(number).lstrip("+") == PLACEHOLDER_NUMBER:
        from utils.phone_utils import extract_whatsapp_number
        number = extract_whatsapp_number(code)
    return number if number and str(number).lstrip("+") != PLACEHOLDER_NUMBER else None


def _push_to_app(patient_id) -> bool:
    """Mobile app: the text itself is in the app's chat. The lock screen shows no payment details."""
    from mobile_api.services import db, push_notifications
    if not patient_id or not push_notifications.enabled():
        return False
    with db.transaction() as cur:
        tokens = push_notifications.recipients(cur, int(patient_id))
    return push_notifications.deliver([
        {"to": t, "body": "There is an update about your payment. Open the chat to read it.",
         "data": {"type": "PAYMENT_UPDATE"}, "sound": "default", "priority": "high",
         "channelId": push_notifications.ANDROID_CHANNEL} for t in tokens]) > 0


def _is_app_conversation(code) -> bool:
    return str(code or "").startswith(APP_CONVERSATION_PREFIX)


def _send(payment_id: int, ctx: dict, text: str, buttons: list) -> bool:
    """Tells the patient in the channel of the checkout: a push for the mobile app (the text goes
    to its chat through _save_conversation), else a WhatsApp message. Never raises."""
    try:
        if _is_app_conversation(ctx.get("conversation_code")):
            return _push_to_app(ctx.get("patient_id"))
        number = _whatsapp_number(ctx)
        if not number:
            logger.warning("Razorpay booking: no WhatsApp number for payment %s; message not sent", payment_id)
            return False
        from voice import whatsapp_client
        result = whatsapp_client.send_button_message(number, text, buttons)
        if not (isinstance(result, dict) and result.get("success")):
            logger.warning("Razorpay booking: WhatsApp message for payment %s was not sent", payment_id)
            return False
        return True
    except Exception as e:
        logger.warning("Razorpay booking: WhatsApp message for payment %s failed (%s)", payment_id, type(e).__name__)
        return False


def _save_conversation(payment_id: int, ctx: dict, text: str, buttons: list, booking_id=None) -> None:
    """Records the message in the conversation and moves it out of AWAITING_PAYMENT, if the
    conversation is still on this payment. Never raises."""
    code = ctx.get("conversation_code")
    if not code:
        return
    try:
        from agent import state_manager
        from agent.agent_service import log_message_to_db
        state = state_manager.get_conversation_state(code)
        if str(state.get("payment_id")) == str(payment_id):
            state["payment_status"] = "SUCCESS"
            state["interactive_buttons"] = buttons
            if booking_id:
                state["conversation_state"] = "BOOKING_COMPLETED"
                state["booking_id"] = booking_id
                state["confirmation_pending"] = False
                state.setdefault("entities", {})["booking_id"] = booking_id
            else:
                state["conversation_state"] = None
        lang = state.get("language") or ctx.get("language") or "ENGLISH"
        log_message_to_db(code, "AI_AGENT", text, lang, "BOOK_APPOINTMENT", state)
    except Exception as e:
        logger.warning("Razorpay booking: conversation state for payment %s not saved (%s)", payment_id, type(e).__name__)


def confirmation_text(row: dict, appt: dict, language: str) -> str:
    """Booking confirmation for a paid Razorpay payment: the usual card plus the amount paid."""
    from agent import language_service
    from agent.agent_service import format_time_12h
    card = language_service.format_booking_success_card({
        "payment_reference": row.get("payment_reference"),
        "transaction_reference": row.get("gateway_payment_id"),
        "patient_name": appt.get("patient_name"),
        "patient_code": row.get("patient_code"),
        "reason": appt.get("patient_reason"),
        "department": appt.get("department_name"),
        "doctor": appt.get("doctor_name"),
        "date": str(appt.get("appointment_date") or ""),
        "time": format_time_12h(str(appt.get("appointment_time") or "")[:5]),
        "booking_id": appt.get("booking_id"),
    }, language)
    return f"{card}\nAmount paid: {_amount_text(row.get('amount'))}"


REFUND_STARTED_TEXT = ("A full refund has been started automatically. We'll message you here once it is processed; "
                       "your bank may then take a few working days to show it.")
REFUND_BY_STAFF_TEXT = "The hospital will contact you to arrange a refund."


def booking_failed_text(row: dict, ctx: dict, refund_started: bool = True) -> str:
    slot = ""
    try:
        from agent.agent_service import format_time_12h, resolve_doctor_details
        doctor = (resolve_doctor_details(int(ctx["doctor_id"])) or {}).get("name") if ctx.get("doctor_id") else None
        parts = [p for p in (doctor, ctx.get("appointment_date"),
                             format_time_12h(ctx["appointment_time"]) if ctx.get("appointment_time") else None) if p]
        slot = f" ({', '.join(str(p) for p in parts)})" if parts else ""
    except Exception:
        pass
    return (
        f"We received your payment of {_amount_text(row.get('amount'))}, but the slot you chose{slot} is no longer "
        f"available, so your appointment could not be booked.\n\n"
        f"{REFUND_STARTED_TEXT if refund_started else REFUND_BY_STAFF_TEXT}\n"
        f"Payment Ref: {row.get('payment_reference') or '-'}"
    )


def _success_buttons(language: str) -> list:
    from agent import language_service
    return [language_service.get_translated_button(b, language)
            for b in ("btn_my_appts", "btn_my_reports", "btn_hosp_info")]


def _after_booked(payment_id: int, info: dict) -> None:
    row, ctx = info["row"], info["ctx"]
    try:
        from services import patient_360_service
        sync = patient_360_service.ensure_appointment_bill_and_payment(
            appointment_id=info["appointment_id"],
            payment_id=payment_id,
            amount=float(row["amount"]) if row.get("amount") is not None else None,
            transaction_reference=row.get("gateway_payment_id"),
            payment_method=row.get("payment_method") or "UPI",
        )
        if not (isinstance(sync, dict) and sync.get("success")):
            logger.error("Razorpay booking: bill sync failed for payment %s appointment %s; staff should check the bill",
                         payment_id, info["appointment_id"])
    except Exception as e:
        logger.error("Razorpay booking: bill sync for payment %s raised %s", payment_id, type(e).__name__)

    language = ctx.get("language") or "ENGLISH"
    try:
        from agent.agent_service import fetch_appointment_details_by_booking_id
        appt = fetch_appointment_details_by_booking_id(info["booking_id"]) if info.get("booking_id") else None
    except Exception as e:
        logger.warning("Razorpay booking: appointment lookup for payment %s failed (%s)", payment_id, type(e).__name__)
        appt = None
    if not appt:
        appt = {"booking_id": info.get("booking_id"), "appointment_date": ctx.get("appointment_date"),
                "appointment_time": ctx.get("appointment_time"), "patient_reason": ctx.get("reason")}
    try:
        text = confirmation_text(row, appt, language)
        buttons = _success_buttons(language)
    except Exception as e:
        logger.warning("Razorpay booking: confirmation text for payment %s failed (%s)", payment_id, type(e).__name__)
        text, buttons = f"✅ Your appointment is confirmed. Booking ID: {info.get('booking_id')}", []
    _send(payment_id, ctx, text, buttons)
    _save_conversation(payment_id, ctx, text, buttons, booking_id=info.get("booking_id"))


def _after_failed(payment_id: int, info: dict) -> None:
    row, ctx = info["row"], info["ctx"]
    refund_id = info["refund_id"]
    _log_staff_failure(payment_id, info["error"], info["attempts"], refund_id)
    text = booking_failed_text(row, ctx, refund_started=bool(refund_id))
    buttons = [{"id": "btn_book_appt", "title": "Book Appointment"}, {"id": "btn_main_menu", "title": "Main Menu"}]
    _send(payment_id, ctx, text, buttons)
    _save_conversation(payment_id, ctx, text, buttons)
    if refund_id:
        try:
            razorpay_refund_service.submit_refund(refund_id)
        except Exception as e:
            logger.error("Razorpay booking: refund %s raised %s; the reconcile job will retry",
                         refund_id, type(e).__name__)


def notify_patient(payment_id: int, conversation_code, text: str) -> None:
    """A payment message outside the booking flow (refunds): sent in the channel of the
    conversation and added to it, without changing its state. Never raises."""
    if not conversation_code:
        logger.warning("Razorpay: no conversation for payment %s; the patient was not told", payment_id)
        return
    patient_id = None
    if _is_app_conversation(conversation_code):
        parts = str(conversation_code).split("_")  # APP_<phone>_<patient id>_...
        patient_id = parts[2] if len(parts) > 2 and parts[2].isdigit() else None
    _send(payment_id, {"conversation_code": conversation_code, "patient_id": patient_id}, text,
          [{"id": "btn_main_menu", "title": "Main Menu"}])
    try:
        from agent import state_manager
        from agent.agent_service import log_message_to_db
        state = state_manager.get_conversation_state(conversation_code)
        log_message_to_db(conversation_code, "AI_AGENT", text, state.get("language") or "ENGLISH",
                          "BILLING_AND_PAYMENTS", state)
    except Exception as e:
        logger.warning("Razorpay: message for payment %s not saved (%s)", payment_id, type(e).__name__)


# ─── Reconcile ─────────────────────────────────────────────────────────────────

def find_paid_unbooked_payments(limit: int = RECONCILE_BATCH_SIZE) -> list:
    """Paid Razorpay new-appointment payments with no appointment, not failed, under the attempt limit."""
    conn = db_config.get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id FROM payments
                WHERE gateway = %s AND payment_status = 'SUCCESS' AND appointment_id IS NULL
                  AND (booking_status IS NULL OR booking_status = 'RETRY')
                  AND COALESCE(booking_attempts, 0) < %s
                  AND checkout_context ->> 'type' = %s
                ORDER BY id
                LIMIT %s
                """,
                (GATEWAY, MAX_BOOKING_ATTEMPTS, NEW_APPOINTMENT, limit),
            )
            ids = [r[0] for r in cur.fetchall()]
        conn.rollback()
        return ids
    finally:
        conn.close()


def reconcile_paid_unbooked_payments(limit: int = RECONCILE_BATCH_SIZE) -> dict:
    """Runs on_payment_confirmed for each paid but unbooked payment. Safe to run at any time."""
    ids = find_paid_unbooked_payments(limit)
    results = {}
    for payment_id in ids:
        try:
            results[payment_id] = on_payment_confirmed(payment_id)
        except Exception as e:
            logger.error("Razorpay reconcile: payment %s raised %s", payment_id, type(e).__name__)
            results[payment_id] = OUTCOME_ERROR
    if ids:
        logger.info("Razorpay reconcile: %s payment(s) checked: %s", len(ids), results)
    return {"checked": len(ids), "results": results}
