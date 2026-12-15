"""Contract #22-23: push device tokens."""
import logging

import pytest

from mobile_api.services import device_service, repo, token_service

PHONE, OTHER = "+919810009201", "+919810009999"
URL = "/api/mobile/v1/devices"
TOKEN = "dGVzdA-_x:APA91b" + "a" * 140


@pytest.fixture
def api(client, fake_db, clock, monkeypatch):
    monkeypatch.setattr(device_service, "_now", clock)
    fake_db.add_patient(1, PHONE)
    fake_db.add_patient(50, OTHER)
    headers = {p: {"Authorization": f"Bearer {token_service.make_access_token(p, pid)}"}
               for p, pid in ((PHONE, 1), (OTHER, 50))}

    class Api:
        def post(self, phone=PHONE, **changes):
            body = {"token": TOKEN, "platform": "android", "device_id": "device-1", **changes}
            return client.post(URL, headers=headers[phone], json={k: v for k, v in body.items() if v is not None})

        def delete(self, phone=PHONE, token=TOKEN):
            return client.delete(f"{URL}/{token}", headers=headers[phone])
    return Api()


def assert_error(response, status, code):
    assert (response.status_code, response.json()["error_code"]) == (status, code), response.text
    assert set(response.json()) == {"error_code", "message"}


def test_login_required(client, fake_db):
    assert_error(client.post(URL, json={"token": TOKEN, "platform": "ios", "device_id": "d"}), 401, "UNAUTHORIZED")
    assert_error(client.delete(f"{URL}/{TOKEN}"), 401, "UNAUTHORIZED")


def test_register(api, fake_db, clock):
    r = api.post()
    assert (r.status_code, r.content) == (204, b"")
    assert fake_db.devices == {TOKEN: {"phone": PHONE, "platform": "android", "device_id": "device-1",
                                       "created_at": clock.now, "last_seen_at": clock.now, "revoked_at": None}}


def test_registering_again_updates_the_same_row(api, fake_db, clock):
    created = clock.now
    api.post()
    clock.advance(days=1)
    assert api.post(platform="ios", device_id="device-2").status_code == 204
    assert len(fake_db.devices) == 1
    row = fake_db.devices[TOKEN]
    assert (row["platform"], row["device_id"]) == ("ios", "device-2")
    assert (row["created_at"], row["last_seen_at"]) == (created, clock.now)


def test_token_moves_to_the_account_that_logs_in_on_the_phone(api, fake_db):
    api.post()
    assert api.post(phone=OTHER).status_code == 204
    assert fake_db.devices[TOKEN]["phone"] == OTHER
    assert_error(api.delete(phone=PHONE), 404, "NOT_FOUND")
    assert fake_db.devices[TOKEN]["revoked_at"] is None


def test_delete_by_owner_revokes_and_can_be_repeated(api, fake_db, clock):
    api.post()
    revoked = clock.now
    assert api.delete().status_code == 204
    clock.advance(minutes=1)
    assert api.delete().status_code == 204
    assert fake_db.devices[TOKEN]["revoked_at"] == revoked  # the row is kept


def test_registering_after_delete_makes_it_active_again(api, fake_db):
    api.post()
    api.delete()
    api.post()
    assert fake_db.devices[TOKEN]["revoked_at"] is None


def test_delete_by_other_account_and_unknown_token_look_the_same(api, fake_db):
    api.post()
    other, unknown = api.delete(phone=OTHER), api.delete(token="b" * 40)
    assert_error(other, 404, "NOT_FOUND")
    assert other.json() == unknown.json() and unknown.status_code == 404
    assert fake_db.devices[TOKEN]["revoked_at"] is None


@pytest.mark.parametrize("changes", [
    {"platform": "windows"}, {"platform": "Android"}, {"platform": None},
    {"token": "short"}, {"token": "a" * 1025}, {"token": "a" * 30 + " b"}, {"token": "a/" * 20}, {"token": None},
    {"device_id": ""}, {"device_id": "d" * 101}, {"device_id": "a\x00b"}, {"device_id": None},
])
def test_bad_input(api, fake_db, changes):
    r = api.post(**changes)
    assert_error(r, 422, "VALIDATION_ERROR")
    assert fake_db.devices == {}
    if changes.get("token"):
        assert changes["token"] not in r.text


def test_bad_token_in_url(api):
    assert_error(api.delete(token="short"), 422, "VALIDATION_ERROR")


@pytest.mark.parametrize("token", ["a" * 20, "a" * 1024, "ExponentPushToken[abcdefghij_KLM-123]"])
def test_accepted_tokens_can_be_deleted(api, token):
    assert api.post(token=token).status_code == 204
    assert api.delete(token=token).status_code == 204


def test_token_is_not_logged_when_the_server_fails(api, monkeypatch, caplog):
    def broken(*args):
        raise RuntimeError("db down")
    monkeypatch.setattr(repo, "device_revoke", broken)
    with caplog.at_level(logging.DEBUG, logger="mobile_api"):
        assert_error(api.delete(), 500, "INTERNAL_ERROR")
    assert "/devices/{token}" in caplog.text and TOKEN not in caplog.text
