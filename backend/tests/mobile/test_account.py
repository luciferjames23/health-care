"""Contract #24-25: the masked number and the language of the account."""
import pytest

from mobile_api.services import token_service

PHONE = "+919810009201"
OTHER_PHONE = "+919810009999"
URL = "/api/mobile/v1/account"


def auth(phone, pid):
    return {"Authorization": f"Bearer {token_service.make_access_token(phone, pid)}"}


@pytest.fixture(autouse=True)
def accounts(fake_db, clock, monkeypatch):
    monkeypatch.delenv("ALLOW_SELF_IDENTITY_EDIT", raising=False)
    fake_db.add_patient(1, PHONE, preferred_language="English")
    fake_db.add_patient(2, PHONE, is_dependent=True, guardian_patient_id=1, preferred_language="ENGLISH")
    fake_db.add_patient(50, OTHER_PHONE, preferred_language="Hindi")


def stored(fake_db):
    return {p["id"]: p["preferred_language"] for p in fake_db.patients}


def test_only_the_last_four_digits_are_returned(client):
    r = client.get(URL, headers=auth(PHONE, 1))
    assert (r.status_code, r.json()) == (200, {"phone_last4": "9201", "language": "en", "can_edit_self": True,
                                               "notifications_enabled": True})


@pytest.mark.parametrize("value,code", [("Tamil", "ta"), ("URDU", "ur"), (None, "en"), ("", "en"), ("Klingon", "en")])
def test_stored_language(client, fake_db, value, code):
    fake_db.patients[0]["preferred_language"] = value
    assert client.get(URL, headers=auth(PHONE, 1)).json()["language"] == code


@pytest.mark.parametrize("code,name", [("en", "English"), ("ta", "Tamil"), ("hi", "Hindi"), ("te", "Telugu"),
                                       ("ml", "Malayalam"), ("kn", "Kannada"), ("ur", "Urdu")])
def test_language_is_saved_for_this_account_only(client, fake_db, code, name):
    assert client.put(URL, headers=auth(PHONE, 1), json={"language": code}).status_code == 200
    assert client.get(URL, headers=auth(PHONE, 1)).json()["language"] == code  # also after a new sign-in
    assert stored(fake_db) == {1: name, 2: "ENGLISH", 50: "Hindi"}


@pytest.mark.parametrize("body", [{}, {"language": "fr"}, {"language": None}, {"language": "Tamil"},
                                  {"notifications_enabled": None}, {"notifications_enabled": "false"},
                                  {"notifications_enabled": 0}, {"language": "ta", "notifications_enabled": "yes"}])
def test_bad_language(client, fake_db, body):
    r = client.put(URL, headers=auth(PHONE, 1), json=body)
    assert (r.status_code, r.json()["error_code"]) == (422, "VALIDATION_ERROR")
    assert stored(fake_db)[1] == "English"


@pytest.mark.parametrize("value,allowed", [("", True), ("true", True), ("TRUE", True), ("false", False),
                                           (" False ", False), ("0", False)])
def test_self_edit_setting(client, monkeypatch, value, allowed):
    monkeypatch.setenv("ALLOW_SELF_IDENTITY_EDIT", value)
    assert client.get(URL, headers=auth(PHONE, 1)).json()["can_edit_self"] is allowed


def test_notifications_setting_is_per_account(client, fake_db):
    r = client.put(URL, headers=auth(PHONE, 1), json={"notifications_enabled": False})
    assert (r.status_code, r.json()["notifications_enabled"], r.json()["language"]) == (200, False, "en")
    assert client.get(URL, headers=auth(PHONE, 1)).json()["notifications_enabled"] is False
    assert client.get(URL, headers=auth(OTHER_PHONE, 50)).json()["notifications_enabled"] is True
    assert stored(fake_db)[1] == "English"  # the language is left as it was


def test_language_and_notifications_together(client, fake_db):
    r = client.put(URL, headers=auth(PHONE, 1), json={"language": "ta", "notifications_enabled": False})
    assert (r.json()["language"], r.json()["notifications_enabled"]) == ("ta", False)
    r = client.put(URL, headers=auth(PHONE, 1), json={"language": "hi"})
    assert (r.json()["language"], r.json()["notifications_enabled"]) == ("hi", False)
