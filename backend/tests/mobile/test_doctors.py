"""Contract #10-14: departments, doctors, available dates, slots.

Slots run through the real appointment_service.get_available_slots on a fake connection.
15 Dec 2026 is a Tuesday.
"""
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

import utils.cache_service as cache_service
from fakes import connect_appointment_service
from mobile_api.services import doctor_service, hospital_time, token_service

BASE = "/api/mobile/v1"
IST = timezone(timedelta(hours=5, minutes=30))
TUE, WED, THU = date(2026, 12, 15), date(2026, 12, 16), date(2026, 12, 17)


@pytest.fixture(autouse=True)
def hospital(fake_db, monkeypatch):
    cache_service.invalidate_cache("mobile_dates_")
    fake_db.add_department(1, "Cardiology")
    fake_db.add_department(2, "Dermatology")
    fake_db.add_department(3, "Closed", status="INACTIVE")
    fake_db.add_doctor(10, "Dr. Asha Menon", 1, specialization="Cardiologist")
    fake_db.add_doctor(11, "Dr. Bala Iyer", 2, specialization="Dermatologist")
    fake_db.add_doctor(12, "Dr. On Leave", 1, status="ON_LEAVE")
    fake_db.add_doctor(13, "Dr. Inactive", 1, status="INACTIVE")
    fake_db.add_doctor(14, "Dr. Closed Department", 3)
    for doctor in (10, 12, 13, 14):
        fake_db.add_shift(doctor, "TUESDAY", "09:00", "11:00")
        fake_db.add_shift(doctor, "THURSDAY", "14:00", "15:00")
    connect_appointment_service(monkeypatch, fake_db)
    yield fake_db
    cache_service.invalidate_cache("mobile_dates_")


@pytest.fixture
def at(monkeypatch):
    def set_time(hour, minute=0, day=TUE):
        moment = datetime(day.year, day.month, day.day, hour, minute, 20, tzinfo=IST)
        monkeypatch.setattr(hospital_time, "now", lambda: moment)
    set_time(8)
    return set_time


@pytest.fixture
def get(client, at):
    headers = {"Authorization": f"Bearer {token_service.make_access_token('+919810009201', 1)}"}
    return lambda path, **params: client.get(BASE + path, headers=headers, params=params)


def assert_error(response, status, code):
    assert (response.status_code, response.json()["error_code"]) == (status, code), response.text
    assert set(response.json()) == {"error_code", "message"}


@pytest.mark.parametrize("path", ["/departments", "/doctors", "/doctors/10", "/doctors/10/available-dates",
                                  "/doctors/10/slots?date=2026-12-15"])
def test_login_required(client, path):
    assert_error(client.get(BASE + path), 401, "UNAUTHORIZED")


# ── departments and doctors ──

def test_only_active_departments(get):
    assert get("/departments").json() == [{"id": 1, "name": "Cardiology"}, {"id": 2, "name": "Dermatology"}]


def test_only_active_doctors_as_contract_cards(get):
    doctors = get("/doctors").json()
    assert [d["id"] for d in doctors] == [10, 11]
    assert doctors[0] == {"id": 10, "name": "Dr. Asha Menon", "department": "Cardiology",
                          "specialization": "Cardiologist", "experience_years": 10, "consultation_fee": 500.0}


@pytest.mark.parametrize("params,ids", [
    ({"department_id": 2}, [11]), ({"department_id": 99}, []), ({"q": "asha"}, [10]),
    ({"q": " DERMATO "}, [11]), ({"q": "  "}, [10, 11]), ({"department_id": 1, "q": "bala"}, []),
])
def test_doctor_filters(get, params, ids):
    assert [d["id"] for d in get("/doctors", **params).json()] == ids


def test_doctor_detail(get):
    body = get("/doctors/10").json()
    assert (body["id"], body["department_id"], body["qualification"]) == (10, 1, "MBBS")
    assert_error(get("/doctors/999"), 404, "NOT_FOUND")
    assert_error(get("/doctors/99999999999999"), 422, "VALIDATION_ERROR")


@pytest.mark.parametrize("doctor_id", [12, 13, 14])
def test_unavailable_doctor(get, doctor_id):
    assert_error(get(f"/doctors/{doctor_id}"), 409, "DOCTOR_UNAVAILABLE")
    assert_error(get(f"/doctors/{doctor_id}/slots", date="2026-12-15"), 409, "DOCTOR_UNAVAILABLE")
    assert_error(get(f"/doctors/{doctor_id}/available-dates"), 409, "DOCTOR_UNAVAILABLE")


# ── slots ──

def test_slots_follow_the_weekday(get):
    assert get("/doctors/10/slots", date="2026-12-15").json() == ["09:00", "09:30", "10:00", "10:30"]
    assert get("/doctors/10/slots", date="2026-12-16").json() == []
    assert get("/doctors/10/slots", date="2026-12-17").json() == ["14:00", "14:30"]


