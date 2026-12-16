"""Appointments for an account (contract #15-19).

All writes go through the shared appointment_service, so the app, WhatsApp and the dashboard
follow the same booking rules.
"""
import hashlib
import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import appointment_service
from mobile_api.errors import (
    ALREADY_CANCELLED, CANNOT_RESCHEDULE, DOCTOR_UNAVAILABLE, FORBIDDEN_PATIENT, INTERNAL_ERROR, NOT_FOUND,
    SLOT_IN_PAST, SLOT_TAKEN, VALIDATION_ERROR, MobileError,
)
from mobile_api.services import db, doctor_service, hospital_time, patient_scope, repo

logger = logging.getLogger("mobile_api")

BOOKING_SOURCE = "MOBILE_APP"
IDEMPOTENCY_TTL = timedelta(hours=24)
MAX_LISTED = 200
_OPEN_STATUSES = ("CONFIRMED", "BOOKED")

_PATIENT_NOT_FOUND = (404, NOT_FOUND, "Patient not found")
_APPOINTMENT_NOT_FOUND = (404, NOT_FOUND, "Appointment not found")
_SLOT_IN_PAST = (400, SLOT_IN_PAST, "This time has already passed. Please choose another")
_DOCTOR_UNAVAILABLE = (409, DOCTOR_UNAVAILABLE, "This doctor is not available for appointments")
_NOT_A_SLOT = (409, DOCTOR_UNAVAILABLE, "The doctor is not available at this date and time")
_ALREADY_CANCELLED = (409, ALREADY_CANCELLED, "This appointment is already cancelled")
_CANNOT_CANCEL = (422, VALIDATION_ERROR, "This appointment can no longer be cancelled")
_CANNOT_RESCHEDULE = (409, CANNOT_RESCHEDULE, "This appointment can no longer be rescheduled")
_REASON_REQUIRED = (422, VALIDATION_ERROR, "reason: must not be empty")

# appointment_service error code -> (HTTP status, contract code, message)
_SERVICE_ERRORS = {
    "APPOINTMENT_SLOT_UNAVAILABLE": (409, SLOT_TAKEN, "This slot is no longer available"),
    "APPOINTMENT_DATE_PAST": _SLOT_IN_PAST,
    "PATIENT_NOT_FOUND": _PATIENT_NOT_FOUND,
    "PATIENT_INACTIVE": (403, FORBIDDEN_PATIENT, "You cannot access this patient"),
    "DOCTOR_NOT_FOUND": _DOCTOR_UNAVAILABLE,
    "DOCTOR_INACTIVE": _DOCTOR_UNAVAILABLE,
    "DOCTOR_DEPARTMENT_MISMATCH": _DOCTOR_UNAVAILABLE,
    "DEPARTMENT_NOT_FOUND": _DOCTOR_UNAVAILABLE,
    "DEPARTMENT_INACTIVE": _DOCTOR_UNAVAILABLE,
    "DOCTOR_NOT_AVAILABLE": _NOT_A_SLOT,
    "INVALID_APPOINTMENT_SLOT": _NOT_A_SLOT,
    "APPOINTMENT_NOT_FOUND": _APPOINTMENT_NOT_FOUND,
    "APPOINTMENT_ALREADY_CANCELLED": _ALREADY_CANCELLED,
    "APPOINTMENT_ALREADY_COMPLETED": _CANNOT_CANCEL,
    "APPOINTMENT_CANCELLED_CANNOT_RESCHEDULE": _CANNOT_RESCHEDULE,
    "APPOINTMENT_COMPLETED_CANNOT_RESCHEDULE": _CANNOT_RESCHEDULE,
    "CANCELLATION_REASON_REQUIRED": _REASON_REQUIRED,
    "RESCHEDULE_REASON_REQUIRED": _REASON_REQUIRED,
    "INVALID_DATE_FORMAT": (422, VALIDATION_ERROR, "date: must be a date in YYYY-MM-DD format"),
    "INVALID_TIME_FORMAT": (422, VALIDATION_ERROR, "time: must be a time in HH:MM format"),
}


