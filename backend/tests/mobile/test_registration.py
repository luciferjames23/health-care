"""Self-registration of a new patient in the mobile app (POST /auth/register)."""
import json
import logging
from datetime import date, timedelta

import pytest

from mobile_api.services import hospital_time, registration_service, repo
from test_auth import BASE, PHONE, assert_error, login, refresh, request_otp, sent_code, verify

NEW = "+919810000077"
PERSON = {"first_name": "Zubeida", "last_name": "Quill", "date_of_birth": "1991-04-23", "gender": "Female"}


def new_token(client, whatsapp, phone=NEW):
    assert request_otp(client, phone).status_code == 202
    response = verify(client, sent_code(whatsapp), phone)
    assert response.status_code == 200, response.text
    return response.json()["registration_token"]


def register(client, token, **changes):
    return client.post(BASE + "/auth/register", json={**PERSON, **changes},
                       headers={"Authorization": f"Bearer {token}"})


def test_new_number_end_to_end(client, fake_db, whatsapp):
    assert request_otp(client, NEW).status_code == 202
    body = verify(client, sent_code(whatsapp), NEW).json()
    assert set(body) == {"is_new_user", "registration_token", "expires_in"}
    assert body["is_new_user"] is True and body["expires_in"] == 600
    assert fake_db.refresh_tokens == [] and fake_db.patients == []
    assert body["registration_token"] not in str(fake_db.registrations)  # stored hashed only

    response = register(client, body["registration_token"])
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["patient"] == {
        "id": 1, "patient_code": "MER-PAT-0000001", "name": "Zubeida Quill", "relationship": "SELF", "is_self": True,
        "date_of_birth": "1991-04-23", "gender": "Female"}
    assert result["patients"] == [result["patient"]]
    assert fake_db.refresh_tokens[0]["device_id"] == "device-1"
    listed = client.get(BASE + "/patients", headers={"Authorization": f"Bearer {result['access_token']}"})
    assert listed.json()["primary_patient_id"] == 1
    assert refresh(client, result["refresh_token"]).status_code == 200
    assert [(a["patient_id"], a["channel"]) for a in fake_db.registration_audit] == [(1, "MOBILE_APP")]


def test_registered_number_signs_in_as_before(client, fake_db, whatsapp):
    fake_db.add_patient(1, phone=PHONE)
    assert set(login(client, whatsapp)) == {"access_token", "refresh_token", "expires_in", "patients"}
    assert fake_db.registrations == []


def test_same_otp_rules_for_a_new_number(client, whatsapp, clock):
    for _ in range(5):
        assert request_otp(client, NEW).status_code == 202
        assert_error(request_otp(client, NEW), 429, "RATE_LIMITED")
        clock.advance(seconds=31)
    assert_error(request_otp(client, NEW), 429, "RATE_LIMITED")


def test_landline_gets_no_code(client, whatsapp):
    assert_error(request_otp(client, "+914424641234"), 422, "VALIDATION_ERROR")
    assert whatsapp.sent == []


# ─── The token ───────────────────────────────────────────────────────────────

def test_token_is_for_one_patient_and_a_retry_returns_the_same(client, fake_db, whatsapp):
    token = new_token(client, whatsapp)
    first = register(client, token).json()
    again = register(client, token)
    other = register(client, token, first_name="Somebody", date_of_birth="1980-01-01")
    assert again.status_code == other.status_code == 200
    assert first["patient"] == again.json()["patient"] == other.json()["patient"]
    assert len(fake_db.patients) == len(fake_db.registration_audit) == 1


def test_token_expires_after_10_minutes(client, fake_db, whatsapp, clock):
    token = new_token(client, whatsapp)
    clock.advance(seconds=600)
    assert_error(register(client, token), 401, "UNAUTHORIZED")
    assert fake_db.patients == []


def test_used_token_expires_too(client, whatsapp, clock):
    token = new_token(client, whatsapp)
    assert register(client, token).status_code == 200
    clock.advance(seconds=600)
    assert_error(register(client, token), 401, "UNAUTHORIZED")


def test_tokens_only_work_for_their_own_purpose(client, fake_db, whatsapp):
    fake_db.add_patient(1, phone=PHONE)
    session = login(client, whatsapp)
    for token in (session["access_token"], session["refresh_token"], "x" * 64):
        assert_error(register(client, token), 401, "UNAUTHORIZED")
    assert_error(client.post(BASE + "/auth/register", json=PERSON), 401, "UNAUTHORIZED")

    token = new_token(client, whatsapp)
    assert_error(client.get(BASE + "/patients", headers={"Authorization": f"Bearer {token}"}), 401, "UNAUTHORIZED")
    assert_error(refresh(client, token), 401, "UNAUTHORIZED")
    fake_db.registrations[-1]["scope"] = "other"
    assert_error(register(client, token), 401, "UNAUTHORIZED")


