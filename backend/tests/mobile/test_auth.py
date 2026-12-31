"""Mobile OTP login, refresh rotation, logout and access checks (contract #2-5)."""
import logging

import pytest

from api.auth_helper import decode_token, encode_token, require_patient_auth
from mobile_api.services import otp_service, patient_scope, token_service

BASE = "/api/mobile/v1"
PHONE = "+919810009255"


@pytest.fixture
def registered(fake_db):
    fake_db.add_patient(1, phone=PHONE, first_name="Asha")
    return fake_db


def request_otp(client, phone=PHONE):
    return client.post(BASE + "/auth/otp/request", json={"phone": phone})


def sent_code(whatsapp):
    return whatsapp.sent[-1]["components"][0]["parameters"][0]["text"]


def verify(client, otp, phone=PHONE, device_id="device-1"):
    return client.post(BASE + "/auth/otp/verify", json={"phone": phone, "otp": otp, "device_id": device_id})


def login(client, whatsapp, phone=PHONE):
    assert request_otp(client, phone).status_code == 202
    resp = verify(client, sent_code(whatsapp), phone)
    assert resp.status_code == 200, resp.json()
    return resp.json()


def wrong(code):
    return f"{(int(code) + 1) % 10**6:06d}"


def assert_error(resp, status, code):
    assert resp.status_code == status, resp.json()
    assert resp.json()["error_code"] == code
    return resp.json()


# ─── OTP request ─────────────────────────────────────────────────────────────

def test_request_otp_happy_path(client, registered, whatsapp):
    resp = request_otp(client, "98100 09255")  # any format normalises to the same account
    assert resp.status_code == 202
    assert resp.json() == {"expires_in": 300, "resend_after": 30}
    assert len(registered.otps) == 1
    row = registered.otps[0]
    assert row["phone"] == PHONE
    code = sent_code(whatsapp)
    assert len(code) == 6 and code.isdigit()
    assert code not in row["code_hash"] and len(row["code_hash"]) == 64  # only the HMAC is stored
    assert whatsapp.sent[-1]["to"] == "919810009255"
    assert whatsapp.sent[-1]["language"] == "en"


def test_template_name_from_env(client, registered, whatsapp, monkeypatch):
    monkeypatch.setenv("MOBILE_OTP_TEMPLATE_NAME", "hospital_otp_v2")
    request_otp(client)
    assert whatsapp.sent[-1]["template"] == "hospital_otp_v2"


def test_unknown_phone_not_registered(client, registered, whatsapp, monkeypatch):
    monkeypatch.setenv("SELF_REGISTRATION_ENABLED", "false")
    assert_error(request_otp(client, "+919000000001"), 404, "NOT_REGISTERED")
    assert registered.otps == [] and whatsapp.sent == []


def test_inactive_patient_not_registered(client, fake_db, whatsapp, monkeypatch):
    monkeypatch.setenv("SELF_REGISTRATION_ENABLED", "false")
    fake_db.add_patient(1, phone=PHONE, status="INACTIVE")
    assert_error(request_otp(client), 404, "NOT_REGISTERED")


def test_invalid_phone_validation_error(client, registered):
    assert_error(request_otp(client, "abcdefg"), 422, "VALIDATION_ERROR")


def test_resend_wait_30_seconds(client, registered, clock):
    assert request_otp(client).status_code == 202
    clock.advance(seconds=10)
    body = assert_error(request_otp(client), 429, "RATE_LIMITED")
    assert "20 seconds" in body["message"] or "21 seconds" in body["message"]
    clock.advance(seconds=21)
    assert request_otp(client).status_code == 202


def test_rate_limit_5_per_hour(client, registered, clock):
    for _ in range(5):
        assert request_otp(client).status_code == 202
        clock.advance(seconds=31)
    assert_error(request_otp(client), 429, "RATE_LIMITED")
    clock.advance(minutes=60)
    assert request_otp(client).status_code == 202


def test_new_code_invalidates_previous(client, registered, whatsapp, clock):
    request_otp(client)
    first = sent_code(whatsapp)
    clock.advance(seconds=31)
    request_otp(client)
    second = sent_code(whatsapp)
    if first != second:
        assert_error(verify(client, first), 400, "OTP_INVALID")
    assert verify(client, second).status_code == 200


def test_send_failure_returns_error_and_does_not_count(client, registered, whatsapp):
    whatsapp.succeed = False
    body = assert_error(request_otp(client), 503, "INTERNAL_ERROR")
    assert "code" in body["message"]
    assert registered.otps == []  # undelivered code removed: no resend wait / hourly count
    whatsapp.succeed = True
    assert request_otp(client).status_code == 202


