"""Contract #15-19, through the real appointment_service on a fake database.

The hospital clock is Tuesday 15 Dec 2026, 09:10.
"""
from datetime import date, datetime, timedelta, timezone

import pytest

import utils.cache_service as cache_service
from fakes import connect_appointment_service, freeze_appointment_service
from mobile_api.services import booking_service, hospital_time, token_service

PHONE, STRANGER = "+919810009201", "+919810009999"
BASE = "/api/mobile/v1/appointments"
IST = timezone(timedelta(hours=5, minutes=30))
TUE = date(2026, 12, 15)
LAST_TUE, NEXT_TUE = TUE - timedelta(days=7), TUE + timedelta(days=7)


@pytest.fixture(autouse=True)
def hospital(fake_db, monkeypatch):
    cache_service.invalidate_cache("mobile_dates_")
    fake_db.add_department(1, "Cardiology")
    fake_db.add_department(2, "Closed", status="INACTIVE")
    fake_db.add_doctor(10, "Dr. Asha", 1)
    fake_db.add_doctor(11, "Dr. Bala", 1)
    fake_db.add_doctor(12, "Dr. Leave", 1, status="ON_LEAVE")
    fake_db.add_doctor(13, "Dr. Closed", 2)
    for doctor in (10, 11, 12, 13):
        fake_db.add_shift(doctor, "TUESDAY", "09:00", "10:00")
        fake_db.add_shift(doctor, "TUESDAY", "17:00", "18:00")
    fake_db.add_patient(1, PHONE, first_name="Ravi", last_name="Rao", created_at=datetime(2025, 1, 1))
    fake_db.add_patient(2, PHONE, first_name="Kavya", last_name="Rao", is_dependent=True, guardian_patient_id=1)
    fake_db.add_patient(50, STRANGER, first_name="Someone", last_name="Else")
    connect_appointment_service(monkeypatch, fake_db)
    freeze_appointment_service(monkeypatch, datetime(2026, 12, 15, 9, 10))
    monkeypatch.setattr(hospital_time, "now", lambda: datetime(2026, 12, 15, 9, 10, tzinfo=IST))


@pytest.fixture
def api(client):
    class Api:
        headers = {"Authorization": f"Bearer {token_service.make_access_token(PHONE, 1)}"}

        def get(self, path="", **params):
            return client.get(BASE + path, headers=self.headers, params=params)

        def post(self, path="", **body):
            return client.post(BASE + path, headers=self.headers, json=body)

        def book(self, **changes):
            return self.post(**{"patient_id": 1, "doctor_id": 10, "date": "2026-12-22", "time": "09:00",
                                "reason": "Fever", "idempotency_key": "key-00000001", **changes})
    return Api()


def assert_error(response, status, code):
    assert (response.status_code, response.json()["error_code"]) == (status, code), response.text
    assert set(response.json()) == {"error_code", "message"}


def test_login_required(client):
    for method, path in (("get", ""), ("get", "/APT1"), ("post", ""), ("post", "/APT1/cancel"),
                         ("post", "/APT1/reschedule")):
        assert_error(client.request(method, BASE + path), 401, "UNAUTHORIZED")


# ── book ──

def test_book(api, fake_db):
    r = api.book()
    assert r.status_code == 201, r.text
    saved = fake_db.appointments[0]
    assert r.json() == {
        "booking_id": saved["booking_id"], "patient_id": 1, "patient_name": "Ravi Rao", "doctor_id": 10,
        "doctor_name": "Dr. Asha", "department": "Cardiology", "date": "2026-12-22", "time": "09:00",
        "status": "CONFIRMED", "reason": "Fever", "can_cancel": True, "can_reschedule": True}
    assert saved["booking_source"] == "MOBILE_APP"
    assert fake_db.billing == []  # an app booking must never be recorded as paid
    assert api.get(f"/{saved['booking_id']}").json() == r.json()


def test_book_for_dependent(api):
    r = api.book(patient_id=2, time="17:30")
    assert (r.status_code, r.json()["patient_name"]) == (201, "Kavya Rao")


@pytest.mark.parametrize("patient_id", [50, 999])
def test_book_for_someone_else(api, fake_db, patient_id):
    assert_error(api.book(patient_id=patient_id), 403, "FORBIDDEN_PATIENT")
    assert fake_db.appointments == [] and len(fake_db.patients) == 3


