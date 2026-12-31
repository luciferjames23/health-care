"""In-memory fakes for the mobile API's database layer (mobile_api/services/repo.py).

FakeDB mirrors every repo function with plain Python data, and fake_transaction mimics
mobile_api.services.db.transaction: commit on success or MobileError, roll back otherwise.
"""
import copy
import json
import re
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import psycopg2.errors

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
    _TABLES = ("patients", "patient_changes", "callbacks", "escalations", "otps", "refresh_tokens", "appointments", "notifications", "audit", "_ids",
               "devices", "account_settings", "notification_log", "push_tickets", "registrations",
               "registration_audit")

    def __init__(self):
        self.patients = []
        self.patient_changes = []
        self.callbacks = []
        self.escalations = []
        self.otps = []
        self.refresh_tokens = []
        self.registrations = []
        self.registration_audit = []
        self.departments = []
        self.doctors = []
        self.shifts = []
        self.appointments = []
        self.idempotency = {}
        self.devices = {}
        self.account_settings = {}  # phone -> {"notifications_enabled": bool}
        self.notification_log = {}  # (booking id, kind) -> sent at
        self.push_tickets = {}  # ticket id -> {"token", "created_at"}
        self.conversations = []
        self.messages = []
        self.cards = {}
        self.flows = {}
        self.terms = []
        self.records = {}  # (name of the repo function without "records_", patient id) -> rows
        self.policies = []  # (patient id, insurer, valid until)
        self.notifications = []
        self.audit = []
        self.billing = []
        self.slot_race = False  # True: the "slot taken?" check sees nothing, only the unique index does
        self.reads = 0
        self._ids = {"otp": 0, "refresh": 0, "appointment": 0}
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
        return copy.deepcopy({name: getattr(self, name) for name in self._TABLES})

    def restore(self, snap):
        for name, rows in copy.deepcopy(snap).items():
            setattr(self, name, rows)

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

    def patient_changes_add(self, cur, patient_id, account, changes):
        self.patient_changes += [(patient_id, account, *change) for change in changes]

    def callback_count_since(self, cur, phone, since):
        return sum(c["phone"] == phone and c["created_at"] > since for c in self.callbacks)

    def callback_insert(self, cur, patient_id, phone, preferred_time, note, now):
        self.callbacks.append({"id": len(self.callbacks) + 1, "patient_id": patient_id, "phone": phone,
                               "preferred_time": preferred_time, "note": note, "status": "NEW", "created_at": now})
        return len(self.callbacks)

    def callback_notify(self, cur, request_id, conversation_id, patient_id, reason, details):
        self.escalations.append({"request_id": request_id, "conversation_id": conversation_id,
                                 "patient_id": patient_id, "reason": reason, "details": details})

    def patient_has_coming_appointment(self, cur, patient_id, today):
        return any(a["patient_id"] == patient_id and a["date"] >= today
                   and a["status"] not in ("CANCELLED", "RESCHEDULED", "COMPLETED", "NO_SHOW")
                   for a in self.appointments)

    def patient_language(self, cur, patient_id):
        return next(p for p in self.patients if p["id"] == patient_id).get("preferred_language")

    def patient_set_language(self, cur, patient_id, language):
        next(p for p in self.patients if p["id"] == patient_id)["preferred_language"] = language

    # ── self-registration ──
    def registration_insert(self, cur, phone, token_hash, scope, device_id, expires_at, now):
        self.registrations.append({"id": len(self.registrations) + 1, "phone": phone, "token_hash": token_hash,
                                   "scope": scope, "device_id": device_id, "expires_at": expires_at, "used_at": None,
                                   "patient_id": None, "created_patient": False, "created_at": now})

    def registration_get_for_update(self, cur, token_hash):
        return next((dict(r) for r in self.registrations if r["token_hash"] == token_hash), None)

    def registration_use(self, cur, token_id, patient_id, created, now):
        next(r for r in self.registrations if r["id"] == token_id).update(
            used_at=now, patient_id=patient_id, created_patient=created)

    def registration_count_since(self, cur, phone, since):
        return sum(r["phone"] == phone and r["created_patient"] and r["used_at"] > since for r in self.registrations)

    def phone_has_any_patient(self, cur, phone):
        return any(last10(phone) in (last10(p["phone"]), last10(p["whatsapp_number"]), last10(p["guardian_phone"]))
                   for p in self.patients)

    def patient_find_identical(self, cur, first_name, last_name, date_of_birth, phone):
        def key(*names):
            return [n.strip().lower() for n in names]
        return next((p["id"] for p in self.patients if p["status"] == "ACTIVE" and last10(p["phone"]) == last10(phone)
                     and key(p["first_name"], p["last_name"]) == key(first_name, last_name)
                     and p["date_of_birth"] == date_of_birth), None)

    def patient_register(self, cur, *, first_name, last_name, date_of_birth, gender, phone):
        pid = max((p["id"] for p in self.patients), default=0) + 1
        self.add_patient(pid, phone, first_name=first_name, last_name=last_name, date_of_birth=date_of_birth,
                         gender=gender, patient_code=f"MER-PAT-{pid:07d}")
        return pid

    def patient_registration_audit(self, cur, patient_id, now):
        self.registration_audit.append({"patient_id": patient_id, "channel": "MOBILE_APP", "created_at": now})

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

    def book(self, doctor_id, day, at, status="CONFIRMED", patient_id=None, booking_id=None,
             department_id=None, booking_source="ADMIN", reason=None):
        aid = self._next("appointment")
        row = {"id": aid, "booking_id": booking_id or f"APT{90000 + aid}", "patient_id": patient_id,
               "doctor_id": doctor_id, "department_id": department_id, "date": day,
               "time": time.fromisoformat(at), "status": status, "booking_source": booking_source,
               "reason": reason}
        self.appointments.append(row)
        return row

    def appointment(self, key):
        return next(a for a in self.appointments if key in (a["id"], a["booking_id"]))

    def _appointment_row(self, a):
        patient = next(p for p in self.patients if p["id"] == a["patient_id"])
        doctor = next(d for d in self._doctor_rows() if d["id"] == a["doctor_id"])
        return {**{k: a[k] for k in ("booking_id", "patient_id", "doctor_id", "date", "time", "status", "reason")},
                "first_name": patient["first_name"], "last_name": patient["last_name"],
                "doctor_name": doctor["name"], "department": doctor["department"]}

    def appointments_list(self, cur, patient_ids, scope, now, limit):
        def upcoming(a):
            return (datetime.combine(a["date"], a["time"]) > now
                    and a["status"] not in ("CANCELLED", "RESCHEDULED", "COMPLETED", "NO_SHOW"))
        rows = [a for a in self.appointments
                if a["patient_id"] in patient_ids and upcoming(a) == (scope == "upcoming")]
        rows.sort(key=lambda a: (a["date"], a["time"]), reverse=scope == "past")
        return [self._appointment_row(a) for a in rows[:limit]]

    def appointment_get(self, cur, booking_id):
        return next((self._appointment_row(a) for a in self.appointments if a["booking_id"] == booking_id), None)

    def appointment_set_insurance(self, cur, booking_id, status):
        self.appointment(booking_id)["insurance_status"] = status

    def insurance_at_booking(self, cur, patient_id, limit):
        rows = [a for a in self.appointments if a["patient_id"] == patient_id and a.get("insurance_status")
                and a["status"] not in ("CANCELLED", "RESCHEDULED")]
        rows.sort(key=lambda a: (a["date"], a["time"], a["id"]), reverse=True)
        return [{"date": a["date"], "insurance_status": a["insurance_status"]} for a in rows[:limit]]

    def _records(self, kind, patient_id, limit):
        return [dict(r) for r in self.records.get((kind, patient_id), [])][:limit]

    def records_lab(self, cur, patient_id, limit):
        return self._records("lab", patient_id, limit)

    def records_prescriptions(self, cur, patient_id, limit):
        return self._records("prescriptions", patient_id, limit)

    def records_diagnoses(self, cur, patient_id, limit):
        return self._records("diagnoses", patient_id, limit)

    def records_admissions(self, cur, patient_id, limit):
        return self._records("admissions", patient_id, limit)

    def records_discharge_summaries(self, cur, patient_id, limit):
        return self._records("discharge_summaries", patient_id, limit)

    def records_discharge_waiting(self, cur, patient_id):
        return bool(self.records.get(("discharge_waiting", patient_id)))

    def records_xrays(self, cur, patient_id, limit):
        return self._records("xrays", patient_id, limit)

    def insurance_valid(self, cur, patient_id, today):
        return next((insurer for pid, insurer, until in self.policies if pid == patient_id and until >= today), None)

    def idempotency_get(self, cur, phone, key, since):
        row = self.idempotency.get((phone, key))
        return row if row and row["created_at"] >= since else None

    def idempotency_put(self, cur, phone, key, request_hash, booking_id, now, expired_before):
        self.idempotency[(phone, key)] = {"request_hash": request_hash, "booking_id": booking_id,
                                          "created_at": now}

    # ── devices ──
    def device_upsert(self, cur, phone, token, platform, device_id, now):
        row = self.devices.setdefault(token, {"created_at": now})
        row.update(phone=phone, platform=platform, device_id=device_id, last_seen_at=now, revoked_at=None)

    def device_revoke(self, cur, phone, token, now):
        row = self.devices.get(token)
        if row is None or row["phone"] != phone:
            return False
        row["revoked_at"] = row["revoked_at"] or now
        return True

    def device_delete(self, cur, token):
        self.devices.pop(token, None)

    # ── account settings ──
    def account_settings_get(self, cur, phone):
        row = self.account_settings.get(phone)
        return dict(row) if row else None

    def account_settings_set_notifications(self, cur, phone, enabled, now):
        self.account_settings[phone] = {"notifications_enabled": enabled, "updated_at": now}

    # ── push notifications ──
    def _push_row(self, a):
        doctor = next((d for d in self.doctors if d["id"] == a["doctor_id"]), {})
        return {"booking_id": a["booking_id"], "patient_id": a["patient_id"], "date": a["date"], "time": a["time"],
                "status": a["status"], "created_at": a.get("created_at"),
                "doctor_last_name": doctor.get("last_name"), "doctor_display_name": doctor.get("name")}

    def push_appointment(self, cur, appointment_id):
        return next((self._push_row(a) for a in self.appointments if a["id"] == appointment_id), None)

    def push_reminder_candidates(self, cur, after, until):
        rows = [a for a in self.appointments
                if (a["status"] or "").upper() == "CONFIRMED" and a["time"] is not None
                and after < datetime.combine(a["date"], a["time"]) <= until]
        rows.sort(key=lambda a: (a["date"], a["time"], a["id"]))
        return [self._push_row(a) for a in rows]

    def push_targets(self, cur, patient_id):
        by_id = {p["id"]: p for p in self.patients}
        numbers, current, depth = set(), by_id.get(patient_id), 0
        while current is not None and depth <= 3:
            for key in ("phone", "whatsapp_number", "guardian_phone"):
                digits = re.sub(r"\D", "", current.get(key) or "")
                if len(digits) >= 10:
                    numbers.add(digits[-10:])
            current, depth = by_id.get(current.get("guardian_patient_id")), depth + 1
        return [{"phone": row["phone"], "token": token} for token, row in self.devices.items()
                if row["revoked_at"] is None and last10(row["phone"]) in numbers
                and self.account_settings.get(row["phone"], {}).get("notifications_enabled", True)]

    def notification_claim(self, cur, booking_id, kind, now):
        if (booking_id, kind) in self.notification_log:
            return False
        self.notification_log[(booking_id, kind)] = now
        return True

    def notification_forget(self, cur, booking_id, kinds):
        for kind in kinds:
            self.notification_log.pop((booking_id, kind), None)

    def push_tickets_add(self, cur, tickets, now):
        for ticket_id, token in tickets:
            self.push_tickets.setdefault(ticket_id, {"token": token, "created_at": now})

    def push_tickets_due(self, cur, sent_before, limit):
        rows = sorted(self.push_tickets.items(), key=lambda item: item[1]["created_at"])
        return [{"ticket_id": k, "token": v["token"]} for k, v in rows if v["created_at"] <= sent_before][:limit]

    def push_tickets_delete(self, cur, ticket_ids):
        for ticket_id in ticket_ids:
            self.push_tickets.pop(ticket_id, None)

    def push_tickets_expire(self, cur, sent_before):
        self.push_tickets = {k: v for k, v in self.push_tickets.items() if v["created_at"] >= sent_before}

    # ── chat ──
    def chat_active(self, cur, code_prefix):
        rows = [c for c in self.conversations
                if c["conversation_code"].startswith(code_prefix) and c["status"] in ("ACTIVE", "ESCALATED")]
        return dict(rows[-1]) if rows else None

    def chat_close(self, cur, conversation_id):
        if self._conversation(conversation_id)["status"] == "ACTIVE":
            self._conversation(conversation_id)["status"] = "COMPLETED"

    def chat_create(self, cur, code, patient_id, phone, language):
        cid = len(self.conversations) + 1
        self.conversations.append({"id": cid, "conversation_code": code, "patient_id": patient_id,
                                   "whatsapp_number": phone, "language": language, "status": "ACTIVE",
                                   "idle": False})
        return cid

    def _conversation(self, key):
        return next(c for c in self.conversations if key in (c["id"], c["conversation_code"]))

    def log_message(self, code, sender, text):
        """What agent_service.log_message_to_db does."""
        self.messages.append({"id": len(self.messages) + 1, "conversation_id": self._conversation(code)["id"],
                              "sender_type": sender, "message_text": text,
                              "created_at": datetime(2026, 12, 15, tzinfo=timezone.utc)
                              + timedelta(seconds=len(self.messages))})

    def chat_last_message_id(self, cur, conversation_id):
        return max((m["id"] for m in self.messages if m["conversation_id"] == conversation_id), default=0)

    def chat_messages_after(self, cur, conversation_id, after_id):
        return [dict(m) for m in self.messages if m["conversation_id"] == conversation_id and m["id"] > after_id]

    def chat_hide(self, cur, message_ids, instead=None):
        for m in self.messages:
            if m["id"] in message_ids:
                m["sender_type"] = "SYSTEM"
                m["message_text"] = instead or m["message_text"]

    def chat_add(self, cur, conversation_id, sender, text, language, intent, before=()):
        self.log_message(conversation_id, sender, text)
        if before:
            self.messages[-1]["created_at"] = min(r["created_at"] for r in before) - timedelta(milliseconds=1)

    def chat_history(self, cur, code_prefix, limit):
        ids = {c["id"] for c in self.conversations if c["conversation_code"].startswith(code_prefix)}
        rows = [m for m in self.messages if m["conversation_id"] in ids and m["sender_type"] != "SYSTEM"]
        return sorted(rows, key=lambda m: (m["created_at"], m["id"]))[-limit:]

    def chat_save_cards(self, cur, conversation_id, after_id, cards):
        answer = max(m["id"] for m in self.messages if m["conversation_id"] == conversation_id
                     and m["id"] > after_id and m["sender_type"] == "AI_AGENT")
        self.cards[answer] = json.loads(json.dumps(cards))

    def chat_cards(self, cur, message_ids):
        return {i: copy.deepcopy(self.cards[i]) for i in message_ids if i in self.cards}

    def appointment_owners(self, cur, references):
        return {a["patient_id"] for a in self.appointments
                if a["booking_id"].replace("-", "").upper() in references or str(a["id"]) in references}

    def appointment_booking_ids(self, cur, references):
        return [a["booking_id"] for a in self.appointments
                if a["booking_id"].replace("-", "").upper() in references or str(a["id"]) in references]

    def _doctor_rows(self):
        depts = {d["id"]: d for d in self.departments}
        for d in self.doctors:
            dept = depts[d["department_id"]]
            yield {**d, "department": dept["name"], "department_status": dept["status"]}

    def departments_active(self, cur):
        return [{"id": d["id"], "name": d["name"]} for d in self.departments if d["status"] == "ACTIVE"]

    def departments_bookable(self, cur):
        working = {s["doctor_id"] for s in self.shifts if s["status"] == "ACTIVE"}
        ids = {d["department_id"] for d in self.doctors if d["status"] == "ACTIVE" and d["id"] in working}
        return sorted((d for d in self.departments_active(cur) if d["id"] in ids), key=lambda d: d["name"])

    def symptom_terms(self, cur):
        return [dict(t) for t in self.terms]

    def flow_get(self, cur, conversation_id, now):
        row = self.flows.get(conversation_id)
        return self._flow(row) if row and row["expires_at"] > now else None

    @staticmethod
    def _flow(row):
        return {k: copy.deepcopy(row[k]) for k in ("id", "flow", "step", "data", "version")}

    def flow_save(self, cur, conversation_id, flow, step, data, now, expires_at):
        version = self.flows[conversation_id]["version"] + 1 if conversation_id in self.flows else 1
        self.flows[conversation_id] = {"id": 100 + conversation_id, "flow": flow, "step": step, "version": version,
                                       "data": json.loads(json.dumps(data)), "expires_at": expires_at}
        return self._flow(self.flows[conversation_id])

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