def test_phone_comes_from_the_token_only(client, fake_db, whatsapp):
    token = new_token(client, whatsapp)
    assert register(client, token, phone="+919999900000", whatsapp_number="+919999900000").status_code == 200
    assert (fake_db.patients[0]["phone"], fake_db.patients[0]["whatsapp_number"]) == (NEW, NEW)


# ─── Details ─────────────────────────────────────────────────────────────────

def days_ago(years, days=0):
    today = hospital_time.today()
    return (date(today.year - years, today.month, min(today.day, 28)) - timedelta(days=days)).isoformat()


@pytest.mark.parametrize("changes", [
    {"first_name": ""}, {"first_name": "   "}, {"first_name": "a" * 61}, {"first_name": "R2D2"}, {"first_name": "<b>"},
    {"first_name": "."}, {"last_name": "b" * 61}, {"last_name": "12"}, {"gender": "Unknown"}, {"gender": None},
    {"date_of_birth": "23-04-1991"}, {"date_of_birth": (hospital_time.today() + timedelta(days=1)).isoformat()},
    {"date_of_birth": days_ago(120, 5)},
])
def test_refused_details_can_be_corrected_with_the_same_token(client, fake_db, whatsapp, changes):
    token = new_token(client, whatsapp)
    assert_error(register(client, token, **changes), 422, "VALIDATION_ERROR")
    assert fake_db.patients == []
    assert register(client, token).status_code == 200


@pytest.mark.parametrize("changes", [
    {"first_name": "a" * 60}, {"first_name": "மீனாட்சி", "last_name": ""}, {"last_name": "O'Neil-Rao Jr."},
    {"date_of_birth": hospital_time.today().isoformat()}, {"gender": "other"},
])
def test_accepted_details(client, whatsapp, changes):
    assert register(client, new_token(client, whatsapp), **changes).status_code == 200


def test_last_name_is_optional(client, whatsapp):
    response = client.post(BASE + "/auth/register", json={k: v for k, v in PERSON.items() if k != "last_name"},
                           headers={"Authorization": f"Bearer {new_token(client, whatsapp)}"})
    assert response.json()["patient"]["name"] == "Zubeida"


# ─── Duplicates and limits ───────────────────────────────────────────────────

def test_duplicate_signs_in_to_the_existing_patient(client, fake_db, whatsapp):
    token = new_token(client, whatsapp)
    # Registered on WhatsApp in the meantime.
    fake_db.add_patient(7, phone=NEW, first_name="ZUBEIDA", last_name="Quill", date_of_birth=date(1991, 4, 23))
    result = register(client, token).json()
    assert result["patient"]["id"] == 7 and result["access_token"]
    assert len(fake_db.patients) == 1 and fake_db.registration_audit == []


def test_3_registrations_per_phone_per_day(client, fake_db, whatsapp, clock):
    def one_more(name):
        fake_db.patients.clear()  # otherwise the number signs in
        clock.advance(hours=1)
        return register(client, new_token(client, whatsapp), first_name=name)

    assert [one_more(name).status_code for name in ("Aa", "Bb", "Cc")] == [200] * 3
    assert_error(one_more("Dd"), 429, "RATE_LIMITED")
    assert fake_db.patients == [] and len(fake_db.registration_audit) == 3
    clock.advance(hours=22)
    assert one_more("Dd").status_code == 200


def test_20_registrations_per_ip_per_hour(client, fake_db):
    for _ in range(20):
        assert register(client, "x" * 64).status_code == 401
    assert_error(register(client, "x" * 64), 429, "RATE_LIMITED")
    fake_db.add_patient(1, phone=PHONE)
    assert request_otp(client).status_code == 202  # counted separately


# ─── Only inactive patients ──────────────────────────────────────────────────

def assert_needs_the_hospital(response):
    body = assert_error(response, 403, "RECORD_INACTIVE")
    assert body["message"] == "Your record needs the hospital's help. Please contact the front desk."


@pytest.mark.parametrize("link", [{"phone": NEW}, {"phone": "+919810000001", "whatsapp_number": NEW},
                                  {"guardian_phone": NEW, "is_dependent": True}])
def test_number_with_only_inactive_patients_cannot_register(client, fake_db, whatsapp, link):
    fake_db.add_patient(1, status="INACTIVE", **link)
    assert request_otp(client, NEW).status_code == 202  # says nothing before the number is verified
    assert_needs_the_hospital(verify(client, sent_code(whatsapp), NEW))
    assert fake_db.registrations == [] and fake_db.refresh_tokens == [] and len(fake_db.patients) == 1


def test_one_active_patient_is_enough_to_sign_in(client, fake_db, whatsapp):
    fake_db.add_patient(1, phone=NEW, status="INACTIVE")
    fake_db.add_patient(2, phone=NEW)
    assert [p["id"] for p in login(client, whatsapp, NEW)["patients"]] == [2]


