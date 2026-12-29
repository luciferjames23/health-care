"""Push notifications to the mobile app: sender, events, reminders, privacy, the account setting.

The Expo push service is never called: requests.post refuses (conftest) and every test that sends
replaces push_sender._post or requests.post with a fake. 15 Dec 2026 is a Tuesday. Hospital time is IST.
"""
import logging
from datetime import date, datetime, timedelta, timezone

import pytest
import requests

import appointment_service as svc
from fakes import connect_appointment_service, freeze_appointment_service
from mobile_api.services import push_notifications as push
from mobile_api.services import push_sender, token_service

PHONE, OTHER = "+919810009201", "+919810009999"
TOKEN, TOKEN_2, OTHER_TOKEN = "ExponentPushToken[aaaaaaaaaaaaaaaaaaaa]", "ExponentPushToken[bbbbbbbbbbbbbbbbbbbb]", \
    "ExponentPushToken[cccccccccccccccccccc]"
IST = timezone(timedelta(hours=5, minutes=30))
WED = date(2026, 12, 16)
SECRET_REASON = "Chest pain and diabetes"


def ist(*args):
    """A hospital-local time as the UTC moment a job run gets."""
    return datetime(*args, tzinfo=IST).astimezone(timezone.utc)


class FakeExpo:
    """Stands in for push_sender._post. Answers like Expo; `gone` tokens get DeviceNotRegistered."""

    def __init__(self):
        self.sends, self.receipt_requests, self.gone, self.receipts = [], [], set(), {}
        self.counter = 0

    def __call__(self, url, payload):
        if url == push_sender.RECEIPTS_URL:
            self.receipt_requests.append(list(payload["ids"]))
            return {"data": {i: self.receipts[i] for i in payload["ids"] if i in self.receipts}}
        assert url == push_sender.SEND_URL
        self.sends.append(list(payload))
        data = []
        for message in payload:
            if message["to"] in self.gone:
                data.append({"status": "error", "message": "not registered",
                             "details": {"error": "DeviceNotRegistered"}})
            else:
                self.counter += 1
                data.append({"status": "ok", "id": f"ticket-{self.counter}"})
        return {"data": data}

    @property
    def messages(self):
        return [m for batch in self.sends for m in batch]


@pytest.fixture
def expo(monkeypatch):
    fake = FakeExpo()
    monkeypatch.setattr(push_sender, "_post", fake)
    return fake


@pytest.fixture
def now(monkeypatch, clock):
    monkeypatch.setattr(push, "_now", clock)
    return clock


@pytest.fixture
def hospital(fake_db, now):
    fake_db.add_department(1, "Cardiology")
    fake_db.add_doctor(10, "Dr. Priya Rao", 1)
    fake_db.add_patient(1, PHONE, first_name="Ravi", last_name="Kumar")
    fake_db.add_patient(2, None, first_name="Mini", last_name="Kumar", is_dependent=True, guardian_patient_id=1)
    fake_db.add_patient(50, OTHER, first_name="Other", last_name="Person")
    fake_db.device_upsert(None, PHONE, TOKEN, "android", "device-1", now.now)
    fake_db.device_upsert(None, OTHER, OTHER_TOKEN, "android", "device-9", now.now)
    return fake_db


def appointment(fake_db, at="10:30", day=WED, status="CONFIRMED", patient_id=1,
                booked=datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)):
    row = fake_db.book(10, day, at, status=status, patient_id=patient_id, reason=SECRET_REASON)
    row["created_at"] = booked
    return row


# ── sender ──

class Response:
    def __init__(self, status=200, body=None):
        self.status_code, self.body = status, body

    def json(self):
        return self.body


