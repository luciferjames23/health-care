"""End-to-end smoke test of the mobile API against a running backend.

Usage, from the backend folder, with the server started using DEV_FIXED_OTP=123456:

    $env:SMOKE_PHONE = "+91XXXXXXXXXX"      # a phone that exists in the patients table
    venv\\Scripts\\python scripts\\mobile_smoke_test.py

It writes to the database the server uses: one dependent ("Smoke Test"), one appointment, chat
messages and a device token. Booking sends the normal emails to the doctor and patient if SMTP is set.
The appointment is cancelled and the dependent set to INACTIVE at the end.
Steps 16-17 sign this phone out of the app everywhere.

Output never contains phone numbers, patient names, OTPs or tokens.
Optional: SMOKE_BASE_URL, SMOKE_OTP (default 123456), SMOKE_OTHER_PATIENT_ID (step 13).
"""
import os
import re
import sys
import time
import uuid

import requests

ROOT = os.environ.get("SMOKE_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
BASE = ROOT + "/api/mobile/v1"
OTP = os.environ.get("SMOKE_OTP", "123456")
DEVICE_TOKEN = "smoke-token-" + "0123456789abcdef"  # the API needs at least 20 characters
PUBLIC = {("get", "/hospital/config"), ("post", "/auth/otp/request"), ("post", "/auth/otp/verify"),
          ("post", "/auth/refresh")}

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Failed(Exception):
    pass


class Smoke:
    def __init__(self, phone):
        self.phone = phone
        self.access = self.refresh = None
        self.patient_id = self.dependent_id = self.doctor_id = None
        self.slots = []
        self.bookings = []
        self.results = []

    # ── helpers ──
    def call(self, method, path, auth=True, **kwargs):
        headers = {"Authorization": f"Bearer {self.access}"} if auth and self.access else {}
        return requests.request(method, BASE + path, headers=headers, timeout=90, **kwargs)

    def expect(self, response, status, error_code=None):
        self.statuses.append(str(response.status_code))
        allowed = status if isinstance(status, tuple) else (status,)
        try:
            body = response.json() if response.content else None
        except ValueError:
            body = None
        got = body.get("error_code") if isinstance(body, dict) else None
        if response.status_code not in allowed or (error_code and got != error_code):
            raise Failed(f"expected {'/'.join(map(str, allowed))} {error_code or ''}".strip()
                         + f", got {response.status_code} {got or ''}".rstrip())
        return body

    def need(self, condition, message):
        if not condition:
            raise Failed(message)

    def step(self, number, title, func):
        self.statuses = []
        try:
            note, outcome = func() or "", "PASS"
        except Failed as exc:
            note, outcome = str(exc), "FAIL"
        except Exception as exc:  # e.g. connection lost. The message may hold a URL, so print the type only.
            note, outcome = f"{type(exc).__name__}", "FAIL"
        self.results.append(outcome)
        print(f"{outcome}  {number:>2}. {title} [HTTP {', '.join(self.statuses) or '-'}]" + (f" - {note}" if note else ""),
              flush=True)
        return outcome == "PASS"

    # ── steps ──
    def config(self):
        body = self.expect(self.call("GET", "/hospital/config", auth=False), 200)
        missing = {"name", "primary_color", "languages"} - set(body)
        self.need(not missing, f"missing keys {sorted(missing)}")

    def otp_request(self):
        self.expect(self.call("POST", "/auth/otp/request", auth=False, json={"phone": self.phone}), 202)

    def otp_verify(self):
        body = self.expect(self.call("POST", "/auth/otp/verify", auth=False, json={
            "phone": self.phone, "otp": OTP, "device_id": "smoke-test"}), 200)
        self.need(body.get("access_token") and body.get("refresh_token"), "tokens missing")
        self.access, self.refresh = body["access_token"], body["refresh_token"]
        self.need(isinstance(body.get("patients"), list) and body["patients"], "patients list missing")

    def patients(self):
        body = self.expect(self.call("GET", "/patients"), 200)
        self.need(body["patients"], "no patients")
        self.patient_id = body["patients"][0]["id"]
        return f"{len(body['patients'])} patient(s)"

    def dependent(self):
        response = self.call("POST", "/patients/dependents", json={
            "first_name": "Smoke", "last_name": "Test", "date_of_birth": "2015-01-01", "gender": "Male",
            "relationship": "SON"})
        self.dependent_id = self.expect(response, (200, 201))["id"]
        listed = self.expect(self.call("GET", "/patients"), 200)["patients"]
        self.need(any(p["id"] == self.dependent_id for p in listed), "dependent not in the patient list")
        return f"dependent id {self.dependent_id}"

    def doctors(self):
        departments = self.expect(self.call("GET", "/departments"), 200)
        self.need(departments, "no departments")
        first = True
        for department in departments:
            found = self.call("GET", "/doctors", params={"department_id": department["id"]})
            found = self.expect(found, 200) if first else found.json()
            for doctor in found:
                response = self.call("GET", f"/doctors/{doctor['id']}/available-dates")
                dates = self.expect(response, 200) if first else response.json()
                first = False
                # Not today: its slots can pass while the test runs.
                if len(dates) > 1:
                    self.doctor_id, self.date = doctor["id"], dates[1] if dates[0] == hospital_today() else dates[0]
                    return f"department {department['id']}, doctor {self.doctor_id}"
        raise Failed("no doctor with available dates")

    def doctor_slots(self):
        self.slots = self.expect(self.call("GET", f"/doctors/{self.doctor_id}/slots", params={"date": self.date}), 200)
        self.need(len(self.slots) >= 2, f"{len(self.slots)} slot(s), need 2")
        return f"{len(self.slots)} slots on {self.date}"

    def booking_body(self, key):
        return {"patient_id": self.patient_id, "doctor_id": self.doctor_id, "date": self.date,
                "time": self.slots[0], "reason": "Smoke Test", "idempotency_key": key}

    def book(self):
        body = self.booking_body("smoke-" + uuid.uuid4().hex)
        first = self.expect(self.call("POST", "/appointments", json=body), (200, 201))
        self.bookings.append(first["booking_id"])
        second = self.expect(self.call("POST", "/appointments", json=body), (200, 201))
        if second["booking_id"] != first["booking_id"]:
            self.bookings.append(second["booking_id"])
            raise Failed("the repeated request created a second booking")
        return f"same booking returned twice: {first['booking_id']}"

    def slot_taken(self):
        response = self.call("POST", "/appointments", json=self.booking_body("smoke-" + uuid.uuid4().hex))
        if response.status_code in (200, 201):
            self.bookings.append(response.json()["booking_id"])
        self.expect(response, 409, "SLOT_TAKEN")

    def upcoming(self):
        rows = self.expect(self.call("GET", "/appointments", params={"scope": "upcoming"}), 200)
        self.need(self.bookings[0] in [a["booking_id"] for a in rows], "booking not listed")

    def reschedule(self):
        body = self.expect(self.call("POST", f"/appointments/{self.bookings[0]}/reschedule", json={
            "date": self.date, "time": self.slots[1], "reason": "Smoke Test"}), 200)
        self.need(body["time"] == self.slots[1], "time did not change")

    def cancel(self):
        path = f"/appointments/{self.bookings[0]}/cancel"
        self.expect(self.call("POST", path, json={"reason": "Smoke Test"}), 200)
        self.expect(self.call("POST", path, json={"reason": "Smoke Test"}), 409, "ALREADY_CANCELLED")

    def other_patient(self):
        other = os.environ.get("SMOKE_OTHER_PATIENT_ID") or find_other_patient(self.phone)
        self.need(other, "no patient with another phone found; set SMOKE_OTHER_PATIENT_ID")
        self.expect(self.call("GET", f"/patients/{int(other)}"), 403, "FORBIDDEN_PATIENT")

    def chat(self):
        body = self.expect(self.call("POST", "/chat/messages", json={
            "patient_id": self.patient_id, "text": "I want to book an appointment", "language": "en"}), 200)
        self.need((body["reply"]["text"] or "").strip(), "reply.text is empty")
        rows = self.expect(self.call("GET", "/chat/history", params={"patient_id": self.patient_id}), 200)
        self.need(len(rows) >= 2, f"history has {len(rows)} item(s)")
        return f"history has {len(rows)} items"

    def device(self):
        self.expect(self.call("POST", "/devices", json={
            "token": DEVICE_TOKEN, "platform": "android", "device_id": "smoke-test"}), (200, 201, 204))
        self.expect(self.call("DELETE", f"/devices/{DEVICE_TOKEN}"), (200, 204))

    def rotate(self):
        old = self.refresh
        body = self.expect(self.call("POST", "/auth/refresh", auth=False, json={"refresh_token": old}), 200)
        self.need(body["refresh_token"] != old, "refresh token was not rotated")
        self.access, self.refresh = body["access_token"], body["refresh_token"]
        self.expect(self.call("POST", "/auth/refresh", auth=False, json={"refresh_token": old}), 401)

    def logout(self):
        # Step 16 reused an old token, which ends every session of the phone. Without a new login this
        # step would pass even if logout did nothing.
        for _ in range(8):
            response = self.call("POST", "/auth/otp/request", auth=False, json={"phone": self.phone})
            if response.status_code != 429:
                break
            time.sleep(5)  # a new code may be requested after 30 seconds
        self.expect(response, 202)
        self.otp_verify()
        self.expect(self.call("POST", "/auth/logout", json={"refresh_token": self.refresh}), 204)
        self.expect(self.call("POST", "/auth/refresh", auth=False, json={"refresh_token": self.refresh}), 401)

    def no_token(self):
        paths = requests.get(ROOT + "/openapi.json", timeout=60).json()["paths"]
        routes = [(method, path[len("/api/mobile/v1"):]) for path, item in paths.items()
                  if path.startswith("/api/mobile/v1/") for method in item]
        routes = [r for r in routes if r not in PUBLIC]
        self.need(len(routes) >= 19, f"only {len(routes)} protected routes found")
        bad = []
        for method, path in routes:
            status = self.call(method.upper(), re.sub(r"\{\w+\}", "1", path), auth=False).status_code
            if status != 401:
                bad.append(f"{method.upper()} {path}={status}")
        self.statuses.append("other" if bad else "401")
        self.need(not bad, "not 401: " + ", ".join(bad))
        return f"{len(routes)} protected routes"

    # ── clean-up ──
    def cleanup(self):
        print("\nClean-up")
        for booking_id in self.bookings:
            response = self.call("POST", f"/appointments/{booking_id}/cancel", json={"reason": "Smoke Test clean-up"})
            code = (response.json() or {}).get("error_code") if response.status_code != 200 else None
            done = response.status_code == 200 or code == "ALREADY_CANCELLED"
            print(f"  appointment {booking_id}: " + ("cancelled" if done else f"NOT CANCELLED (HTTP {response.status_code})"))
        if self.dependent_id:
            try:
                done = deactivate_dependent(self.dependent_id)
            except Exception as exc:
                done = False
                print(f"  database error: {type(exc).__name__}")
            print(f"  dependent {self.dependent_id}: " + ("set to INACTIVE" if done else "STILL ACTIVE, please deactivate it"))


def hospital_today():
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()


def database():
    if BACKEND_DIR not in sys.path:
        sys.path.insert(0, BACKEND_DIR)
    import db_config
    return db_config.get_db_connection()


def find_other_patient(phone):
    """An id only. No patient data is read or printed."""
    digits = re.sub(r"\D", "", phone)[-10:]
    conn = database()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT id FROM patients WHERE UPPER(status) = 'ACTIVE' AND guardian_patient_id IS NULL "
            "AND RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10) <> %s "
            "AND COALESCE(whatsapp_number, '') NOT LIKE %s AND COALESCE(guardian_phone, '') NOT LIKE %s "
            "ORDER BY id LIMIT 1", (digits, f"%{digits}", f"%{digits}"))
        row = cur.fetchone()
        return row[0] if row else None
    finally:
        conn.rollback()
        conn.close()


