"""In-memory fakes for the mobile API's database layer (mobile_api/services/repo.py).

FakeDB mirrors every repo function with plain Python data, and fake_transaction mimics
mobile_api.services.db.transaction: commit on success or MobileError, roll back otherwise.
"""
import copy
import re
from contextlib import contextmanager
from datetime import date, datetime, time, timezone
from decimal import Decimal

from mobile_api.errors import MobileError


def last10(value):
    return re.sub(r"\D", "", value or "")[-10:]


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 15, 9, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **delta):
        from datetime import timedelta
        self.now = self.now + timedelta(**delta)


class FakeDB:
    def __init__(self):
        self.patients = []
        self.otps = []
        self.refresh_tokens = []
        self.departments = []
        self.doctors = []
        self.shifts = []
        self.appointments = []
        self.reads = 0
        self._ids = {"otp": 0, "refresh": 0}
        self.commits = 0
        self.rollbacks = 0

    # ── helpers for tests ──
    def add_patient(self, pid, phone=None, whatsapp_number=None, first_name="Test", last_name="Patient",
                    is_dependent=False, guardian_patient_id=None, guardian_phone=None,
                    relationship_to_contact=None, status="ACTIVE", created_at=None, **extra):
        row = {
            "id": pid, "patient_code": f"PT{pid:05d}", "first_name": first_name, "last_name": last_name,
            "date_of_birth": None, "gender": "F", "email": None, "phone": phone,
            "whatsapp_number": whatsapp_number if whatsapp_number is not None else phone,
            "is_dependent": is_dependent, "guardian_patient_id": guardian_patient_id,
            "guardian_phone": guardian_phone, "relationship_to_contact": relationship_to_contact,
            "status": status, "created_at": created_at or datetime(2026, 1, 1, tzinfo=timezone.utc),
        }
        row.update(extra)
        self.patients.append(row)
        return row

    def _next(self, kind):
        self._ids[kind] += 1
        return self._ids[kind]

    def snapshot(self):
        return copy.deepcopy((self.patients, self.otps, self.refresh_tokens, self._ids))

    def restore(self, snap):
        self.patients, self.otps, self.refresh_tokens, self._ids = snap

    # ── repo API ──
    def lock_phone(self, cur, phone):
        return None

    def otp_latest(self, cur, phone):
        rows = [r for r in self.otps if r["phone"] == phone]
        return dict(max(rows, key=lambda r: (r["created_at"], r["id"]))) if rows else None

    def otp_count_since(self, cur, phone, since):
        return sum(1 for r in self.otps if r["phone"] == phone and r["created_at"] >= since)

    def otp_invalidate_active(self, cur, phone, now):
        for r in self.otps:
            if r["phone"] == phone and r["consumed_at"] is None:
                r["consumed_at"] = now

    def otp_insert(self, cur, phone, code_hash, expires_at, now):
        oid = self._next("otp")
        self.otps.append({"id": oid, "phone": phone, "code_hash": code_hash, "expires_at": expires_at,
                          "attempts": 0, "consumed_at": None, "created_at": now})
        return oid

    def otp_delete(self, cur, otp_id):
        self.otps = [r for r in self.otps if r["id"] != otp_id]

    def _otp(self, otp_id):
        return next(r for r in self.otps if r["id"] == otp_id)

    def otp_set_attempts(self, cur, otp_id, attempts):
        self._otp(otp_id)["attempts"] = attempts

    def otp_consume(self, cur, otp_id, now):
        self._otp(otp_id)["consumed_at"] = now

    def refresh_insert(self, cur, phone, token_hash, device_id, expires_at, now):
        assert not any(r["token_hash"] == token_hash for r in self.refresh_tokens), "token_hash UNIQUE"
        rid = self._next("refresh")
        self.refresh_tokens.append({"id": rid, "phone": phone, "token_hash": token_hash, "device_id": device_id,
                                    "expires_at": expires_at, "revoked_at": None, "replaced_by": None,
                                    "created_at": now})
        return rid

    def refresh_get_for_update(self, cur, token_hash):
        row = next((r for r in self.refresh_tokens if r["token_hash"] == token_hash), None)
        return dict(row) if row else None

    def _refresh(self, rid):
        return next(r for r in self.refresh_tokens if r["id"] == rid)

    def refresh_rotate(self, cur, old_id, new_id, now):
        row = self._refresh(old_id)
        row["revoked_at"], row["replaced_by"] = now, new_id

    def refresh_revoke(self, cur, token_id, now):
        row = self._refresh(token_id)
        if row["revoked_at"] is None:
            row["revoked_at"] = now

    def refresh_revoke_all(self, cur, phone, now):
        n = 0
        for r in self.refresh_tokens:
            if r["phone"] == phone and r["revoked_at"] is None:
                r["revoked_at"] = now
                n += 1
        return n

    def patients_for_phone(self, cur, phone):
        key = last10(phone)
        active = [p for p in self.patients if p["status"] == "ACTIVE"]
        direct = {p["id"] for p in active if key and key in (last10(p["phone"]), last10(p["whatsapp_number"]))}
        ids = direct | {p["id"] for p in active if key and last10(p["guardian_phone"]) == key}
        frontier = set(ids)
        for _ in range(3):
            frontier = {p["id"] for p in active if p["guardian_patient_id"] in frontier} - ids
            ids |= frontier
        rows = []
        for p in sorted(active, key=lambda p: p["id"]):
            if p["id"] in ids:
                row = {k: p[k] for k in ("id", "patient_code", "first_name", "last_name", "date_of_birth",
                                         "gender", "email", "is_dependent", "guardian_patient_id",
                                         "relationship_to_contact", "created_at")}
                row["direct_match"] = p["id"] in direct
                rows.append(row)
        return rows

    def patient_update(self, cur, patient_id, changes):
        next(p for p in self.patients if p["id"] == patient_id).update(changes)

    def patient_find_identical(self, cur, first_name, last_name, date_of_birth, phone):
        for p in self.patients:
            if (p["status"] == "ACTIVE" and last10(p["phone"]) == last10(phone)
                    and p["first_name"].lower() == first_name.lower()
                    and p["last_name"].lower() == last_name.lower()
                    and p["date_of_birth"] == date_of_birth):
                return p["id"]
        return None

    def dependent_insert(self, cur, *, first_name, last_name, date_of_birth, gender, phone,
                         guardian_patient_id, relationship):
        pid = max((p["id"] for p in self.patients), default=0) + 1
        self.add_patient(pid, phone, first_name=first_name, last_name=last_name, is_dependent=True,
                         guardian_patient_id=guardian_patient_id, guardian_phone=phone,
                         relationship_to_contact=relationship, date_of_birth=date_of_birth, gender=gender)
        return pid

    # ── doctors ──
    def add_department(self, did, name, status="ACTIVE"):
        self.departments.append({"id": did, "name": name, "status": status})

    def add_doctor(self, did, name, department_id, status="ACTIVE", specialization="Physician"):
        self.doctors.append({"id": did, "name": name, "department_id": department_id, "status": status,
                             "specialization": specialization, "qualification": "MBBS",
                             "experience_years": 10, "consultation_fee": Decimal("500.00")})

    def add_shift(self, doctor_id, day, start, end, minutes=30, status="ACTIVE",
                  effective_from=date(2026, 1, 1), effective_to=None):
        self.shifts.append({"doctor_id": doctor_id, "day_of_week": day, "start_time": time.fromisoformat(start),
                            "end_time": time.fromisoformat(end), "slot_duration_minutes": minutes,
                            "status": status, "effective_from": effective_from, "effective_to": effective_to})

    def book(self, doctor_id, day, at, status="CONFIRMED"):
        self.appointments.append({"doctor_id": doctor_id, "date": day, "time": time.fromisoformat(at),
                                  "status": status})

    def _doctor_rows(self):
        depts = {d["id"]: d for d in self.departments}
        for d in self.doctors:
            dept = depts[d["department_id"]]
            yield {**d, "department": dept["name"], "department_status": dept["status"]}

    def departments_active(self, cur):
        return [{"id": d["id"], "name": d["name"]} for d in self.departments if d["status"] == "ACTIVE"]

    def doctors_active(self, cur, department_id, q):
        return [d for d in self._doctor_rows()
                if d["status"] == d["department_status"] == "ACTIVE"
                and department_id in (None, d["department_id"])
                and (not q or q.lower() in d["name"].lower() or q.lower() in d["specialization"].lower())]

    def doctor_get(self, cur, doctor_id):
        return next((d for d in self._doctor_rows() if d["id"] == doctor_id), None)

    def doctor_shifts(self, cur, doctor_id, first, last):
        self.reads += 1
        return [s for s in self.shifts if s["doctor_id"] == doctor_id and s["status"] == "ACTIVE"
                and s["effective_from"] <= last and (s["effective_to"] is None or s["effective_to"] >= first)]

    def doctor_booked(self, cur, doctor_id, first, last):
        booked = {}
        for a in self.appointments:
            if (a["doctor_id"] == doctor_id and first <= a["date"] <= last
                    and a["status"] not in ("CANCELLED", "RESCHEDULED")):
                booked.setdefault(a["date"], set()).add(a["time"].strftime("%H:%M"))
        return booked


