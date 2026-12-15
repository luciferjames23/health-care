"""Departments, doctors, available dates and slots (contract #10-14)."""
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

import appointment_service
import utils.cache_service as cache_service
from mobile_api.errors import (
    DOCTOR_UNAVAILABLE, NOT_FOUND, SLOT_IN_PAST, VALIDATION_ERROR, MobileError,
)
from mobile_api.services import db, hospital_time, repo

MAX_DAYS = 30
MAX_DAYS_AHEAD = 365
DATES_CACHE_SECONDS = 30
_WEEKDAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")


def list_departments() -> List[Dict[str, Any]]:
    with db.transaction() as cur:
        return repo.departments_active(cur)


def _card(d: Dict[str, Any]) -> Dict[str, Any]:
    fee = d.get("consultation_fee")
    return {
        "id": d["id"],
        "name": d["name"],
        "department_id": d["department_id"],
        "department": d["department"],
        "specialization": d.get("specialization"),
        "qualification": d.get("qualification"),
        "experience_years": d.get("experience_years"),
        "consultation_fee": float(fee) if fee is not None else None,
    }


def list_doctors(department_id: Optional[int] = None, q: Optional[str] = None) -> List[Dict[str, Any]]:
    with db.transaction() as cur:
        return [_card(d) for d in repo.doctors_active(cur, department_id, (q or "").strip() or None)]


def _unavailable() -> MobileError:
    return MobileError(409, DOCTOR_UNAVAILABLE, "This doctor is not available for appointments")


def _bookable_doctor(cur, doctor_id: int) -> Dict[str, Any]:
    """Unknown id -> NOT_FOUND. Inactive / on leave / inactive department -> DOCTOR_UNAVAILABLE."""
    doctor = repo.doctor_get(cur, doctor_id)
    if doctor is None:
        raise MobileError(404, NOT_FOUND, "Doctor not found")
    if doctor["status"] != "ACTIVE" or doctor["department_status"] != "ACTIVE":
        raise _unavailable()
    return doctor


def get_doctor(doctor_id: int) -> Dict[str, Any]:
    with db.transaction() as cur:
        return _card(_bookable_doctor(cur, doctor_id))


def _drop_past(day: date, slots: List[str], now) -> List[str]:
    if day != now.date():
        return slots
    current = now.strftime("%H:%M")  # zero-padded HH:MM strings compare in time order
    return [s for s in slots if s > current]


def get_slots(doctor_id: int, day: date) -> List[str]:
    now = hospital_time.now()
    if day < now.date():
        raise MobileError(400, SLOT_IN_PAST, "Please choose today or a later date")
    with db.transaction() as cur:
        _bookable_doctor(cur, doctor_id)
    try:
        slots = appointment_service.get_available_slots(doctor_id, day.isoformat())
    except (appointment_service.EntityNotFoundError, appointment_service.DoctorInactiveError):
        raise _unavailable()  # status changed between the two reads
    return _drop_past(day, sorted(slots), now)


def _dates_cache_prefix(doctor_id: int) -> str:
    return f"mobile_dates_{doctor_id}_"


def forget_available_dates(doctor_id: int) -> None:
    """Call after a booking, cancellation or reschedule for this doctor."""
    cache_service.invalidate_cache(_dates_cache_prefix(doctor_id))


def get_available_dates(doctor_id: int, start: Optional[date] = None, days: int = 14) -> List[str]:
    """Dates with at least one free slot in the `days` days from `start` (never before today).

    Reads the whole range in three queries instead of calling get_available_slots per date.
    The rules are the same as there; tests compare the two.
    """
    now = hospital_time.now()
    first = max(start or now.date(), now.date())
    if first > now.date() + timedelta(days=MAX_DAYS_AHEAD):
        raise MobileError(422, VALIDATION_ERROR, "from: is too far in the future")
    days = max(1, min(days, MAX_DAYS))

    cache_key = f"{_dates_cache_prefix(doctor_id)}{first.isoformat()}_{days}"
    cached = cache_service.get_cache(cache_key)
    if cached is not None:
        return list(cached)

    last = first + timedelta(days=days - 1)
    with db.transaction() as cur:
        _bookable_doctor(cur, doctor_id)
        shifts = repo.doctor_shifts(cur, doctor_id, first, last)
        booked = repo.doctor_booked(cur, doctor_id, first, last)

    result = []
    for offset in range(days):
        day = first + timedelta(days=offset)
        slots = {
            t.strftime("%H:%M")
            for s in shifts
            if s["day_of_week"] == _WEEKDAYS[day.weekday()] and s["effective_from"] <= day
            and (s["effective_to"] is None or s["effective_to"] >= day)
            for t in appointment_service.generate_slots(
                s["start_time"], s["end_time"], s["slot_duration_minutes"])
        }
        free = slots - booked.get(day, set())
        if _drop_past(day, sorted(free), now):
            result.append(day.isoformat())

    cache_service.set_cache(cache_key, result, ttl_seconds=DATES_CACHE_SECONDS)
    return list(result)