def test_sends_in_batches_of_100_and_keeps_the_order(monkeypatch):
    calls = []

    def post(url, json, headers, timeout):
        calls.append((url, len(json), timeout))
        return Response(body={"data": [{"status": "ok", "id": m["to"]} for m in json]})

    monkeypatch.setattr(requests, "post", post)
    messages = [{"to": f"ExponentPushToken[{i:020d}]", "body": "x"} for i in range(250)]
    tickets = push_sender.send(messages)
    assert [c[1] for c in calls] == [100, 100, 50]
    assert {(c[0], c[2]) for c in calls} == {(push_sender.SEND_URL, 5)}
    assert [t["id"] for t in tickets] == [m["to"] for m in messages]


def test_retries_network_errors_only(monkeypatch):
    monkeypatch.setattr(push_sender, "_sleep", lambda s: None)
    answers = [requests.ConnectionError(), requests.Timeout(), Response(body={"data": [{"status": "ok", "id": "t"}]})]

    def flaky(*args, **kwargs):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(requests, "post", flaky)
    assert push_sender.send([{"to": TOKEN}]) == [{"status": "ok", "id": "t"}]
    assert answers == []

    calls = []
    monkeypatch.setattr(requests, "post", lambda *a, **k: calls.append(1) or Response(500, {}))
    assert push_sender.send([{"to": TOKEN}, {"to": TOKEN_2}]) == [{"status": "error"}] * 2
    assert len(calls) == 1  # an HTTP error is not retried


def test_gives_up_after_three_network_errors(monkeypatch, caplog):
    monkeypatch.setattr(push_sender, "_sleep", lambda s: None)
    calls = []

    def down(*args, **kwargs):
        calls.append(1)
        raise requests.ConnectionError(f"cannot send to {TOKEN}")

    monkeypatch.setattr(requests, "post", down)
    with caplog.at_level(logging.DEBUG):
        assert push_sender.send([{"to": TOKEN}]) == [{"status": "error"}]
    assert len(calls) == 3 and TOKEN not in caplog.text


# ── DeviceNotRegistered ──

def test_device_not_registered_in_the_ticket_deletes_the_token(hospital, expo):
    hospital.device_upsert(None, PHONE, TOKEN_2, "ios", "device-2", hospital.patients[0]["created_at"])
    expo.gone.add(TOKEN)
    row = appointment(hospital)
    assert push.send_event(push.BOOKING_CONFIRMED, row["id"]) == 1
    assert set(hospital.devices) == {TOKEN_2, OTHER_TOKEN}
    assert list(hospital.push_tickets) == ["ticket-1"]


def test_receipts_are_read_after_15_minutes_and_remove_gone_tokens(hospital, expo, now):
    hospital.device_upsert(None, PHONE, TOKEN_2, "ios", "device-2", now.now)
    push.send_event(push.BOOKING_CONFIRMED, appointment(hospital)["id"])
    assert set(hospital.push_tickets) == {"ticket-1", "ticket-2"}
    by_token = {v["token"]: k for k, v in hospital.push_tickets.items()}
    expo.receipts = {by_token[TOKEN]: {"status": "error", "details": {"error": "DeviceNotRegistered"}},
                     by_token[TOKEN_2]: {"status": "ok"}}

    assert push.check_receipts(now.now + timedelta(minutes=14)) == 0
    assert expo.receipt_requests == []
    assert push.check_receipts(now.now + timedelta(minutes=15)) == 1
    assert set(hospital.devices) == {TOKEN_2, OTHER_TOKEN}
    assert hospital.push_tickets == {}


def test_tickets_without_receipt_expire_after_a_day(hospital, expo, now):
    push.send_event(push.BOOKING_CONFIRMED, appointment(hospital)["id"])
    push.check_receipts(now.now + timedelta(hours=1))
    assert list(hospital.push_tickets) == ["ticket-1"]  # no receipt yet: asked again next run
    push.check_receipts(now.now + timedelta(hours=25))
    assert hospital.push_tickets == {} and TOKEN in hospital.devices


# ── events ──

@pytest.fixture
def service(hospital, monkeypatch):
    hospital.add_shift(10, "WEDNESDAY", "09:00", "12:00")
    connect_appointment_service(monkeypatch, hospital)
    freeze_appointment_service(monkeypatch, datetime(2026, 12, 15, 8, 0))


