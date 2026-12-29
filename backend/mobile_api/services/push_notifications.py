"""Appointment push notifications for the mobile app: what is sent, to whom, and when.

The lock screen can be read by anyone. A notification therefore names only the time and the
doctor's surname: never the patient, a diagnosis or the reason for the visit. Its data carries
only `type` and `booking_id`; the app loads the rest after signing in.

Never log push tokens, phone numbers, names or message text.
"""
import logging
import os
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from mobile_api.services import db, hospital_time, patient_scope, push_sender, repo

logger = logging.getLogger("mobile_api")

BOOKING_CONFIRMED = "BOOKING_CONFIRMED"
APPOINTMENT_RESCHEDULED = "APPOINTMENT_RESCHEDULED"
APPOINTMENT_CANCELLED = "APPOINTMENT_CANCELLED"
REMINDER_24H = "REMINDER_24H"
REMINDER_2H = "REMINDER_2H"
EVENTS = (BOOKING_CONFIRMED, APPOINTMENT_RESCHEDULED, APPOINTMENT_CANCELLED)
REMINDERS = (REMINDER_24H, REMINDER_2H)

# The `type` in the payload. Both reminders are the same thing to the app.
_PAYLOAD_TYPES = {REMINDER_24H: "APPOINTMENT_REMINDER", REMINDER_2H: "APPOINTMENT_REMINDER"}
_HEADLINES = {
    BOOKING_CONFIRMED: "Appointment confirmed",
    APPOINTMENT_RESCHEDULED: "Appointment rescheduled to",
    APPOINTMENT_CANCELLED: "Appointment cancelled",
    REMINDER_24H: "Appointment reminder",
    REMINDER_2H: "Appointment reminder",
}

ANDROID_CHANNEL = "appointments"  # the app creates this channel
RECEIPT_DELAY = timedelta(minutes=15)  # Expo: receipts are usually ready within 15 minutes
RECEIPT_MAX_AGE = timedelta(hours=24)  # Expo keeps them for 24 hours
RECEIPTS_PER_RUN = 3000


def _now() -> datetime:
    return datetime.now(timezone.utc)


def enabled() -> bool:
    """MOBILE_PUSH_ENABLED=false stops all sending (default: on)."""
    return (os.getenv("MOBILE_PUSH_ENABLED") or "true").strip().lower() not in ("false", "0", "no", "off")


# ─── Text ────────────────────────────────────────────────────────────────────

def doctor_surname(appointment: Dict[str, Any]) -> Optional[str]:
    surname = (appointment.get("doctor_last_name") or "").strip()
    if not surname:
        words = (appointment.get("doctor_display_name") or "").replace("Dr.", " ").split()
        words = [w for w in words if w.lower().strip(".") != "dr"]
        surname = words[-1] if words else ""
    surname = surname.strip(" .,")
    return surname or None


def _when(day: date, at, today: date) -> str:
    clock = at.strftime("%H:%M")
    if day == today:
        return f"today at {clock}"
    if day == today + timedelta(days=1):
        return f"tomorrow at {clock}"
    return f"on {day.strftime('%a')} {day.day} {day.strftime('%b')} at {clock}"


def message_text(kind: str, appointment: Dict[str, Any], today: date) -> str:
    """For example "Appointment reminder: tomorrow at 10:30 with Dr. Rao"."""
    surname = doctor_surname(appointment)
    doctor = f"Dr. {surname}" if surname else "your doctor"
    when = _when(appointment["date"], appointment["time"], today)
    if kind == APPOINTMENT_RESCHEDULED:
        return f"{_HEADLINES[kind]} {when} with {doctor}"
    return f"{_HEADLINES[kind]}: {when} with {doctor}"


def build_message(token: str, kind: str, appointment: Dict[str, Any], today: date) -> Dict[str, Any]:
    return {
        "to": token,
        "body": message_text(kind, appointment, today),
        "data": {"type": _PAYLOAD_TYPES.get(kind, kind), "booking_id": appointment["booking_id"]},
        "sound": "default",
        "priority": "high",
        "channelId": ANDROID_CHANNEL,
    }


# ─── Recipients and delivery ─────────────────────────────────────────────────

def recipients(cur, patient_id: int) -> List[str]:
    """Tokens of the accounts that may see this patient and have notifications on. Each account's access
    is checked with the same rule as the API, so a token never gets another family's appointments."""
    by_phone: Dict[str, List[str]] = {}
    for row in repo.push_targets(cur, patient_id):
        by_phone.setdefault(row["phone"], []).append(row["token"])
    tokens: List[str] = []
    for phone, phone_tokens in by_phone.items():
        if patient_id in patient_scope.load_account_patients(phone, cur=cur).ids:
            tokens.extend(t for t in phone_tokens if t not in tokens)
    return tokens


