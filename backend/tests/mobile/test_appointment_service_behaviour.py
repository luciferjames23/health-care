"""Locks in the behaviour of the shared appointment_service used by WhatsApp and the dashboard.

Every call uses the arguments WhatsApp uses (agent/tool_registry.py), without any of the optional
parameters added for the mobile app. These tests were written and passed BEFORE
appointment_service.py was changed for the mobile API; the only exception is
test_reschedule_to_second_shift, which failed then and covers the bug fix.

15 Dec 2026 is a Tuesday.
"""
from datetime import date, datetime

import pytest

import appointment_service as svc
from fakes import connect_appointment_service, freeze_appointment_service

PHONE = "+919810009201"
TUE = date(2026, 12, 15)
TUESDAY, WEDNESDAY, NEXT_TUESDAY = "2026-12-15", "2026-12-16", "2026-12-22"


@pytest.fixture(autouse=True)
def hospital(fake_db, monkeypatch):
    fake_db.add_department(1, "Cardiology")
    fake_db.add_department(2, "Dermatology")
    fake_db.add_doctor(10, "Dr. Asha", 1)
    fake_db.add_doctor(11, "Dr. Bala", 2)
    fake_db.add_doctor(12, "Dr. Leave", 1, status="ON_LEAVE")
    for doctor in (10, 11, 12):
        fake_db.add_shift(doctor, "TUESDAY", "09:00", "10:00")
        fake_db.add_shift(doctor, "TUESDAY", "17:00", "18:00", minutes=20)
    fake_db.add_patient(1, PHONE, first_name="Ravi", last_name="Rao")
    fake_db.add_patient(2, PHONE, status="INACTIVE")
    connect_appointment_service(monkeypatch, fake_db)
    freeze_appointment_service(monkeypatch, datetime(2026, 12, 15, 8, 0))


def book(patient_id=1, doctor_id=10, department_id=1, day=TUESDAY, at="09:00", **kwargs):
    return svc.book_appointment(patient_id=patient_id, doctor_id=doctor_id, department_id=department_id,
                                date_str=day, time_str=at, patient_reason="Fever",
                                **{"booking_source": "WHATSAPP_TEXT", "created_by_user_id": None,
                                   "payment_id": None, **kwargs})


def fails(code, call, *args, **kwargs):
    with pytest.raises(svc.AppointmentError) as error:
        call(*args, **kwargs)
    assert error.value.error_code == code


# ── slots ──

def test_available_slots(fake_db):
    assert svc.get_available_slots(10, TUESDAY) == ["09:00", "09:30", "17:00", "17:20", "17:40"]
    assert svc.get_available_slots(10, WEDNESDAY) == []
    assert svc.get_available_slots(10, "bad") == []
    fake_db.book(10, TUE, "09:00")
    fake_db.book(10, TUE, "09:30", status="CANCELLED")
    assert svc.get_available_slots(10, TUESDAY) == ["09:30", "17:00", "17:20", "17:40"]
    fails("DOCTOR_INACTIVE", svc.get_available_slots, 12, TUESDAY)
    fails("DOCTOR_NOT_FOUND", svc.get_available_slots, 99, TUESDAY)


# ── book ──

def test_book(fake_db):
    result = book(payment_id=77)
    appointment = fake_db.appointment(result["booking_id"])
    assert result == {"success": True, "booking_id": appointment["booking_id"], "appointment_id": appointment["id"],
                      "status": "CONFIRMED", "doctor": "Dr. Asha", "department": "Cardiology",
                      "appointment_date": TUESDAY, "appointment_time": "09:00"}
    assert (appointment["status"], appointment["booking_source"], appointment["reason"]) == (
        "CONFIRMED", "WHATSAPP_TEXT", "Fever")
    assert fake_db.notifications == [(1, ("APPOINTMENT_CONFIRMED", "WHATSAPP"))]
    assert fake_db.billing == [{"appointment_id": appointment["id"], "payment_id": 77}]
    assert fake_db.audit == []


def test_book_in_second_shift():
    assert book(at="17:20")["appointment_time"] == "17:20"


@pytest.mark.parametrize("code,kwargs", [
    ("APPOINTMENT_DATE_PAST", {"day": "2026-12-08"}),
    ("DOCTOR_NOT_AVAILABLE", {"day": WEDNESDAY}),
    ("INVALID_APPOINTMENT_SLOT", {"at": "09:10"}),
    ("INVALID_APPOINTMENT_SLOT", {"at": "12:00"}),
    ("DOCTOR_INACTIVE", {"doctor_id": 12}),
    ("DOCTOR_NOT_FOUND", {"doctor_id": 99}),
    ("DOCTOR_DEPARTMENT_MISMATCH", {"department_id": 2}),
    ("DEPARTMENT_NOT_FOUND", {"department_id": 99}),
    ("PATIENT_INACTIVE", {"patient_id": 2}),
    ("INVALID_DATE_FORMAT", {"day": "15/12/2026"}),
    ("INVALID_TIME_FORMAT", {"at": "9am"}),
    ("INVALID_BOOKING_SOURCE", {"booking_source": "SOMETHING"}),
])
def test_book_errors(fake_db, code, kwargs):
    fails(code, book, **kwargs)
    assert fake_db.appointments == [] and fake_db.notifications == [] and fake_db.billing == []


@pytest.mark.parametrize("source", ["WHATSAPP_TEXT", "WHATSAPP_VOICE", "ADMIN", "DOCTOR", "WEB_PORTAL", "walk-in"])
def test_existing_booking_sources(source):
    assert book(booking_source=source)["success"]


@pytest.mark.parametrize("race", [False, True])
def test_double_booking(fake_db, race):
    book()
    fake_db.slot_race = race
    fails("APPOINTMENT_SLOT_UNAVAILABLE", book)
    assert len(fake_db.appointments) == 1