def test_sender_without_components_fails_closed(client, registered, whatsapp, monkeypatch, caplog):
    def legacy_send(to_number, template_name="hospital_patient_welcome", language_code="en"):
        raise AssertionError("must not be called: it cannot carry the code")

    monkeypatch.setattr(whatsapp, "send_template_message", legacy_send)
    assert_error(request_otp(client), 503, "INTERNAL_ERROR")
    assert registered.otps == []


def test_mock_mode_logs_without_code(client, registered, whatsapp, caplog, monkeypatch):
    whatsapp.mock = True
    generated = []
    real_generate = otp_service.generate_code
    monkeypatch.setattr(otp_service, "generate_code", lambda: generated.append(real_generate()) or generated[-1])
    with caplog.at_level(logging.INFO, logger="mobile_api"):
        assert request_otp(client).status_code == 202
    assert whatsapp.sent == []
    assert "OTP sent (mock)" in caplog.text
    assert generated[0] not in caplog.text
    assert "9810009255" not in caplog.text  # phone is masked in logs


# ─── DEV_FIXED_OTP ───────────────────────────────────────────────────────────

def test_dev_fixed_otp(client, registered, whatsapp, monkeypatch, caplog):
    monkeypatch.setenv("DEV_FIXED_OTP", "123456")
    assert request_otp(client).status_code == 202
    assert "DEV_FIXED_OTP" in caplog.text and "123456" not in caplog.text
    assert whatsapp.sent == []  # nothing sent
    assert verify(client, "123456").status_code == 200


def test_dev_fixed_otp_ignored_in_production(client, registered, whatsapp, monkeypatch):
    monkeypatch.setenv("DEV_FIXED_OTP", "123456")
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert request_otp(client).status_code == 202
    assert len(whatsapp.sent) == 1
    if sent_code(whatsapp) != "123456":
        assert_error(verify(client, "123456"), 400, "OTP_INVALID")