def test_booking_cancel_and_reschedule_send_events(service, hospital, push_events):
    booked = svc.book_appointment(1, 10, 1, "2026-12-16", "10:30", patient_reason=SECRET_REASON)
    svc.reschedule_appointment(booked["booking_id"], "2026-12-16", "11:00", "Clash")
    svc.cancel_appointment(booked["booking_id"], "Not needed")
    replaced = svc.book_appointment(1, 10, 1, "2026-12-16", "09:00", replaces_booking_id=None)
    moved = svc.book_appointment(1, 10, 1, "2026-12-16", "09:30", replaces_booking_id=replaced["booking_id"],
                                 replace_reason="Other doctor")
    aid = booked["appointment_id"]
    assert push_events == [("BOOKING_CONFIRMED", aid), ("APPOINTMENT_RESCHEDULED", aid),
                           ("APPOINTMENT_CANCELLED", aid), ("BOOKING_CONFIRMED", replaced["appointment_id"]),
                           ("APPOINTMENT_RESCHEDULED", moved["appointment_id"])]


def test_failed_change_sends_nothing(service, hospital, push_events):
    with pytest.raises(svc.AppointmentError):
        svc.cancel_appointment("APT-UNKNOWN", "x")
    assert push_events == []


@pytest.mark.parametrize("kind,text", [
    (push.BOOKING_CONFIRMED, "Appointment confirmed: tomorrow at 10:30 with Dr. Rao"),
    (push.APPOINTMENT_RESCHEDULED, "Appointment rescheduled to tomorrow at 10:30 with Dr. Rao"),
    (push.APPOINTMENT_CANCELLED, "Appointment cancelled: tomorrow at 10:30 with Dr. Rao"),
])
def test_event_messages(hospital, expo, monkeypatch, kind, text):
    monkeypatch.setattr(push.hospital_time, "today", lambda: date(2026, 12, 15))
    row = appointment(hospital)
    push.send_event(kind, row["id"])
    assert expo.messages == [{"to": TOKEN, "body": text, "data": {"type": kind, "booking_id": row["booking_id"]},
                              "sound": "default", "priority": "high", "channelId": "appointments"}]


def test_dependents_appointment_goes_to_the_guardians_phone_only(hospital, expo):
    push.send_event(push.BOOKING_CONFIRMED, appointment(hospital, patient_id=2)["id"])
    assert [m["to"] for m in expo.messages] == [TOKEN]


def test_reschedule_makes_reminders_due_again(hospital, expo):
    row = appointment(hospital)
    hospital.notification_log[(row["booking_id"], push.REMINDER_24H)] = "earlier"
    hospital.notification_log[("APT-OTHER", push.REMINDER_24H)] = "earlier"
    push.send_event(push.APPOINTMENT_RESCHEDULED, row["id"])
    assert list(hospital.notification_log) == [("APT-OTHER", push.REMINDER_24H)]


def test_a_failing_event_is_quiet(hospital, monkeypatch, caplog):
    def broken(*args):
        raise RuntimeError(f"db down for {PHONE}")
    monkeypatch.setattr(push.repo, "push_appointment", broken)
    with caplog.at_level(logging.DEBUG):
        push._send_event_quietly(push.BOOKING_CONFIRMED, 1)
    assert "RuntimeError" in caplog.text and PHONE not in caplog.text


# ── reminders ──

@pytest.mark.parametrize("moment,expected", [
    (ist(2026, 12, 15, 10, 29), []),
    (ist(2026, 12, 15, 10, 30), [("APPOINTMENT_REMINDER", "Appointment reminder: tomorrow at 10:30 with Dr. Rao")]),
    (ist(2026, 12, 16, 8, 29), [("APPOINTMENT_REMINDER", "Appointment reminder: today at 10:30 with Dr. Rao")]),
    (ist(2026, 12, 16, 8, 30), [("APPOINTMENT_REMINDER", "Appointment reminder: today at 10:30 with Dr. Rao")]),
    (ist(2026, 12, 16, 10, 30), []),  # already started
])
def test_reminder_timing(hospital, expo, moment, expected):
    appointment(hospital)
    push.run_reminders(moment)
    assert [(m["data"]["type"], m["body"]) for m in expo.messages] == expected