def test_unknown_patient_is_still_created_by_default(fake_db):
    assert book(patient_id=555)["success"]
    stub = next(p for p in fake_db.patients if p["id"] == 555)
    assert (stub["first_name"], stub["last_name"], stub["status"]) == ("Patient", "#555", "ACTIVE")


# ── cancel ──

def test_cancel(fake_db):
    booking_id = book()["booking_id"]
    result = svc.cancel_appointment(booking_id=booking_id, reason="Busy", cancelled_by_user_id=None)
    assert result == {"success": True, "booking_id": booking_id, "status": "CANCELLED", "reason": "Busy"}
    assert fake_db.appointment(booking_id)["status"] == "CANCELLED"
    assert fake_db.audit == ["CANCEL_APPOINTMENT"]
    assert fake_db.notifications[-1] == (1, ("APPOINTMENT_CANCELLED", "WHATSAPP"))
    assert "09:00" in svc.get_available_slots(10, TUESDAY)
    fails("APPOINTMENT_ALREADY_CANCELLED", svc.cancel_appointment, booking_id, "Again")


def test_cancel_errors(fake_db):
    done = fake_db.book(10, TUE, "09:30", status="COMPLETED", patient_id=1)
    fails("APPOINTMENT_ALREADY_COMPLETED", svc.cancel_appointment, done["booking_id"], "x")
    fails("APPOINTMENT_NOT_FOUND", svc.cancel_appointment, "APT0", "x")
    fails("CANCELLATION_REASON_REQUIRED", svc.cancel_appointment, done["booking_id"], " ")


# ── reschedule ──

def reschedule(booking_id, day=NEXT_TUESDAY, at="09:30", doctor=None, reason="Busy"):
    return svc.reschedule_appointment(booking_id=booking_id, new_date_str=day, new_time_str=at, reason=reason,
                                      rescheduled_by_user_id=None, new_doctor_id=doctor)


def test_reschedule(fake_db):
    booking_id = book()["booking_id"]
    assert reschedule(booking_id) == {"success": True, "booking_id": booking_id, "status": "RESCHEDULED",
                                      "new_date": NEXT_TUESDAY, "new_time": "09:30", "reason": "Busy"}
    appointment = fake_db.appointment(booking_id)
    assert (str(appointment["date"]), appointment["time"].strftime("%H:%M"), appointment["status"]) == (
        NEXT_TUESDAY, "09:30", "CONFIRMED")
    assert fake_db.audit == ["RESCHEDULE_APPOINTMENT"]
    assert fake_db.notifications[-1] == (1, ("APPOINTMENT_RESCHEDULED", "WHATSAPP"))
    assert "09:00" in svc.get_available_slots(10, TUESDAY)


def test_reschedule_to_another_doctor(fake_db):
    booking_id = book()["booking_id"]
    reschedule(booking_id, doctor=11)
    appointment = fake_db.appointment(booking_id)
    assert (appointment["doctor_id"], appointment["department_id"]) == (11, 2)


@pytest.mark.parametrize("code,kwargs", [
    ("APPOINTMENT_DATE_PAST", {"day": "2026-12-08"}), ("DOCTOR_NOT_AVAILABLE", {"day": WEDNESDAY}),
    ("INVALID_APPOINTMENT_SLOT", {"at": "09:10"}), ("INVALID_APPOINTMENT_SLOT", {"at": "12:00"}),
    ("DOCTOR_NOT_FOUND", {"doctor": 12}), ("RESCHEDULE_REASON_REQUIRED", {"reason": ""}),
    ("INVALID_DATE_FORMAT", {"day": "x"}), ("INVALID_TIME_FORMAT", {"at": "x"}),
])
def test_reschedule_errors(fake_db, code, kwargs):
    booking_id = book()["booking_id"]
    fails(code, reschedule, booking_id, **kwargs)
    assert str(fake_db.appointment(booking_id)["date"]) == TUESDAY


@pytest.mark.parametrize("race", [False, True])
def test_reschedule_to_taken_slot(fake_db, race):
    booking_id = book()["booking_id"]
    book(at="09:30")
    fake_db.slot_race = race
    fails("APPOINTMENT_SLOT_UNAVAILABLE", reschedule, booking_id, day=TUESDAY)


@pytest.mark.parametrize("status,code", [("CANCELLED", "APPOINTMENT_CANCELLED_CANNOT_RESCHEDULE"),
                                         ("COMPLETED", "APPOINTMENT_COMPLETED_CANNOT_RESCHEDULE")])
def test_reschedule_finished_appointment(fake_db, status, code):
    row = fake_db.book(10, TUE, "09:00", status=status, patient_id=1)
    fails(code, reschedule, row["booking_id"])


def test_reschedule_to_second_shift(fake_db):
    """Bug fix: only the doctor's FIRST shift of the day used to be accepted."""
    booking_id = book()["booking_id"]
    assert reschedule(booking_id, at="17:20")["new_time"] == "17:20"
    assert fake_db.appointment(booking_id)["time"].strftime("%H:%M") == "17:20"


# ── optional parameters added for the mobile app ──

def test_strict_rejects_unknown_patient_without_creating_one(fake_db):
    fails("PATIENT_NOT_FOUND", book, patient_id=555, strict=True)
    assert [p["id"] for p in fake_db.patients] == [1, 2] and fake_db.appointments == []
    assert book(strict=True)["success"]


def test_billing_is_recorded_unless_switched_off(fake_db):
    unpaid = book(sync_billing=False)
    assert unpaid["success"] and fake_db.billing == []
    default = book(at="09:30")
    assert fake_db.billing == [{"appointment_id": default["appointment_id"], "payment_id": None}]