def test_unknown_patient_in_the_service_is_not_created(api, fake_db, monkeypatch):
    # Even if the access check let an unknown id through, strict=True must stop it.
    monkeypatch.setattr(booking_service.patient_scope, "assert_patient_access", lambda phone, pid: None)
    assert_error(api.book(patient_id=999), 404, "NOT_FOUND")
    assert len(fake_db.patients) == 3


@pytest.mark.parametrize("race", [False, True])
def test_double_booking(api, fake_db, race):
    assert api.book().status_code == 201
    fake_db.slot_race = race
    assert_error(api.book(patient_id=2, idempotency_key="key-00000002"), 409, "SLOT_TAKEN")
    assert len(fake_db.appointments) == 1


def test_retry_returns_the_same_booking(api, fake_db):
    first, again = api.book(), api.book()
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json() == again.json()
    assert len(fake_db.appointments) == len(fake_db.notifications) == 1


def test_key_cannot_be_reused_for_another_booking(api, fake_db):
    api.book()
    assert_error(api.book(time="09:30"), 422, "VALIDATION_ERROR")
    assert len(fake_db.appointments) == 1


def test_failed_booking_does_not_use_up_the_key(api, fake_db):
    fake_db.book(10, NEXT_TUE, "09:00", patient_id=50)
    assert_error(api.book(), 409, "SLOT_TAKEN")
    fake_db.appointments.clear()
    assert api.book().status_code == 201


@pytest.mark.parametrize("change,status,code", [
    ({"date": "2026-12-15"}, 400, "SLOT_IN_PAST"),  # 09:00 today, now 09:10
    ({"date": "2026-12-08"}, 400, "SLOT_IN_PAST"),
    ({"date": "2026-12-23"}, 409, "DOCTOR_UNAVAILABLE"),
    ({"time": "09:10"}, 409, "DOCTOR_UNAVAILABLE"),
    ({"doctor_id": 12}, 409, "DOCTOR_UNAVAILABLE"),
    ({"doctor_id": 13}, 409, "DOCTOR_UNAVAILABLE"),
    ({"doctor_id": 99}, 404, "NOT_FOUND"),
    ({"date": "22-12-2026"}, 422, "VALIDATION_ERROR"),
    ({"time": "9:00"}, 422, "VALIDATION_ERROR"),
    ({"time": "25:00"}, 422, "VALIDATION_ERROR"),
    ({"idempotency_key": ""}, 422, "VALIDATION_ERROR"),
    ({"reason": "x" * 501}, 422, "VALIDATION_ERROR"),
])
def test_book_errors(api, fake_db, change, status, code):
    assert_error(api.book(**change), status, code)
    assert fake_db.appointments == []


def test_past_check_uses_hospital_time_not_the_server_clock(api, monkeypatch):
    freeze_appointment_service(monkeypatch, datetime(2026, 12, 15, 3, 40))  # the same moment in UTC
    assert_error(api.book(date="2026-12-15"), 400, "SLOT_IN_PAST")


def test_changes_refresh_available_dates(api, client):
    def dates():
        return client.get("/api/mobile/v1/doctors/10/available-dates", headers=api.headers,
                          params={"from": "2026-12-22", "days": 1}).json()
    assert dates() == ["2026-12-22"]
    ids = [api.book(time=t, idempotency_key=f"key-{t}-full").json()["booking_id"]
           for t in ("09:00", "09:30", "17:00", "17:30")]
    assert dates() == []
    api.post(f"/{ids[0]}/cancel", reason="Busy")
    assert dates() == ["2026-12-22"]


# ── someone else's booking, unknown booking ──

@pytest.mark.parametrize("path,body", [("", None), ("/cancel", {"reason": "x"}),
                                       ("/reschedule", {"date": "2026-12-22", "time": "09:30", "reason": "x"})])
def test_booking_scope(api, fake_db, path, body):
    other = fake_db.book(10, NEXT_TUE, "09:00", patient_id=50)

    def call(booking_id):
        return api.post(f"/{booking_id}{path}", **body) if body else api.get(f"/{booking_id}")
    assert_error(call(other["booking_id"]), 403, "FORBIDDEN_PATIENT")
    assert_error(call("APT00000"), 404, "NOT_FOUND")
    assert_error(call(str(other["id"])), 404, "NOT_FOUND")  # the internal id is not a booking id
    assert (other["status"], other["date"]) == ("CONFIRMED", NEXT_TUE)


# ── cancel ──