def test_24h_then_2h_and_never_twice(hospital, expo):
    row = appointment(hospital)
    for moment in (ist(2026, 12, 15, 10, 30), ist(2026, 12, 15, 10, 35), ist(2026, 12, 16, 8, 30),
                   ist(2026, 12, 16, 8, 35), ist(2026, 12, 16, 8, 35)):
        push.run_reminders(moment)
    assert len(expo.messages) == 2
    assert set(hospital.notification_log) == {(row["booking_id"], push.REMINDER_24H),
                                              (row["booking_id"], push.REMINDER_2H)}


def test_a_reminder_claimed_by_another_process_is_not_sent(hospital, expo):
    row = appointment(hospital)
    hospital.notification_claim(None, row["booking_id"], push.REMINDER_24H, "other process")
    push.run_reminders(ist(2026, 12, 15, 11, 0))
    assert expo.messages == []


def test_booked_late_gets_only_the_2h_reminder(hospital, expo):
    appointment(hospital, booked=ist(2026, 12, 16, 5, 0))
    push.run_reminders(ist(2026, 12, 16, 5, 5))
    assert expo.messages == []
    push.run_reminders(ist(2026, 12, 16, 8, 30))
    assert [m["body"] for m in expo.messages] == ["Appointment reminder: today at 10:30 with Dr. Rao"]


@pytest.mark.parametrize("status", ["CANCELLED", "RESCHEDULED", "COMPLETED", "NO_SHOW", "BOOKED"])
def test_only_confirmed_appointments_get_reminders(hospital, expo, status):
    appointment(hospital, status=status)
    push.run_reminders(ist(2026, 12, 16, 8, 30))
    assert expo.messages == [] and hospital.notification_log == {}


def test_job_runs_reminders_and_receipts(hospital, expo, monkeypatch):
    appointment(hospital)
    assert push.run_job(ist(2026, 12, 16, 8, 30)) == (1, 0)
    monkeypatch.setenv("MOBILE_PUSH_ENABLED", "false")
    appointment(hospital, at="11:00")
    assert push.run_job(ist(2026, 12, 16, 9, 0)) == (0, 0)
    assert len(expo.messages) == 1


# ── privacy ──

def test_no_name_no_reason_and_only_type_and_booking_id(hospital, expo):
    hospital.doctors[0]["last_name"] = "Rao"
    row = appointment(hospital)
    push.send_event(push.BOOKING_CONFIRMED, row["id"])
    push.run_reminders(ist(2026, 12, 16, 8, 30))
    assert len(expo.messages) == 2
    for message in expo.messages:
        text = str({k: v for k, v in message.items() if k != "to"})
        for secret in ("Ravi", "Kumar", "Priya", "Chest", "diabetes", PHONE, "9201"):
            assert secret not in text
        assert set(message["data"]) == {"type", "booking_id"}
        assert "title" not in message


@pytest.mark.parametrize("last_name,display,text", [
    ("Rao", "Dr. Priya Rao", "with Dr. Rao"), (None, "Dr. Priya Rao", "with Dr. Rao"),
    ("", "Dr Asha", "with Dr. Asha"), (None, "Dr.", "with your doctor"), (None, None, "with your doctor"),
])
def test_doctor_surname(last_name, display, text):
    row = {"doctor_last_name": last_name, "doctor_display_name": display, "date": WED,
           "time": datetime(2026, 1, 1, 9, 5).time(), "booking_id": "APT1"}
    assert push.message_text(push.REMINDER_2H, row, date(2026, 12, 1)) == \
        f"Appointment reminder: on Wed 16 Dec at 09:05 {text}"