def deactivate_dependent(patient_id):
    """The API cannot deactivate a patient. The name check makes sure only the test record is touched."""
    conn = database()
    try:
        cur = conn.cursor()
        cur.execute("UPDATE patients SET status = 'INACTIVE' WHERE id = %s AND first_name = 'Smoke' "
                    "AND last_name = 'Test' AND is_dependent IS TRUE", (patient_id,))
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()


def main():
    phone = os.environ.get("SMOKE_PHONE", "").strip()
    smoke = Smoke(phone)
    smoke.step(1, "Hospital config", smoke.config)
    if not phone:
        print("STOP   2. SMOKE_PHONE is not set. Set it to a phone number from the patients table and run again.")
        return 2
    if not (smoke.step(2, "Request OTP", smoke.otp_request) and smoke.step(3, "Verify OTP", smoke.otp_verify)):
        print("STOP: the remaining steps need a login.")
        return 1
    try:
        smoke.step(4, "List patients", smoke.patients)
        smoke.step(5, "Add dependent", smoke.dependent)
        smoke.step(6, "Departments, doctors, dates", smoke.doctors)
        smoke.step(7, "Slots", smoke.doctor_slots)
        smoke.step(8, "Book, then repeat the same request", smoke.book)
        smoke.step(9, "Same slot with a different key", smoke.slot_taken)
        smoke.step(10, "Upcoming list has the booking", smoke.upcoming)
        smoke.step(11, "Reschedule", smoke.reschedule)
        smoke.step(12, "Cancel, then cancel again", smoke.cancel)
        smoke.step(13, "Another family's patient", smoke.other_patient)
        smoke.step(14, "Chat and history", smoke.chat)
        smoke.step(15, "Register and delete a device", smoke.device)
    finally:
        smoke.cleanup()  # before the login is revoked in steps 16-17
        print()
    smoke.step(16, "Refresh, old token rejected", smoke.rotate)
    smoke.step(17, "Logout, refresh token rejected", smoke.logout)
    smoke.step(18, "Protected routes without a token", smoke.no_token)
    failed = smoke.results.count("FAIL")
    print(f"\n{smoke.results.count('PASS')} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
