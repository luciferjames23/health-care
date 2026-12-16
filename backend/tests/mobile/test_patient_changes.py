"""PATCH /patients/{id} (the account's own patient), the relationship of a dependent, and the change history."""
import logging
from datetime import date, datetime, timedelta, timezone

import pytest

from mobile_api.services import hospital_time, token_service

PHONE = "+919810009201"
OTHER_PHONE = "+919810009999"
BASE = "/api/mobile/v1/patients"
TODAY = date(2026, 12, 16)


def token(phone, pid):
    return {"Authorization": f"Bearer {token_service.make_access_token(phone, pid)}"}


@pytest.fixture(autouse=True)
def family(fake_db, clock, monkeypatch):
    monkeypatch.delenv("ALLOW_SELF_IDENTITY_EDIT", raising=False)
    monkeypatch.setattr(hospital_time, "today", lambda: TODAY)
    fake_db.add_patient(1, PHONE, first_name="Ravi", last_name="Rao", gender="Male", date_of_birth=date(1985, 2, 3))
    fake_db.add_patient(2, PHONE, first_name="Arun", last_name="Rao", gender="Male", date_of_birth=date(2012, 1, 31),
                        is_dependent=True, guardian_patient_id=1, relationship_to_contact="SON",
                        created_at=datetime(2026, 2, 1, tzinfo=timezone.utc))
    fake_db.add_patient(50, OTHER_PHONE, first_name="Stranger", last_name="X", date_of_birth=date(1990, 1, 1))


@pytest.fixture
def patch(client):
    return lambda body, pid=1, who=(PHONE, 1): client.patch(f"{BASE}/{pid}", headers=token(*who), json=body)


@pytest.fixture
def put(client):
    return lambda body, pid=2: client.put(f"{BASE}/{pid}", headers=token(PHONE, 1), json=body)


def row(fake_db, pid):
    return next(p for p in fake_db.patients if p["id"] == pid)


def assert_refused(response, status, code, fake_db, before):
    assert (response.status_code, response.json()["error_code"]) == (status, code), response.text
    assert fake_db.patients == before
    assert fake_db.patient_changes == []


@pytest.fixture
def before(fake_db):
    return [dict(p) for p in fake_db.patients]


def test_self_edit_writes_one_history_row_per_field(client, patch, fake_db):
    r = patch({"first_name": " Ravindra ", "last_name": "Rao", "date_of_birth": "1985-02-04", "gender": "Other"})
    assert r.status_code == 200, r.text
    assert (r.json()["name"], r.json()["date_of_birth"], r.json()["gender"], r.json()["is_self"]) == (
        "Ravindra Rao", "1985-02-04", "Other", True)
    assert fake_db.patient_changes == [  # not for the last name, which stays the same
        (1, PHONE, "first_name", "Ravi", "Ravindra"),
        (1, PHONE, "date_of_birth", date(1985, 2, 3), date(1985, 2, 4)),
        (1, PHONE, "gender", "Male", "Other"),
    ]
    listed = client.get(BASE, headers=token(PHONE, 1)).json()["patients"]
    assert listed[0]["name"] == "Ravindra Rao"


def test_no_history_when_nothing_changed(patch, put, fake_db, before):
    row(fake_db, 1)["gender"] = before[0]["gender"] = "M"  # an older record
    same = {"first_name": "Ravi", "last_name": "Rao", "date_of_birth": "1985-02-03", "gender": "Male"}
    assert patch(same).status_code == 200
    assert put({"first_name": "Arun", "gender": "Male", "relationship": "CHILD"}).status_code == 200
    assert fake_db.patients == before and fake_db.patient_changes == []


@pytest.mark.parametrize("pid,who", [
    (1, (OTHER_PHONE, 50)), (50, (PHONE, 1)), (2, (PHONE, 1)), (99999, (PHONE, 1))])
def test_other_patients_are_not_found(patch, fake_db, before, pid, who):
    assert_refused(patch({"first_name": "Hacked"}, pid, who), 404, "NOT_FOUND", fake_db, before)


@pytest.mark.parametrize("extra", [
    {"patient_code": "PT00050"}, {"id": 50}, {"phone": OTHER_PHONE}, {"whatsapp_number": OTHER_PHONE},
    {"relationship": "SPOUSE"}, {"email": "a@example.com"}, {"status": "INACTIVE"}])