def test_patients_that_became_inactive_after_the_token(client, fake_db, whatsapp):
    token = new_token(client, whatsapp)
    fake_db.add_patient(1, phone=NEW, status="INACTIVE")
    assert_needs_the_hospital(register(client, token))
    assert len(fake_db.patients) == 1

    fake_db.patients.clear()
    assert register(client, token).status_code == 200
    fake_db.patients[0]["status"] = "INACTIVE"
    assert_needs_the_hospital(register(client, token))  # a retry


def test_switched_off_keeps_the_old_answer_for_inactive_patients(client, fake_db, monkeypatch):
    monkeypatch.setenv("SELF_REGISTRATION_ENABLED", "false")
    fake_db.add_patient(1, phone=NEW, status="INACTIVE")
    assert_error(request_otp(client, NEW), 404, "NOT_REGISTERED")


# ─── SELF_REGISTRATION_ENABLED ───────────────────────────────────────────────

def test_switched_off(client, fake_db, whatsapp, clock, monkeypatch):
    token = new_token(client, whatsapp)
    clock.advance(seconds=31)
    assert request_otp(client, NEW).status_code == 202
    monkeypatch.setenv("SELF_REGISTRATION_ENABLED", "false")
    sent = len(whatsapp.sent)
    assert_error(verify(client, sent_code(whatsapp), NEW), 404, "NOT_REGISTERED")
    assert_error(register(client, token), 404, "NOT_REGISTERED")
    assert_error(request_otp(client, "+919810000078"), 404, "NOT_REGISTERED")
    assert len(whatsapp.sent) == sent and fake_db.patients == []
    fake_db.add_patient(1, phone=PHONE)
    assert login(client, whatsapp)["access_token"]


@pytest.mark.parametrize("value,expected", [(None, True), ("", True), ("true", True), ("FALSE", False), ("0", False)])
def test_flag_values(monkeypatch, value, expected):
    monkeypatch.delenv("SELF_REGISTRATION_ENABLED", raising=False)
    if value is not None:
        monkeypatch.setenv("SELF_REGISTRATION_ENABLED", value)
    assert registration_service.enabled() is expected


# ─── Privacy ─────────────────────────────────────────────────────────────────

def test_no_personal_data_in_logs(client, fake_db, whatsapp, caplog, capfd, monkeypatch):
    with caplog.at_level(logging.DEBUG):
        token = new_token(client, whatsapp)
        code = sent_code(whatsapp)
        register(client, token, first_name="Zubeida9")
        tokens = register(client, token).json()
        register(client, token)

        def broken(*args, **kwargs):
            raise RuntimeError(f"{PERSON} {NEW}")
        monkeypatch.setattr(repo, "registration_get_for_update", broken)
        assert register(client, token).status_code == 500
    out, err = capfd.readouterr()
    logged = caplog.text + out + err
    assert "Patient 1 registered" in logged and "RuntimeError" in logged
    for secret in ("Zubeida", "Quill", "1991", NEW[-10:], code, token, tokens["access_token"], tokens["refresh_token"]):
        assert secret not in logged


# ─── The shared patient service ──────────────────────────────────────────────

class Cursor:
    """Records the SQL of repo and patient_service. It is its own connection."""
    description = ()

    def __init__(self):
        self.calls = []
        self.connection = self

    def cursor(self):
        return self

    def close(self):
        pass

    def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), params))

    def fetchone(self):
        sql, params = self.calls[-1]
        if "nextval" in sql:
            return (1004510,)
        return params[:8] if sql.startswith("INSERT INTO patients") else None


def test_patient_is_created_by_the_shared_service(monkeypatch):
    from services import patient_service

    calls = []
    real = patient_service.register_new_patient
    monkeypatch.setattr(patient_service, "register_new_patient", lambda **kw: calls.append(kw) or real(**kw))
    cur = Cursor()
    new_id = repo.patient_register(cur, first_name="Zubeida", last_name="", date_of_birth=date(1991, 4, 23),
                                   gender="Other", phone=NEW)
    assert new_id == 1004510 and len(calls) == 1
    sql, params = next(c for c in cur.calls if c[0].startswith("INSERT INTO patients"))
    row = dict(zip(sql.split("(", 1)[1].split(")", 1)[0].replace(" ", "").split(","), params))
    assert row["patient_code"] == "MER-PAT-1004510" and row["gender"] == "Other"
    assert row["phone"] == row["whatsapp_number"] == NEW
    # Nothing is made up.
    assert [row[c] for c in ("blood_group", "address", "city", "state", "pincode", "email")] == [None] * 6


def test_audit_row_has_no_personal_data(clock):
    cur = Cursor()
    repo.patient_registration_audit(cur, 5, clock())
    sql, params = cur.calls[0]
    assert sql.startswith("INSERT INTO audit_logs") and "'CREATE_PATIENT'" in sql
    assert params == (5, json.dumps({"channel": "MOBILE_APP"}), clock())