def _call(function, *args, **kwargs):
    """Call appointment_service and translate its errors into contract errors."""
    try:
        return function(*args, **kwargs)
    except appointment_service.AppointmentError as error:
        mapped = _SERVICE_ERRORS.get(error.error_code)
        if mapped is None:
            logger.error("Unmapped appointment error %s", error.error_code)
            mapped = (500, INTERNAL_ERROR, "Something went wrong. Please try again.")
        raise MobileError(*mapped) from error


def _now_local() -> datetime:
    """Naive hospital-local time, comparable with the stored appointment date and time."""
    return hospital_time.now().replace(tzinfo=None)


def _is_open(row: Dict[str, Any], now: datetime) -> bool:
    """CONFIRMED/BOOKED and still in the future."""
    return (row["status"] in _OPEN_STATUSES and bool(row["date"]) and row["time"] is not None
            and datetime.combine(row["date"], row["time"]) > now)


def _to_out(row: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    is_open = _is_open(row, now)
    return {
        "booking_id": row["booking_id"],
        "patient_id": row["patient_id"],
        "patient_name": f"{row['first_name'] or ''} {row['last_name'] or ''}".strip() or "Patient",
        "doctor_id": row["doctor_id"],
        "doctor_name": row["doctor_name"],
        "department": row["department"],
        "date": row["date"].isoformat() if row["date"] else None,
        "time": row["time"].strftime("%H:%M") if row["time"] is not None else None,
        "status": row["status"],
        "reason": row["reason"],
        "can_cancel": is_open,
        "can_reschedule": is_open,
    }


def _reject_past(day: date, at: str) -> None:
    # appointment_service compares with the SERVER clock, which may not be in the hospital's timezone.
    if datetime.combine(day, datetime.strptime(at, "%H:%M").time()) <= _now_local():
        raise MobileError(*_SLOT_IN_PAST)


def _load(cur, phone: str, booking_id: str) -> Dict[str, Any]:
    """The appointment, only if its patient belongs to the account."""
    row = repo.appointment_get(cur, booking_id)
    if row is None:
        raise MobileError(*_APPOINTMENT_NOT_FOUND)
    if row["patient_id"] not in patient_scope.load_account_patients(phone, cur=cur).ids:
        raise MobileError(403, FORBIDDEN_PATIENT, "You cannot access this appointment")
    return row


def get_appointment(phone: str, booking_id: str) -> Dict[str, Any]:
    with db.transaction() as cur:
        return _to_out(_load(cur, phone, booking_id), _now_local())


def list_appointments(phone: str, patient_id: Optional[int], scope: str) -> List[Dict[str, Any]]:
    if patient_id is not None:
        patient_scope.assert_patient_access(phone, patient_id)
        ids = [patient_id]
    else:
        ids = sorted(patient_scope.load_account_patients(phone).ids)
    now = _now_local()
    with db.transaction() as cur:
        return [_to_out(r, now) for r in repo.appointments_list(cur, ids, scope, now, MAX_LISTED)]


def _save_insurance(booking_id: str, insurance: str) -> None:
    """The appointment is booked already, so a failure here must not look like a failed booking."""
    try:
        with db.transaction() as cur:
            repo.appointment_set_insurance(cur, booking_id, insurance)
    except Exception as error:
        logger.error("Insurance answer not saved: %s", type(error).__name__)


def _once(phone: str, key: Optional[str], request: List[Any], work: Callable[[Any], str]) -> Tuple[str, bool]:
    """(booking id, whether `work` ran now). `work` gets the cursor and returns the booking id. A repeat with
    the same key gets the first result. Without a key it always runs."""
    request_hash = hashlib.sha256(json.dumps(request).encode()).hexdigest()
    utc_now = datetime.now(timezone.utc)
    expired_before = utc_now - IDEMPOTENCY_TTL
    with db.transaction() as cur:
        if key is None:
            return work(cur), True
        # Held until the booking is recorded, so a simultaneous retry waits here and then finds it.
        repo.lock_phone(cur, phone)
        earlier = repo.idempotency_get(cur, phone, key, expired_before)
        if earlier is not None:
            if earlier["request_hash"] != request_hash:
                raise MobileError(422, VALIDATION_ERROR, "idempotency_key: was already used for another booking")
            return earlier["booking_id"], False
        booking_id = work(cur)
        repo.idempotency_put(cur, phone, key, request_hash, booking_id, utc_now, expired_before)
        return booking_id, True


def book(phone: str, patient_id: int, doctor_id: int, day: date, at: str, reason: Optional[str],
         idempotency_key: str, insurance: Optional[str] = None) -> Tuple[Dict[str, Any], bool]:
    """Returns (appointment, created). Repeating a request with the same key returns the first booking.
    `insurance`: INSURED, SELF_PAY or NOT_SURE; only the chat asks for it."""
    patient_scope.assert_patient_access(phone, patient_id)

    def work(cur):
        return _book(cur, patient_id, doctor_id, day, at, reason)

    booking_id, created = _once(phone, idempotency_key, [patient_id, doctor_id, day.isoformat(), at, reason], work)
    if created:
        doctor_service.forget_available_dates(doctor_id)
    if insurance:  # also on a repeat: the first attempt can have stopped before this
        _save_insurance(booking_id, insurance)
    return get_appointment(phone, booking_id), created


def _book(cur, patient_id: int, doctor_id: int, day: date, at: str, reason: Optional[str], **options: Any) -> str:
    _reject_past(day, at)
    doctor = doctor_service.bookable_doctor(cur, doctor_id)
    return _call(
        appointment_service.book_appointment,
        patient_id=patient_id, doctor_id=doctor_id, department_id=doctor["department_id"],
        date_str=day.isoformat(), time_str=at, patient_reason=reason,
        booking_source=BOOKING_SOURCE, strict=True,
        sync_billing=False,  # nothing was paid in the app, so do not record a payment
        **options)["booking_id"]


def cancel(phone: str, booking_id: str, reason: str) -> Dict[str, Any]:
    with db.transaction() as cur:
        row = _load(cur, phone, booking_id)
    if row["status"] == "CANCELLED":
        raise MobileError(*_ALREADY_CANCELLED)
    if not _is_open(row, _now_local()):
        raise MobileError(*_CANNOT_CANCEL)
    _call(appointment_service.cancel_appointment, row["booking_id"], reason)
    doctor_service.forget_available_dates(row["doctor_id"])
    return get_appointment(phone, booking_id)


def reschedule(phone: str, booking_id: str, day: date, at: str, reason: str, doctor_id: Optional[int] = None,
               idempotency_key: Optional[str] = None) -> Dict[str, Any]:
    changed = set()

    def work(cur):
        row = _load(cur, phone, booking_id)
        if not _is_open(row, _now_local()):
            raise MobileError(*_CANNOT_RESCHEDULE)
        _reject_past(day, at)
        target = doctor_id or row["doctor_id"]
        doctor_service.bookable_doctor(cur, target)
        _call(appointment_service.reschedule_appointment, row["booking_id"], day.isoformat(), at, reason,
              new_doctor_id=doctor_id)
        changed.update((row["doctor_id"], target))
        return row["booking_id"]

    _once(phone, idempotency_key, ["reschedule", booking_id, day.isoformat(), at, doctor_id], work)
    for doctor in changed:
        doctor_service.forget_available_dates(doctor)
    return get_appointment(phone, booking_id)


def change_doctor(phone: str, booking_id: str, doctor_id: int, day: date, at: str, reason: str,
                  idempotency_key: str) -> Dict[str, Any]:
    """Books with the other doctor and cancels the old appointment, both or neither. The new one keeps the
    reason for the visit and the insurance status. `reason`: why the old one is cancelled."""
    changed = set()

    def work(cur):
        row = _load(cur, phone, booking_id)
        if not _is_open(row, _now_local()):
            raise MobileError(*_CANNOT_RESCHEDULE)
        new_id = _book(cur, row["patient_id"], doctor_id, day, at, row["reason"],
                       replaces_booking_id=row["booking_id"], replace_reason=reason)
        changed.update((row["doctor_id"], doctor_id))
        return new_id

    new_id, _ = _once(phone, idempotency_key, ["change_doctor", booking_id, doctor_id, day.isoformat(), at], work)
    for doctor in changed:
        doctor_service.forget_available_dates(doctor)
    return get_appointment(phone, new_id)