def deliver(messages: List[Dict[str, Any]]) -> int:
    """Sends, keeps the tickets to read their receipts later, and deletes tokens of removed apps.
    Returns how many messages the push service accepted."""
    if not messages:
        return 0
    tickets = push_sender.send(messages)
    accepted, gone = [], []
    for message, ticket in zip(messages, tickets):
        if ticket.get("status") == "ok" and ticket.get("id"):
            accepted.append((str(ticket["id"]), message["to"]))
        elif push_sender.is_device_not_registered(ticket):
            gone.append(message["to"])
    with db.transaction() as cur:
        repo.push_tickets_add(cur, accepted, _now())
        for token in gone:
            repo.device_delete(cur, token)
    failed = len(messages) - len(accepted)
    if failed:
        logger.info("Push: %d of %d not accepted, %d tokens removed", failed, len(messages), len(gone))
    return len(accepted)


def check_receipts(now: Optional[datetime] = None) -> int:
    """Reads the receipts of earlier sends. Deletes tokens the push service no longer knows. Returns how many."""
    now = now or _now()
    with db.transaction() as cur:
        repo.push_tickets_expire(cur, now - RECEIPT_MAX_AGE)
        due = repo.push_tickets_due(cur, now - RECEIPT_DELAY, RECEIPTS_PER_RUN)
    if not due:
        return 0
    found = push_sender.receipts([row["ticket_id"] for row in due])
    gone = {row["token"] for row in due if push_sender.is_device_not_registered(found.get(row["ticket_id"], {}))}
    with db.transaction() as cur:
        for token in gone:
            repo.device_delete(cur, token)
        repo.push_tickets_delete(cur, [ticket_id for ticket_id in found])
    if gone:
        logger.info("Push: %d tokens removed after their receipts", len(gone))
    return len(gone)


# ─── Events: booked, rescheduled, cancelled ──────────────────────────────────

def send_event(kind: str, appointment_id: int) -> int:
    """Returns how many messages the push service accepted."""
    if kind not in EVENTS:
        raise ValueError("unknown notification kind")
    with db.transaction() as cur:
        appointment = repo.push_appointment(cur, appointment_id)
        if appointment is None:
            return 0
        if kind == APPOINTMENT_RESCHEDULED:
            # Committed before any reminder run can read the new time and find them already sent.
            repo.notification_forget(cur, appointment["booking_id"], list(REMINDERS))
        tokens = recipients(cur, appointment["patient_id"])
    today = hospital_time.today()
    return deliver([build_message(t, kind, appointment, today) for t in tokens])


def _send_event_quietly(kind: str, appointment_id: int) -> None:
    try:
        send_event(kind, appointment_id)
    except Exception as error:  # a push must never break or slow down a booking
        logger.warning("Push %s not sent (%s)", kind, type(error).__name__)


def appointment_changed(kind: str, appointment_id: int) -> None:
    """Called after the change is committed. Sends in the background and never raises."""
    if not enabled():
        return
    try:
        threading.Thread(target=_send_event_quietly, args=(kind, appointment_id), daemon=True).start()
    except Exception as error:
        logger.warning("Push %s not started (%s)", kind, type(error).__name__)


# ─── Reminders ───────────────────────────────────────────────────────────────

def _local(moment: Optional[datetime]) -> Optional[datetime]:
    """A stored timestamp as naive hospital-local time."""
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(hospital_time.hospital_zone()).replace(tzinfo=None)


def due_reminder(appointment: Dict[str, Any], local_now: datetime) -> Optional[str]:
    """Which reminder is due now, if any. A reminder is only for appointments booked before its time:
    an appointment booked 5 hours ahead gets the 2-hour reminder only. When the 2-hour one is due,
    a 24-hour one that was missed is not sent any more."""
    at = datetime.combine(appointment["date"], appointment["time"])
    if local_now >= at:
        return None
    created = _local(appointment.get("created_at"))
    for kind, before in ((REMINDER_2H, timedelta(hours=2)), (REMINDER_24H, timedelta(hours=24))):
        if local_now >= at - before:
            return kind if created is None or created < at - before else None
    return None


def run_reminders(now: Optional[datetime] = None) -> int:
    """One run of the reminder job. Safe to run again, and in two processes at once: each reminder is
    claimed in notification_log (unique on booking id and kind) and committed before it is sent.
    Returns how many messages the push service accepted."""
    now = now or _now()
    local_now = now.astimezone(hospital_time.hospital_zone()).replace(tzinfo=None)
    today = local_now.date()
    with db.transaction() as cur:
        candidates = repo.push_reminder_candidates(cur, local_now, local_now + timedelta(hours=24))
    accepted = 0
    for appointment in candidates:
        kind = due_reminder(appointment, local_now)
        if kind is None:
            continue
        with db.transaction() as cur:
            tokens = recipients(cur, appointment["patient_id"])
            if not tokens:
                continue
            if not repo.notification_claim(cur, appointment["booking_id"], kind, now):
                continue  # sent before, or by another process
        messages = [build_message(t, kind, appointment, today) for t in tokens]
        try:
            sent = deliver(messages)
        except Exception:
            with db.transaction() as cur:
                repo.notification_forget(cur, appointment["booking_id"], [kind])
            raise
        if sent == 0:
            with db.transaction() as cur:
                repo.notification_forget(cur, appointment["booking_id"], [kind])
        accepted += sent
    return accepted


def run_job(now: Optional[datetime] = None) -> Tuple[int, int]:
    """The 5-minute job: reminders, then receipts. Returns (accepted, tokens removed)."""
    if not enabled():
        return 0, 0
    return run_reminders(now), check_receipts(now)