def test_nothing_personal_is_logged(hospital, expo, now, caplog):
    expo.gone.add(TOKEN)
    with caplog.at_level(logging.DEBUG):
        push.send_event(push.BOOKING_CONFIRMED, appointment(hospital)["id"])
        push.run_reminders(ist(2026, 12, 16, 8, 30))
    for secret in (TOKEN, PHONE, "Ravi", "Rao", SECRET_REASON):
        assert secret not in caplog.text


# ── the account setting and the token ──

def auth(phone=PHONE, pid=1):
    return {"Authorization": f"Bearer {token_service.make_access_token(phone, pid)}"}


def test_setting_off_sends_nothing_and_on_again_sends(client, hospital, expo):
    r = client.put("/api/mobile/v1/account", headers=auth(), json={"notifications_enabled": False})
    assert (r.status_code, r.json()["notifications_enabled"]) == (200, False)
    row = appointment(hospital)
    push.send_event(push.BOOKING_CONFIRMED, row["id"])
    push.run_reminders(ist(2026, 12, 15, 11, 0))
    assert expo.messages == []
    assert client.put("/api/mobile/v1/account", headers=auth(), json={"notifications_enabled": True}).status_code == 200
    push.send_event(push.APPOINTMENT_CANCELLED, row["id"])
    assert [m["to"] for m in expo.messages] == [TOKEN]


def test_token_registered_and_removed_through_devices(client, hospital, expo):
    hospital.devices.clear()
    url = "/api/mobile/v1/devices"
    assert client.post(url, headers=auth(), json={"token": TOKEN_2, "platform": "android",
                                                  "device_id": "d"}).status_code == 204
    row = appointment(hospital)
    push.send_event(push.BOOKING_CONFIRMED, row["id"])
    assert [m["to"] for m in expo.messages] == [TOKEN_2]
    assert client.delete(f"{url}/{TOKEN_2}", headers=auth()).status_code == 204
    push.send_event(push.APPOINTMENT_CANCELLED, row["id"])
    assert len(expo.messages) == 1


def test_another_accounts_token_never_gets_the_appointment(hospital, expo):
    # The other account's number is not the patient's: nothing goes there even if the token is active.
    push.send_event(push.BOOKING_CONFIRMED, appointment(hospital)["id"])
    assert OTHER_TOKEN not in [m["to"] for m in expo.messages]


def test_reminder_not_claimed_without_active_token(hospital, expo, now):
    hospital.devices.clear()
    appointment(hospital)
    assert push.run_reminders(ist(2026, 12, 15, 11, 0)) == 0
    assert hospital.notification_log == {}
    assert expo.messages == []
    hospital.device_upsert(None, PHONE, TOKEN, "android", "device-1", now.now)
    assert push.run_reminders(ist(2026, 12, 15, 11, 5)) == 1
    assert len(expo.messages) == 1


def test_reminder_not_claimed_when_notifications_disabled(client, hospital, expo):
    assert client.put("/api/mobile/v1/account", headers=auth(), json={"notifications_enabled": False}).status_code == 200
    appointment(hospital)
    assert push.run_reminders(ist(2026, 12, 15, 11, 0)) == 0
    assert hospital.notification_log == {}
    assert expo.messages == []
    assert client.put("/api/mobile/v1/account", headers=auth(), json={"notifications_enabled": True}).status_code == 200
    assert push.run_reminders(ist(2026, 12, 15, 11, 5)) == 1
    assert len(expo.messages) == 1


def test_reminder_claim_released_on_network_failure(hospital, expo, monkeypatch):
    appointment(hospital)
    def down(url, payload):
        raise push_sender.PushUnavailable()
    monkeypatch.setattr(push_sender, "_post", down)
    assert push.run_reminders(ist(2026, 12, 15, 11, 0)) == 0
    assert hospital.notification_log == {}
    monkeypatch.setattr(push_sender, "_post", expo)
    assert push.run_reminders(ist(2026, 12, 15, 11, 5)) == 1
    assert len(expo.messages) == 1