def test_other_fields_are_refused(patch, fake_db, before, extra):
    r = patch({"first_name": "New", **extra})
    assert_refused(r, 422, "VALIDATION_ERROR", fake_db, before)
    assert OTHER_PHONE not in r.text


@pytest.mark.parametrize("body", [
    {}, {"first_name": ""}, {"first_name": None}, {"last_name": "12"}, {"gender": "X"},
    {"date_of_birth": "2026-12-17"}, {"date_of_birth": "1906-12-15"}])
def test_bad_input(patch, fake_db, before, body):
    assert_refused(patch(body), 422, "VALIDATION_ERROR", fake_db, before)


@pytest.mark.parametrize("day", ["2026-12-16", "1906-12-16"])
def test_oldest_and_newest_date_of_birth(patch, day):
    assert patch({"date_of_birth": day}).status_code == 200


def test_setting_off_refuses_self_but_not_dependents(patch, put, fake_db, before, monkeypatch):
    monkeypatch.setenv("ALLOW_SELF_IDENTITY_EDIT", "false")
    r = patch({"first_name": "New"})
    assert_refused(r, 403, "SELF_EDIT_DISABLED", fake_db, before)
    assert "front desk" in r.json()["message"]
    assert put({"first_name": "New"}).status_code == 200


def test_duplicates_are_refused_both_ways(patch, put, fake_db, before):
    r = patch({"first_name": "arun", "date_of_birth": "2012-01-31"})
    assert_refused(r, 409, "DUPLICATE_PATIENT", fake_db, before)
    r = put({"first_name": "RAVI", "date_of_birth": "1985-02-03"})
    assert_refused(r, 409, "DUPLICATE_PATIENT", fake_db, before)


@pytest.mark.parametrize("sent,saved", [("SPOUSE", "SPOUSE"), ("PARENT", "FATHER"), ("OTHER", "OTHER")])
def test_relationship_of_a_dependent(put, fake_db, sent, saved):
    r = put({"relationship": sent})
    assert (r.status_code, r.json()["relationship"]) == (200, saved)
    assert fake_db.patient_changes == [(2, PHONE, "relationship_to_contact", "SON", saved)]


def test_relationship_and_gender_together(put):
    assert put({"relationship": "PARENT", "gender": "Female"}).json()["relationship"] == "MOTHER"


@pytest.mark.parametrize("value", ["COUSIN", "SELF", "FAMILY", "", "child", None])
def test_bad_relationship(put, fake_db, before, value):
    assert_refused(put({"relationship": value}), 422, "VALIDATION_ERROR", fake_db, before)


def test_empty_relationship_stays_empty_until_it_is_chosen(client, put, fake_db):
    row(fake_db, 2)["relationship_to_contact"] = None
    assert put({"gender": "Female"}).json()["relationship"] == "FAMILY"
    assert row(fake_db, 2)["relationship_to_contact"] is None
    assert put({"relationship": "OTHER"}).json()["relationship"] == "OTHER"
    assert row(fake_db, 2)["relationship_to_contact"] == "OTHER"


@pytest.mark.parametrize("days,status,expected", [
    (0, "CONFIRMED", True), (5, "CONFIRMED", True), (-1, "CONFIRMED", False), (5, "CANCELLED", False)])
def test_coming_appointment(client, patch, fake_db, days, status, expected):
    fake_db.book(7, TODAY + timedelta(days=days), "09:00", status=status, patient_id=1)
    body = client.get(f"{BASE}/1", headers=token(PHONE, 1)).json()
    assert body["has_coming_appointment"] is expected
    assert patch({"first_name": "New"}).status_code == 200  # never in the way


def test_values_are_not_logged(patch, put, caplog):
    caplog.set_level(logging.DEBUG)
    patch({"first_name": "Secretname", "date_of_birth": "1985-02-04"})
    patch({"first_name": "Secretname", "phone": OTHER_PHONE})
    put({"first_name": "Secretname", "date_of_birth": "1985-02-04"})
    for value in ("Secretname", "1985-02-04", PHONE, OTHER_PHONE):
        assert value not in caplog.text