class ServiceConnection:
    """Runs the REAL appointment_service against a FakeDB by answering its SQL statements.
    One instance = one connection: rollback() undoes everything since the last commit."""

    def __init__(self, fake_db):
        self.db, self.rows, self.autocommit = fake_db, [], False
        self._undo = fake_db.snapshot()

    def cursor(self):
        return self

    def close(self):
        pass

    def commit(self):
        self._undo = self.db.snapshot()

    def rollback(self):
        self.db.restore(self._undo)
        self._undo = self.db.snapshot()

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def _taken(self, doctor_id, day, at, ignore_id=None):
        return [a for a in self.db.appointments
                if (a["doctor_id"], a["date"], a["time"]) == (doctor_id, day, at)
                and a["status"] not in ("CANCELLED", "RESCHEDULED") and a["id"] != ignore_id]

    def _check_unique_slot(self, *slot):
        if self._taken(*slot):
            raise psycopg2.errors.UniqueViolation("idx_appointments_double_booking")

    def execute(self, sql, params=()):
        sql, db = " ".join(sql.split()), self.db
        self.rows = []
        doctors = {d["id"]: d for d in db.doctors}
        patients = {p["id"]: p for p in db.patients}

        if sql.startswith("SELECT first_name, last_name, phone"):
            p = patients.get(params[0])
            self.rows = [tuple(p[k] for k in ("first_name", "last_name", "phone", "whatsapp_number", "email",
                                              "relationship_to_contact", "status"))] if p else []
        elif sql.startswith("SELECT first_name, last_name FROM patients"):
            p = patients.get(params[0])
            self.rows = [(p["first_name"], p["last_name"])] if p else []
        elif sql.startswith("INSERT INTO patients"):
            db.add_patient(params[0], params[4], first_name=params[2], last_name=params[3])
        elif sql.startswith("SELECT first_name, last_name, display_name"):
            d = doctors.get(params[0])
            self.rows = [("F", "L", d["name"], d["department_id"], d["status"], None, None)] if d else []
        elif sql.startswith("SELECT display_name FROM doctors"):
            self.rows = [(doctors[params[0]]["name"],)]
        elif sql.startswith("SELECT department_id FROM doctors"):
            d = doctors.get(params[0])
            self.rows = [(d["department_id"],)] if d and d["status"] == "ACTIVE" else []
        elif sql.startswith("SELECT department_name, status"):
            self.rows = [(d["name"], d["status"]) for d in db.departments if d["id"] == params[0]]
        elif "FROM doctor_schedules" in sql:
            doctor_id, weekday, day, _ = params
            self.rows = sorted((s["start_time"], s["end_time"], s["slot_duration_minutes"])
                               for s in db.doctor_shifts(None, doctor_id, day, day) if s["day_of_week"] == weekday)
        elif sql.startswith("SELECT 1 FROM appointments WHERE booking_id"):
            self.rows = [(1,) for a in db.appointments if a["booking_id"] == params[0]]
        elif sql.startswith("SELECT appointment_time FROM appointments"):
            self.rows = [(time.fromisoformat(t),)
                         for t in db.doctor_booked(None, params[0], params[1], params[1]).get(params[1], ())]
        elif sql.startswith("SELECT id FROM appointments WHERE doctor_id"):
            self.rows = [] if db.slot_race else [(a["id"],) for a in self._taken(*params)]
        elif sql.startswith("SELECT id, patient_id, doctor_id"):
            self.rows = [tuple(a[k] for k in ("id", "patient_id", "doctor_id", "department_id", "date", "time",
                                              "status"))
                         for a in db.appointments if a["booking_id"] == params[0] or str(a["id"]) == params[1]]
        elif sql.startswith("INSERT INTO appointments"):
            booking_id, patient_id, doctor_id, department_id, day, at, status, source, reason, _user = params
            self._check_unique_slot(doctor_id, day, at)
            row = db.book(doctor_id, day, at.strftime("%H:%M"), status=status, booking_id=booking_id,
                          patient_id=patient_id, department_id=department_id, booking_source=source, reason=reason)
            self.rows = [(row["id"],)]
        elif sql.startswith("UPDATE appointments SET status = 'CANCELLED'"):
            db.appointment(params[2]).update(status="CANCELLED", cancellation_reason=params[0])
        elif sql.startswith("UPDATE appointments SET insurance_status = (SELECT"):
            db.appointment(params[1])["insurance_status"] = db.appointment(params[0]).get("insurance_status")
        elif sql.startswith("UPDATE appointments SET appointment_date"):
            day, at, doctor_id, department_id, reason, _user, appt_id = params
            self._check_unique_slot(doctor_id, day, at, appt_id)
            db.appointment(appt_id).update(date=day, time=at, doctor_id=doctor_id, department_id=department_id,
                                           reschedule_reason=reason)
        elif sql.startswith("INSERT INTO audit_logs"):
            db.audit.append(re.search(r"'([A-Z_]+_APPOINTMENT)'", sql).group(1))
        elif sql.startswith("INSERT INTO notifications"):
            db.notifications.append((params[0], re.search(r"'(APPOINTMENT_[A-Z]+)', '([A-Z]+)'", sql).groups()))
        else:
            raise AssertionError(f"unexpected SQL: {sql}")


