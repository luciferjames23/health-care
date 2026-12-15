"""In-memory fakes for the mobile API's database layer (mobile_api/services/repo.py).

FakeDB mirrors every repo function with plain Python data, and fake_transaction mimics
mobile_api.services.db.transaction: commit on success or MobileError, roll back otherwise.
"""
import copy
import re
from contextlib import contextmanager
from datetime import datetime, timezone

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


REPO_FUNCTIONS = [
    "lock_phone", "otp_latest", "otp_count_since", "otp_invalidate_active", "otp_insert", "otp_delete",
    "otp_set_attempts", "otp_consume", "refresh_insert", "refresh_get_for_update", "refresh_rotate",
    "refresh_revoke", "refresh_revoke_all", "patients_for_phone",
    "patient_update", "patient_find_identical", "dependent_insert",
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