def test_cancel_twice(api, fake_db):
    booking_id = api.book().json()["booking_id"]
    r = api.post(f"/{booking_id}/cancel", reason=" Travelling ")
    assert r.status_code == 200
    assert (r.json()["status"], r.json()["can_cancel"], r.json()["can_reschedule"]) == ("CANCELLED", False, False)
    assert fake_db.appointment(booking_id)["cancellation_reason"] == "Travelling"
    assert_error(api.post(f"/{booking_id}/cancel", reason="Again"), 409, "ALREADY_CANCELLED")
    assert_error(api.post(f"/{booking_id}/reschedule", date="2026-12-22", time="09:30", reason="x"),
                 409, "CANNOT_RESCHEDULE")


@pytest.mark.parametrize("day,at,status", [(LAST_TUE, "09:00", "CONFIRMED"), (TUE, "09:00", "CONFIRMED"),
                                           (NEXT_TUE, "09:00", "COMPLETED"), (NEXT_TUE, "09:00", "NO_SHOW")])
def test_finished_or_past_appointments_cannot_change(api, fake_db, day, at, status):
    row = fake_db.book(10, day, at, status=status, patient_id=1)
    body = api.get(f"/{row['booking_id']}").json()
    assert (body["can_cancel"], body["can_reschedule"]) == (False, False)
    assert_error(api.post(f"/{row['booking_id']}/cancel", reason="x"), 422, "VALIDATION_ERROR")
    assert_error(api.post(f"/{row['booking_id']}/reschedule", date="2026-12-22", time="09:30", reason="x"),
                 409, "CANNOT_RESCHEDULE")
    assert row["status"] == status


def test_reason_is_required(api):
    booking_id = api.book().json()["booking_id"]
    for body in ({}, {"reason": "  "}):
        assert_error(api.post(f"/{booking_id}/cancel", **body), 422, "VALIDATION_ERROR")


# ── reschedule ──

def test_reschedule_to_second_shift(api):
    booking_id = api.book().json()["booking_id"]
    r = api.post(f"/{booking_id}/reschedule", date="2026-12-29", time="17:30", reason="Busy")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["booking_id"], body["date"], body["time"], body["status"]) == (
        booking_id, "2026-12-29", "17:30", "CONFIRMED")


def test_reschedule_to_another_doctor(api):
    booking_id = api.book().json()["booking_id"]
    r = api.post(f"/{booking_id}/reschedule", date="2026-12-22", time="09:00", doctor_id=11, reason="Busy")
    assert (r.status_code, r.json()["doctor_name"]) == (200, "Dr. Bala")


@pytest.mark.parametrize("change,status,code", [
    ({"time": "09:30"}, 409, "SLOT_TAKEN"), ({"date": "2026-12-08"}, 400, "SLOT_IN_PAST"),
    ({"date": "2026-12-23"}, 409, "DOCTOR_UNAVAILABLE"), ({"doctor_id": 12}, 409, "DOCTOR_UNAVAILABLE"),
    ({"doctor_id": 99}, 404, "NOT_FOUND"), ({"reason": ""}, 422, "VALIDATION_ERROR"),
])
def test_reschedule_errors(api, fake_db, change, status, code):
    booking_id = api.book().json()["booking_id"]
    fake_db.book(10, NEXT_TUE, "09:30", patient_id=50)
    r = api.post(f"/{booking_id}/reschedule", **{"date": "2026-12-22", "time": "17:00", "reason": "Busy", **change})
    assert_error(r, status, code)
    assert fake_db.appointment(booking_id)["time"].strftime("%H:%M") == "09:00"


# ── list ──

def test_list_upcoming_and_past(api, fake_db):
    later = fake_db.book(10, NEXT_TUE, "09:00", patient_id=2)["booking_id"]
    today = fake_db.book(10, TUE, "17:00", patient_id=1, status="BOOKED")["booking_id"]
    earlier_today = fake_db.book(10, TUE, "09:00", patient_id=1)["booking_id"]
    last_week = fake_db.book(10, LAST_TUE, "09:00", patient_id=2, status="COMPLETED")["booking_id"]
    cancelled = fake_db.book(10, NEXT_TUE, "09:30", patient_id=1, status="CANCELLED")["booking_id"]
    fake_db.book(10, NEXT_TUE, "17:00", patient_id=50)

    def ids(**params):
        return [a["booking_id"] for a in api.get(**params).json()]
    assert ids() == ids(scope="upcoming") == [today, later]
    assert ids(scope="past") == [cancelled, earlier_today, last_week]
    assert ids(patient_id=2) == [later]
    assert ids(patient_id=2, scope="past") == [last_week]
    assert_error(api.get(patient_id=50), 403, "FORBIDDEN_PATIENT")
    assert_error(api.get(scope="all"), 422, "VALIDATION_ERROR")