def test_dev_fixed_otp_must_be_6_digits(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("DEV_FIXED_OTP", "1234")
    assert otp_service.dev_fixed_otp() is None


# ─── OTP verify ──────────────────────────────────────────────────────────────

def test_verify_happy_path(client, registered, whatsapp):
    registered.add_patient(2, phone=None, guardian_patient_id=1, is_dependent=True,
                           relationship_to_contact="Daughter", first_name="Mia")
    body = login(client, whatsapp)
    assert set(body) == {"access_token", "refresh_token", "expires_in", "patients"}
    assert body["expires_in"] == 1800
    assert [p["id"] for p in body["patients"]] == [1, 2]
    assert body["patients"][0] == {
        "id": 1, "patient_code": "PT00001", "name": "Asha Patient", "relationship": "SELF",
        "is_self": True, "date_of_birth": None, "gender": "F",
    }
    assert body["patients"][1]["relationship"] == "DAUGHTER"
    assert body["patients"][1]["is_self"] is False
    payload = decode_token(body["access_token"])
    assert payload["role"] == "PATIENT" and payload["patient_id"] == 1 and payload["phone"] == PHONE
    assert payload["exp"] - payload["iat"] == 1800
    assert registered.otps[0]["consumed_at"] is not None
    assert registered.refresh_tokens[0]["device_id"] == "device-1"
    assert body["refresh_token"] not in str(registered.refresh_tokens)  # stored hashed only


def test_code_is_single_use(client, registered, whatsapp):
    request_otp(client)
    code = sent_code(whatsapp)
    assert verify(client, code).status_code == 200
    assert_error(verify(client, code), 400, "OTP_EXPIRED")


def test_wrong_otp(client, registered, whatsapp):
    request_otp(client)
    body = assert_error(verify(client, wrong(sent_code(whatsapp))), 400, "OTP_INVALID")
    assert "4 attempts left" in body["message"]
    assert registered.otps[0]["attempts"] == 1  # persisted despite the error


def test_verify_without_request(client, registered):
    assert_error(verify(client, "123456"), 400, "OTP_INVALID")


def test_expired_otp(client, registered, whatsapp, clock):
    request_otp(client)
    code = sent_code(whatsapp)
    clock.advance(seconds=301)
    assert_error(verify(client, code), 400, "OTP_EXPIRED")


def test_attempts_lock(client, registered, whatsapp, clock):
    request_otp(client)
    code = sent_code(whatsapp)
    for _ in range(4):
        assert_error(verify(client, wrong(code)), 400, "OTP_INVALID")
    assert_error(verify(client, wrong(code)), 429, "OTP_LOCKED")
    assert_error(verify(client, code), 429, "OTP_LOCKED")  # even the right code is refused now
    clock.advance(seconds=31)
    request_otp(client)
    assert verify(client, sent_code(whatsapp)).status_code == 200


def test_bad_otp_format_is_validation_error(client, registered):
    body = assert_error(verify(client, "12ab"), 422, "VALIDATION_ERROR")
    assert "12ab" not in body["message"]


# ─── Refresh / logout ────────────────────────────────────────────────────────

def refresh(client, token):
    return client.post(BASE + "/auth/refresh", json={"refresh_token": token})


def test_refresh_rotation(client, registered, whatsapp):
    first = login(client, whatsapp)
    resp = refresh(client, first["refresh_token"])
    assert resp.status_code == 200
    second = resp.json()
    assert set(second) == {"access_token", "refresh_token", "expires_in"}
    assert second["refresh_token"] != first["refresh_token"]
    old, new = registered.refresh_tokens
    assert old["revoked_at"] is not None and old["replaced_by"] == new["id"]
    assert new["revoked_at"] is None and new["device_id"] == "device-1"
    assert refresh(client, second["refresh_token"]).status_code == 200


def test_refresh_reuse_revokes_everything(client, registered, whatsapp, clock):
    first = login(client, whatsapp)
    second = refresh(client, first["refresh_token"]).json()
    clock.advance(seconds=31)
    # attacker (or a buggy client) replays the rotated token after the 30s grace window
    assert_error(refresh(client, first["refresh_token"]), 401, "UNAUTHORIZED")
    assert all(r["revoked_at"] is not None for r in registered.refresh_tokens)
    assert_error(refresh(client, second["refresh_token"]), 401, "UNAUTHORIZED")


def test_reuse_only_revokes_that_phone(client, registered, whatsapp, clock):
    registered.add_patient(9, phone="+919810009999")
    other = login(client, whatsapp, "+919810009999")
    first = login(client, whatsapp)
    refresh(client, first["refresh_token"])
    clock.advance(seconds=31)
    refresh(client, first["refresh_token"])  # reuse after grace window
    assert refresh(client, other["refresh_token"]).status_code == 200


def test_refresh_retry_within_grace_window_returns_same_tokens(client, registered, whatsapp, clock):
    first = login(client, whatsapp)
    second = refresh(client, first["refresh_token"]).json()
    clock.advance(seconds=15)
    retry = refresh(client, first["refresh_token"])
    assert retry.status_code == 200
    assert retry.json() == second
    assert refresh(client, second["refresh_token"]).status_code == 200


def test_refresh_reuse_after_grace_window_revokes(client, registered, whatsapp, clock):
    first = login(client, whatsapp)
    second = refresh(client, first["refresh_token"]).json()
    clock.advance(seconds=31)
    assert_error(refresh(client, first["refresh_token"]), 401, "UNAUTHORIZED")
    assert_error(refresh(client, second["refresh_token"]), 401, "UNAUTHORIZED")


def test_refresh_grace_retry_does_not_affect_other_device(client, registered, whatsapp, clock):
    device1 = login(client, whatsapp)
    clock.advance(seconds=31)
    request_otp(client)
    device2 = verify(client, sent_code(whatsapp), device_id="device-2").json()
    rotated1 = refresh(client, device1["refresh_token"]).json()
    clock.advance(seconds=10)
    retry1 = refresh(client, device1["refresh_token"])
    assert retry1.status_code == 200
    assert retry1.json() == rotated1
    assert refresh(client, device2["refresh_token"]).status_code == 200


def test_refresh_expired(client, registered, whatsapp, clock):
    first = login(client, whatsapp)
    clock.advance(days=30, seconds=1)
    assert_error(refresh(client, first["refresh_token"]), 401, "UNAUTHORIZED")


def test_refresh_unknown_token(client, registered):
    assert_error(refresh(client, "x" * 64), 401, "UNAUTHORIZED")


def test_logout_revokes_refresh_token(client, registered, whatsapp):
    tokens = login(client, whatsapp)
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    resp = client.post(BASE + "/auth/logout", json={"refresh_token": tokens["refresh_token"]}, headers=headers)
    assert resp.status_code == 204
    assert_error(refresh(client, tokens["refresh_token"]), 401, "UNAUTHORIZED")


def test_logout_cannot_revoke_another_accounts_token(client, registered, whatsapp):
    registered.add_patient(9, phone="+919810009999")
    other = login(client, whatsapp, "+919810009999")
    mine = login(client, whatsapp)
    headers = {"Authorization": f"Bearer {mine['access_token']}"}
    client.post(BASE + "/auth/logout", json={"refresh_token": other["refresh_token"]}, headers=headers)
    assert refresh(client, other["refresh_token"]).status_code == 200


def test_logout_requires_auth(client, registered):
    assert_error(client.post(BASE + "/auth/logout", json={"refresh_token": "x" * 64}), 401, "UNAUTHORIZED")


# ─── Access tokens & deps ────────────────────────────────────────────────────

def test_staff_and_demo_tokens_rejected_by_mobile_deps(client, registered, monkeypatch):
    monkeypatch.setenv("RAG_DEV_MODE", "1")
    staff = encode_token({"user_id": 1, "role": "ADMIN", "username": "admin"})
    for token in (staff, "demo-session-token", "garbage"):
        resp = client.post(BASE + "/auth/logout", json={"refresh_token": "x" * 64},
                           headers={"Authorization": f"Bearer {token}"})
        assert_error(resp, 401, "UNAUTHORIZED")


def test_expired_access_token_rejected(registered, clock):
    token = token_service.make_access_token(PHONE, 1)
    payload = decode_token(token)
    expired = encode_token({**payload, "exp": payload["iat"] - 1})
    assert token_service.read_access_token(expired) is None


def test_access_token_works_with_existing_require_patient_auth(registered):
    from fastapi.security import HTTPAuthorizationCredentials

    token = token_service.make_access_token(PHONE, 1)
    user = require_patient_auth(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
    assert user["role"] == "PATIENT" and user["patient_id"] == 1


def test_require_patient_access(client, registered, monkeypatch):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient
    from mobile_api.deps import require_patient_access
    from mobile_api.errors import MobileRoute
    from fastapi import APIRouter

    registered.add_patient(2, guardian_patient_id=1, is_dependent=True)          # dependent via chain
    registered.add_patient(3, guardian_patient_id=2, is_dependent=True)          # grandchild via chain
    registered.add_patient(4, guardian_phone="9810009255", is_dependent=True)    # via guardian_phone
    registered.add_patient(5, phone="+919810009255", created_at=None)            # shares the phone
    registered.add_patient(6, phone="+919000000006")                             # someone else
    registered.add_patient(7, guardian_patient_id=6, is_dependent=True)          # someone else's child

    probe = APIRouter(prefix=BASE, route_class=MobileRoute)

    @probe.get("/_probe/patients/{patient_id}")
    def get_one(patient_id: int = Depends(require_patient_access)):
        return {"ok": patient_id}

    app = FastAPI()
    app.include_router(probe)
    c = TestClient(app, raise_server_exceptions=False)
    headers = {"Authorization": f"Bearer {token_service.make_access_token(PHONE, 1)}"}
    for pid in (1, 2, 3, 4, 5):
        assert c.get(f"{BASE}/_probe/patients/{pid}", headers=headers).json() == {"ok": pid}
    for pid in (6, 7, 999):
        assert_error(c.get(f"{BASE}/_probe/patients/{pid}", headers=headers), 403, "FORBIDDEN_PATIENT")
    assert_error(c.get(f"{BASE}/_probe/patients/1"), 401, "UNAUTHORIZED")


# ─── Primary patient / relationships ─────────────────────────────────────────

def test_primary_is_oldest_non_dependent_with_phone():
    from datetime import datetime, timezone

    rows = [
        {"id": 1, "direct_match": True, "is_dependent": True, "created_at": datetime(2020, 1, 1, tzinfo=timezone.utc)},
        {"id": 2, "direct_match": True, "is_dependent": False, "created_at": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        {"id": 3, "direct_match": True, "is_dependent": False, "created_at": datetime(2022, 1, 1)},  # naive
        {"id": 4, "direct_match": False, "is_dependent": False, "created_at": datetime(2019, 1, 1, tzinfo=timezone.utc)},
    ]
    assert patient_scope.pick_primary(rows)["id"] == 3


def test_primary_falls_back_to_first():
    rows = [{"id": 8, "direct_match": False, "is_dependent": True}, {"id": 5, "direct_match": True, "is_dependent": True}]
    assert patient_scope.pick_primary(rows)["id"] == 5


@pytest.mark.parametrize("raw,expected", [
    ("Spouse", "SPOUSE"), ("wife", "SPOUSE"), ("HUSBAND", "SPOUSE"), ("son", "SON"), ("Daughter", "DAUGHTER"),
    ("father", "FATHER"), ("Mother", "MOTHER"), ("Self", "OTHER"), ("CHILD", "CHILD"), ("Cousin", "OTHER"), (None, "FAMILY"), (" ", "FAMILY"),
])
def test_contract_relationship(raw, expected):
    assert patient_scope.contract_relationship(raw) == expected