def test_past_times_are_removed_for_today_only(get, at):
    at(9, 30)
    assert get("/doctors/10/slots", date="2026-12-15").json() == ["10:00", "10:30"]
    assert get("/doctors/10/slots", date="2026-12-22").json() == ["09:00", "09:30", "10:00", "10:30"]
    at(20)
    assert get("/doctors/10/slots", date="2026-12-15").json() == []


def test_past_date(get):
    assert_error(get("/doctors/10/slots", date="2026-12-14"), 400, "SLOT_IN_PAST")


@pytest.mark.parametrize("params", [{}, {"date": "15-12-2026"}, {"date": "2026-02-30"}])
def test_bad_date(get, params):
    assert_error(get("/doctors/10/slots", **params), 422, "VALIDATION_ERROR")


def test_booked_slot_is_hidden_and_cancelled_slot_is_free(get, fake_db):
    fake_db.book(10, TUE, "09:30")
    fake_db.book(10, TUE, "10:00", status="CANCELLED")
    assert get("/doctors/10/slots", date="2026-12-15").json() == ["09:00", "10:00", "10:30"]


def test_shift_on_leave_has_no_slots(get, fake_db):
    for shift in fake_db.shifts:
        if shift["doctor_id"] == 10 and shift["day_of_week"] == "TUESDAY":
            shift["status"] = "ON_LEAVE"
    assert get("/doctors/10/slots", date="2026-12-15").json() == []
    assert get("/doctors/10/available-dates", days=7).json() == ["2026-12-17"]


# ── available dates ──

def test_available_dates(get):
    assert get("/doctors/10/available-dates").json() == ["2026-12-15", "2026-12-17", "2026-12-22", "2026-12-24"]
    assert get("/doctors/10/available-dates", **{"from": "2026-12-16", "days": 2}).json() == ["2026-12-17"]
    assert get("/doctors/11/available-dates").json() == []


def test_dates_never_start_before_today(get):
    assert get("/doctors/10/available-dates", **{"from": "2026-12-01", "days": 3}).json() == [
        "2026-12-15", "2026-12-17"]


def test_today_disappears_when_its_last_slot_has_passed(get, at):
    at(10, 30)
    assert get("/doctors/10/available-dates", days=3).json() == ["2026-12-17"]


def test_fully_booked_day_is_left_out(get, fake_db):
    for t in ("14:00", "14:30"):
        fake_db.book(10, THU, t)
    assert get("/doctors/10/available-dates", days=7).json() == ["2026-12-15"]


@pytest.mark.parametrize("params", [{"days": 31}, {"days": 0}, {"from": "soon"}, {"from": "9999-12-31"}])
def test_bad_range(get, params):
    assert_error(get("/doctors/10/available-dates", **params), 422, "VALIDATION_ERROR")


def test_dates_are_cached_until_forgotten(get, fake_db):
    first = get("/doctors/10/available-dates").json()
    fake_db.shifts.clear()
    assert get("/doctors/10/available-dates").json() == first
    assert fake_db.reads == 1
    doctor_service.forget_available_dates(10)
    assert get("/doctors/10/available-dates").json() == []


def test_dates_agree_with_slots(get, at, fake_db):
    at(9, 45)
    fake_db.add_shift(10, "WEDNESDAY", "09:00", "10:00", effective_from=date(2026, 12, 20))
    fake_db.add_shift(10, "FRIDAY", "09:00", "10:00", effective_to=date(2026, 12, 18))
    fake_db.add_shift(10, "TUESDAY", "17:00", "18:00", minutes=20)
    fake_db.book(10, THU, "14:00")
    fake_db.book(10, THU, "14:30")
    days = [TUE + timedelta(days=n) for n in range(30)]
    expected = [d.isoformat() for d in days if get("/doctors/10/slots", date=d.isoformat()).json()]
    assert get("/doctors/10/available-dates", days=30).json() == expected


# ── hospital time zone ──

@pytest.mark.parametrize("name,hours", [(None, 5.5), ("", 5.5), ("Not/AZone", 5.5), ("Asia/Dubai", 4)])
def test_hospital_timezone(monkeypatch, name, hours):
    monkeypatch.delenv("HOSPITAL_TIMEZONE", raising=False)
    if name is not None:
        monkeypatch.setenv("HOSPITAL_TIMEZONE", name)
    assert hospital_time.now().utcoffset() == timedelta(hours=hours)


def test_only_the_chat_adapter_imports_agent_service():
    package = Path(doctor_service.__file__).parents[1]
    for file in package.rglob("*.py"):
        if file.name == "chat_adapter.py":
            continue
        assert not re.search(r"^\s*(from|import)\s.*agent_service", file.read_text(encoding="utf-8"), re.M), file