def freeze_appointment_service(monkeypatch, moment):
    """Make appointment_service see `moment` as the current server time."""
    import datetime as real
    import types

    import appointment_service

    class Frozen(real.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(moment.year, moment.month, moment.day, moment.hour, moment.minute, moment.second)

    monkeypatch.setattr(appointment_service, "datetime", types.SimpleNamespace(
        datetime=Frozen, date=real.date, time=real.time, timedelta=real.timedelta))


def connect_appointment_service(monkeypatch, fake_db):
    """Fake database for appointment_service; records billing calls and never sends email."""
    import types

    import appointment_service
    import services.patient_360_service as p360
    import utils.email_service as email

    monkeypatch.setattr(appointment_service, "db_config", types.SimpleNamespace(
        get_db_connection=lambda: ServiceConnection(fake_db)))
    monkeypatch.setattr(p360, "ensure_appointment_bill_and_payment",
                        lambda **kwargs: fake_db.billing.append(kwargs))
    for name in ("send_appointment_notification_email", "send_patient_appointment_confirmation_email"):
        monkeypatch.setattr(email, name, lambda *a, **k: None)


REPO_FUNCTIONS = [
    "registration_insert", "registration_get_for_update", "registration_use", "registration_count_since",
    "phone_has_any_patient", "patient_find_identical", "patient_register", "patient_registration_audit",
    "lock_phone", "otp_latest", "otp_count_since", "otp_invalidate_active", "otp_insert", "otp_delete",
    "otp_set_attempts", "otp_consume", "refresh_insert", "refresh_get_for_update", "refresh_rotate",
    "refresh_revoke", "refresh_revoke_all", "patients_for_phone",
    "patient_update", "patient_changes_add", "patient_has_coming_appointment", "patient_language", "patient_set_language", "dependent_insert",
    "callback_count_since", "callback_insert", "callback_notify",
    "departments_active", "doctors_active", "doctor_get", "doctor_shifts", "doctor_booked",
    "records_lab", "records_prescriptions", "records_diagnoses", "records_admissions", "records_discharge_summaries",
    "records_discharge_waiting", "records_xrays", "appointment_set_insurance", "insurance_valid", "insurance_at_booking", "appointments_list", "appointment_get", "idempotency_get", "idempotency_put",
    "chat_active", "chat_close", "chat_create", "chat_last_message_id", "chat_messages_after", "chat_hide",
    "departments_bookable", "symptom_terms", "flow_get", "flow_save",
    "chat_add", "chat_history", "chat_save_cards", "chat_cards", "appointment_owners", "appointment_booking_ids", "device_upsert", "device_revoke",
    "device_delete", "account_settings_get", "account_settings_set_notifications", "push_appointment",
    "push_reminder_candidates", "push_targets", "notification_claim", "notification_forget", "push_tickets_add",
    "push_tickets_due", "push_tickets_delete", "push_tickets_expire",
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