class SlotConnection:
    """Answers the three queries of the REAL appointment_service.get_available_slots from a FakeDB,
    so tests run its weekday, shift and booking logic."""

    def __init__(self, fake_db):
        self.db, self.rows = fake_db, []

    def cursor(self):
        return self

    def close(self):
        pass

    def execute(self, sql, params):
        if "FROM doctors" in sql:
            d = self.db.doctor_get(None, params[0])
            self.rows = [("F", "L", d["name"], d["department_id"], d["status"], None, None)] if d else []
        elif "FROM doctor_schedules" in sql:
            doctor_id, weekday, day, _ = params
            self.rows = [(s["start_time"], s["end_time"], s["slot_duration_minutes"])
                         for s in self.db.doctor_shifts(None, doctor_id, day, day)
                         if s["day_of_week"] == weekday]
        elif "FROM appointments" in sql:
            self.rows = [(time.fromisoformat(t),)
                         for t in self.db.doctor_booked(None, params[0], params[1], params[1]).get(params[1], ())]
        else:
            raise AssertionError(f"unexpected SQL: {sql}")

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


REPO_FUNCTIONS = [
    "lock_phone", "otp_latest", "otp_count_since", "otp_invalidate_active", "otp_insert", "otp_delete",
    "otp_set_attempts", "otp_consume", "refresh_insert", "refresh_get_for_update", "refresh_rotate",
    "refresh_revoke", "refresh_revoke_all", "patients_for_phone",
    "patient_update", "patient_find_identical", "dependent_insert",
    "departments_active", "doctors_active", "doctor_get", "doctor_shifts", "doctor_booked",
]


def install(monkeypatch, fake_db):
    """Point mobile_api's repo + transaction at the fake."""
    from mobile_api.services import db, repo

    for name in REPO_FUNCTIONS:
        monkeypatch.setattr(repo, name, getattr(fake_db, name))

    @contextmanager
    def fake_transaction():
        snap = fake_db.snapshot()
        try:
            yield object()
        except MobileError:
            fake_db.commits += 1
            raise
        except BaseException:
            fake_db.restore(snap)
            fake_db.rollbacks += 1
            raise
        else:
            fake_db.commits += 1

    monkeypatch.setattr(db, "transaction", fake_transaction)
