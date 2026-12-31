"""All SQL used by the mobile API. Every function takes an open cursor.

Kept in one module so tests can replace it with an in-memory fake (tests/mobile/fakes.py).
Times are passed in from Python (timezone-aware UTC) so checks never mix DB and app clocks.
"""
import json
from datetime import timedelta
from typing import Any, Dict, List, Optional

from utils.phone_utils import get_phone_query_condition, get_phone_query_params, normalize_phone

_OTP_COLS = "id, phone, code_hash, expires_at, attempts, consumed_at, created_at"
_REFRESH_COLS = "id, phone, token_hash, device_id, expires_at, revoked_at, replaced_by, created_at"


def _row(cur, row) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    return {d[0]: v for d, v in zip(cur.description, row)}


# ─── Locking ─────────────────────────────────────────────────────────────────

def lock_phone(cur, phone: str) -> None:
    """Serialize OTP/token work for one phone until the transaction ends."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("mobile_auth:" + phone,))


# ─── mobile_otp_codes ────────────────────────────────────────────────────────

def otp_latest(cur, phone: str) -> Optional[Dict[str, Any]]:
    cur.execute(
        f"SELECT {_OTP_COLS} FROM mobile_otp_codes WHERE phone = %s "
        "ORDER BY created_at DESC, id DESC LIMIT 1 FOR UPDATE",
        (phone,),
    )
    return _row(cur, cur.fetchone())


def otp_count_since(cur, phone: str, since) -> int:
    cur.execute(
        "SELECT COUNT(*) FROM mobile_otp_codes WHERE phone = %s AND created_at >= %s",
        (phone, since),
    )
    return int(cur.fetchone()[0])


def otp_invalidate_active(cur, phone: str, now) -> None:
    cur.execute(
        "UPDATE mobile_otp_codes SET consumed_at = %s WHERE phone = %s AND consumed_at IS NULL",
        (now, phone),
    )


def otp_insert(cur, phone: str, code_hash: str, expires_at, now) -> int:
    cur.execute(
        "INSERT INTO mobile_otp_codes (phone, code_hash, expires_at, attempts, created_at) "
        "VALUES (%s, %s, %s, 0, %s) RETURNING id",
        (phone, code_hash, expires_at, now),
    )
    return int(cur.fetchone()[0])


def otp_delete(cur, otp_id: int) -> None:
    cur.execute("DELETE FROM mobile_otp_codes WHERE id = %s", (otp_id,))


def otp_set_attempts(cur, otp_id: int, attempts: int) -> None:
    cur.execute("UPDATE mobile_otp_codes SET attempts = %s WHERE id = %s", (attempts, otp_id))


def otp_consume(cur, otp_id: int, now) -> None:
    cur.execute("UPDATE mobile_otp_codes SET consumed_at = %s WHERE id = %s", (now, otp_id))


# ─── mobile_refresh_tokens ───────────────────────────────────────────────────

def refresh_insert(cur, phone: str, token_hash: str, device_id: Optional[str], expires_at, now) -> int:
    cur.execute(
        "INSERT INTO mobile_refresh_tokens (phone, token_hash, device_id, expires_at, created_at) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (phone, token_hash, device_id, expires_at, now),
    )
    return int(cur.fetchone()[0])


def refresh_get_for_update(cur, token_hash: str) -> Optional[Dict[str, Any]]:
    cur.execute(
        f"SELECT {_REFRESH_COLS} FROM mobile_refresh_tokens WHERE token_hash = %s FOR UPDATE",
        (token_hash,),
    )
    return _row(cur, cur.fetchone())


def refresh_rotate(cur, old_id: int, new_id: int, now) -> None:
    cur.execute(
        "UPDATE mobile_refresh_tokens SET revoked_at = %s, replaced_by = %s WHERE id = %s",
        (now, new_id, old_id),
    )


def refresh_revoke(cur, token_id: int, now) -> None:
    cur.execute(
        "UPDATE mobile_refresh_tokens SET revoked_at = %s WHERE id = %s AND revoked_at IS NULL",
        (now, token_id),
    )


def refresh_revoke_all(cur, phone: str, now) -> int:
    cur.execute(
        "UPDATE mobile_refresh_tokens SET revoked_at = %s WHERE phone = %s AND revoked_at IS NULL",
        (now, phone),
    )
    return cur.rowcount or 0


# ─── patients reachable from a phone ─────────────────────────────────────────

def patients_for_phone(cur, phone: str) -> List[Dict[str, Any]]:
    """ACTIVE patients whose phone/whatsapp_number matches (same variants the WhatsApp flow
    uses, incl. last-10-digit match), plus dependents linked by guardian_phone or by the
    guardian_patient_id chain (max 3 levels). `direct_match` tells which rows matched the
    phone itself. Read fresh every time (no cache): used for access checks."""
    norm_10 = normalize_phone(phone) or phone
    cur.execute(
        f"""
        WITH RECURSIVE base AS (
            SELECT id, {get_phone_query_condition()} AS direct_match
            FROM patients
            WHERE status = 'ACTIVE' AND (
                {get_phone_query_condition()}
                OR RIGHT(REGEXP_REPLACE(COALESCE(guardian_phone, ''), '[^0-9]', '', 'g'), 10) = %s
            )
        ),
        chain AS (
            SELECT id, 0 AS depth FROM base
            UNION
            SELECT p.id, c.depth + 1
            FROM patients p JOIN chain c ON p.guardian_patient_id = c.id
            WHERE p.status = 'ACTIVE' AND c.depth < 3
        )
        SELECT p.id, p.patient_code, p.first_name, p.last_name, p.date_of_birth, p.gender,
               p.email, p.is_dependent, p.guardian_patient_id, p.relationship_to_contact,
               p.created_at, COALESCE(b.direct_match, FALSE) AS direct_match
        FROM patients p
        JOIN (SELECT DISTINCT id FROM chain) c ON c.id = p.id
        LEFT JOIN base b ON b.id = p.id
        ORDER BY p.id
        """,
        get_phone_query_params(phone) + get_phone_query_params(phone) + (norm_10,),
    )
    return [_row(cur, r) for r in cur.fetchall()]


def phone_has_any_patient(cur, phone: str) -> bool:
    """Of any status, by the same phone columns as patients_for_phone."""
    cur.execute(
        f"SELECT EXISTS (SELECT 1 FROM patients WHERE {get_phone_query_condition()} "
        "OR RIGHT(REGEXP_REPLACE(COALESCE(guardian_phone, ''), '[^0-9]', '', 'g'), 10) = %s)",
        get_phone_query_params(phone) + (normalize_phone(phone) or phone,),
    )
    return bool(cur.fetchone()[0])


# ─── patient create / update ─────────────────────────────────────────────────

PATIENT_EDITABLE_FIELDS = ("first_name", "last_name", "date_of_birth", "gender", "email", "relationship_to_contact")


def patient_update(cur, patient_id: int, changes: Dict[str, Any]) -> None:
    unknown = set(changes) - set(PATIENT_EDITABLE_FIELDS)
    if unknown or not changes:
        raise ValueError(f"Fields not editable from the mobile app: {sorted(unknown)}")
    fields = [f for f in PATIENT_EDITABLE_FIELDS if f in changes]
    assignments = ", ".join(f"{f} = %s" for f in fields)
    cur.execute(
        f"UPDATE patients SET {assignments}, updated_at = CURRENT_TIMESTAMP WHERE id = %s AND status = 'ACTIVE'",
        [changes[f] for f in fields] + [patient_id],
    )


def patient_changes_add(cur, patient_id: int, account: str, changes: List[tuple]) -> None:
    """`changes`: (field, old value, new value). The table name has its own line, because PostgreSQL quotes
    the line of an error, for example when migration 060 is missing. The values must not get into a log."""
    for field, old, new in changes:
        cur.execute(
            """
            INSERT INTO
                mobile_patient_changes
                (patient_id, changed_by_account, field_name, old_value, new_value)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (patient_id, account, field, None if old is None else str(old), None if new is None else str(new)),
        )


def patient_has_coming_appointment(cur, patient_id: int, today) -> bool:
    cur.execute(
        "SELECT EXISTS (SELECT 1 FROM appointments WHERE patient_id = %s AND appointment_date::date >= %s "
        "AND COALESCE(status, '') NOT IN ('CANCELLED', 'RESCHEDULED', 'COMPLETED', 'NO_SHOW'))",
        (patient_id, today),
    )
    return bool(cur.fetchone()[0])


def patient_language(cur, patient_id: int) -> Optional[str]:
    cur.execute("SELECT preferred_language FROM patients WHERE id = %s", (patient_id,))
    row = cur.fetchone()
    return row[0] if row else None


def patient_set_language(cur, patient_id: int, language: str) -> None:
    cur.execute(
        "UPDATE patients SET preferred_language = %s, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = %s AND status = 'ACTIVE'",
        (language, patient_id),
    )


def patient_find_identical(cur, first_name: str, last_name: str, date_of_birth, phone: str) -> Optional[int]:
    """The duplicate check of the WhatsApp registration: same phone, name and date of birth."""
    from services import patient_service

    found = patient_service.find_identical_registered_patient(cur, first_name, last_name, date_of_birth.isoformat(), phone)
    return int(found[0]) if found else None


def patient_register(cur, *, first_name: str, last_name: str, date_of_birth, gender: str, phone: str) -> int:
    """Created by the hospital's shared registration service, in this transaction."""
    from services import patient_service

    saved = patient_service.register_new_patient(
        first_name=first_name, last_name=last_name, date_of_birth=date_of_birth.isoformat(), gender=gender,
        phone=phone, whatsapp_number=phone, preferred_language="ENGLISH", conn=cur.connection,
    )
    return int(saved["id"])


def patient_registration_audit(cur, patient_id: int, now) -> None:
    """Without the name, phone or date of birth."""
    cur.execute(
        "INSERT INTO audit_logs (action, entity_type, entity_id, new_values, reason, created_at) "
        "VALUES ('CREATE_PATIENT', 'patients', %s, %s, 'Self-registration in the mobile app', %s)",
        (patient_id, json.dumps({"channel": "MOBILE_APP"}), now),
    )


def dependent_insert(cur, *, first_name: str, last_name: str, date_of_birth, gender: str, phone: str,
                     guardian_patient_id: int, relationship: str) -> int:
    """Same columns as the WhatsApp dependent insert."""
    from services import patient_service

    new_id, patient_code = patient_service.get_next_canonical_patient_id(cur)
    cur.execute(
        """
        INSERT INTO patients (
            id, patient_code, first_name, last_name, date_of_birth, gender, phone, whatsapp_number,
            guardian_patient_id, guardian_phone, relationship_to_contact, is_dependent,
            preferred_language, registration_date, status, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE,
                  'ENGLISH', CURRENT_TIMESTAMP, 'ACTIVE', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """,
        (new_id, patient_code, first_name, last_name, date_of_birth, gender, phone, phone,
         guardian_patient_id, phone, relationship),
    )
    return int(new_id)


# ─── appointments ────────────────────────────────────────────────────────────

_APPOINTMENT_SELECT = """
    SELECT a.booking_id, a.patient_id, a.doctor_id, a.appointment_date::date AS date,
           a.appointment_time AS time, a.status, a.patient_reason AS reason,
           p.first_name, p.last_name, d.display_name AS doctor_name, dept.department_name AS department
    FROM appointments a
    JOIN patients p ON p.id = a.patient_id
    LEFT JOIN doctors d ON d.id = a.doctor_id
    LEFT JOIN departments dept ON dept.id = COALESCE(a.department_id, d.department_id)
"""

# Still to come and not finished. "past" is exactly the opposite, so every appointment is in one list.
_UPCOMING = """COALESCE(
    (a.appointment_date::date + COALESCE(a.appointment_time, TIME '00:00')) > %s
    AND COALESCE(a.status, '') NOT IN ('CANCELLED', 'RESCHEDULED', 'COMPLETED', 'NO_SHOW'), FALSE)"""


def appointments_list(cur, patient_ids: List[int], scope: str, now, limit: int) -> List[Dict[str, Any]]:
    """`now` is naive hospital-local time, like the stored date and time. Matches exact patient ids:
    appointment_service.get_patient_appointments looks ids up as a PART of patient_code and can
    return another patient's appointments."""
    condition, order = (_UPCOMING, "ASC") if scope == "upcoming" else (f"NOT {_UPCOMING}", "DESC")
    cur.execute(
        f"{_APPOINTMENT_SELECT} WHERE a.patient_id = ANY(%s) AND a.booking_id IS NOT NULL AND {condition} "
        f"ORDER BY a.appointment_date {order}, a.appointment_time {order}, a.id LIMIT %s",
        (list(patient_ids), now, limit),
    )
    return [_row(cur, r) for r in cur.fetchall()]


def appointment_get(cur, booking_id: str) -> Optional[Dict[str, Any]]:
    cur.execute(f"{_APPOINTMENT_SELECT} WHERE a.booking_id = %s", (booking_id,))
    return _row(cur, cur.fetchone())


def appointment_set_insurance(cur, booking_id: str, status: str) -> None:
    cur.execute("UPDATE appointments SET insurance_status = %s WHERE booking_id = %s", (status, booking_id))


def insurance_at_booking(cur, patient_id: int, limit: int) -> List[Dict[str, Any]]:
    """What was said about insurance when booking, the latest visits first."""
    cur.execute(
        "SELECT appointment_date::date AS date, insurance_status FROM appointments "
        "WHERE patient_id = %s AND insurance_status IS NOT NULL "
        "AND COALESCE(status, '') NOT IN ('CANCELLED', 'RESCHEDULED') "
        "ORDER BY appointment_date DESC, appointment_time DESC, id DESC LIMIT %s", (patient_id, limit))
    return [_row(cur, r) for r in cur.fetchall()]


def insurance_valid(cur, patient_id: int, today) -> Optional[str]:
    """The insurer of a policy that covers today. `status` stays 'Active' after the end date, so both count."""
    cur.execute(
        "SELECT COALESCE(NULLIF(insurance_provider, ''), 'Insurance') FROM patient_insurance "
        "WHERE patient_id = %s AND UPPER(status) = 'ACTIVE' AND (coverage_start_date IS NULL OR coverage_start_date <= %s) "
        "AND (coverage_end_date IS NULL OR coverage_end_date >= %s) ORDER BY insurance_id DESC LIMIT 1",
        (patient_id, today, today),
    )
    row = cur.fetchone()
    return row[0] if row else None


# ─── mobile_registration_tokens ──────────────────────────────────────────────

def registration_insert(cur, phone: str, token_hash: str, scope: str, device_id: Optional[str], expires_at, now) -> None:
    cur.execute(
        "INSERT INTO mobile_registration_tokens (phone, token_hash, scope, device_id, expires_at, created_at) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (phone, token_hash, scope, device_id, expires_at, now),
    )


def registration_get_for_update(cur, token_hash: str) -> Optional[Dict[str, Any]]:
    cur.execute(
        "SELECT id, phone, scope, device_id, expires_at, used_at, patient_id FROM mobile_registration_tokens "
        "WHERE token_hash = %s FOR UPDATE",
        (token_hash,),
    )
    return _row(cur, cur.fetchone())


def registration_use(cur, token_id: int, patient_id: int, created: bool, now) -> None:
    cur.execute(
        "UPDATE mobile_registration_tokens SET used_at = %s, patient_id = %s, created_patient = %s WHERE id = %s",
        (now, patient_id, created, token_id),
    )


def registration_count_since(cur, phone: str, since) -> int:
    cur.execute(
        "SELECT COUNT(*) FROM mobile_registration_tokens WHERE phone = %s AND created_patient AND used_at > %s",
        (phone, since),
    )
    return int(cur.fetchone()[0])


# ─── mobile_idempotency_keys ─────────────────────────────────────────────────

def idempotency_get(cur, phone: str, key: str, since) -> Optional[Dict[str, Any]]:
    cur.execute(
        "SELECT request_hash, booking_id FROM mobile_idempotency_keys "
        "WHERE phone = %s AND idempotency_key = %s AND created_at >= %s",
        (phone, key, since),
    )
    return _row(cur, cur.fetchone())


def idempotency_put(cur, phone: str, key: str, request_hash: str, booking_id: str, now, expired_before) -> None:
    cur.execute("DELETE FROM mobile_idempotency_keys WHERE phone = %s AND created_at < %s",
                (phone, expired_before))
    cur.execute(
        "INSERT INTO mobile_idempotency_keys (phone, idempotency_key, request_hash, booking_id, created_at) "
        "VALUES (%s, %s, %s, %s, %s)",
        (phone, key, request_hash, booking_id, now),
    )


# ─── departments, doctors, schedules (read-only) ─────────────────────────────

_DOCTOR_SELECT = """
    SELECT d.id, d.display_name AS name, d.department_id, dept.department_name AS department,
           d.specialization, d.qualification, d.experience_years, d.consultation_fee,
           d.status, dept.status AS department_status
    FROM doctors d JOIN departments dept ON dept.id = d.department_id
"""


def departments_active(cur) -> List[Dict[str, Any]]:
    # 'DummyDept...' rows are test data; the WhatsApp menus hide them too.
    cur.execute(
        "SELECT id, department_name AS name FROM departments "
        "WHERE status = 'ACTIVE' AND department_name NOT LIKE %s ORDER BY department_name",
        ("DummyDept%",),
    )
    return [_row(cur, r) for r in cur.fetchall()]


def doctors_active(cur, department_id: Optional[int], q: Optional[str]) -> List[Dict[str, Any]]:
    where = ["d.status = 'ACTIVE'", "dept.status = 'ACTIVE'", "dept.department_name NOT LIKE %s"]
    params: List[Any] = ["DummyDept%"]
    if department_id is not None:
        where.append("d.department_id = %s")
        params.append(department_id)
    if q:
        # Escape LIKE wildcards so "%" or "_" typed by the user is matched literally.
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(d.display_name ILIKE %s OR d.specialization ILIKE %s)")
        params += [like, like]
    cur.execute(f"{_DOCTOR_SELECT} WHERE {' AND '.join(where)} ORDER BY d.display_name, d.id", params)
    return [_row(cur, r) for r in cur.fetchall()]


def doctor_get(cur, doctor_id: int) -> Optional[Dict[str, Any]]:
    cur.execute(f"{_DOCTOR_SELECT} WHERE d.id = %s", (doctor_id,))
    return _row(cur, cur.fetchone())


def doctor_shifts(cur, doctor_id: int, first, last) -> List[Dict[str, Any]]:
    """ACTIVE shifts in force on any day of the range (ON_LEAVE shifts are excluded)."""
    cur.execute(
        """
        SELECT UPPER(day_of_week) AS day_of_week, start_time, end_time, slot_duration_minutes,
               effective_from::date AS effective_from, effective_to::date AS effective_to
        FROM doctor_schedules
        WHERE doctor_id = %s AND UPPER(status) = 'ACTIVE' AND slot_duration_minutes > 0
          AND effective_from <= %s AND (effective_to IS NULL OR effective_to >= %s)
        """,
        (doctor_id, last, first),
    )
    return [_row(cur, r) for r in cur.fetchall()]


def doctor_booked(cur, doctor_id: int, first, last) -> Dict[Any, set]:
    """{date: {"HH:MM", ...}} of taken slots."""
    cur.execute(
        """
        SELECT appointment_date::date, appointment_time FROM appointments
        WHERE doctor_id = %s AND appointment_date BETWEEN %s AND %s
          AND appointment_time IS NOT NULL AND status NOT IN ('CANCELLED', 'RESCHEDULED')
        """,
        (doctor_id, first, last),
    )
    booked: Dict[Any, set] = {}
    for day, time in cur.fetchall():
        booked.setdefault(day, set()).add(time.strftime("%H:%M"))
    return booked


# ─── chat: departments for symptoms, and the step a conversation is at ───────

def departments_bookable(cur) -> List[Dict[str, Any]]:
    """ACTIVE departments with an ACTIVE doctor who has working hours."""
    cur.execute(
        """
        SELECT dept.id, dept.department_name AS name FROM departments dept
        WHERE dept.status = 'ACTIVE' AND dept.department_name NOT LIKE %s AND EXISTS (
            SELECT 1 FROM doctors d JOIN doctor_schedules s ON s.doctor_id = d.id
            WHERE d.department_id = dept.id AND d.status = 'ACTIVE' AND UPPER(s.status) = 'ACTIVE'
              AND (s.effective_to IS NULL OR s.effective_to >= CURRENT_DATE))
        ORDER BY dept.department_name
        """,
        ("DummyDept%",),
    )
    return [_row(cur, r) for r in cur.fetchall()]


def symptom_terms(cur) -> List[Dict[str, Any]]:
    cur.execute(
        "SELECT m.term, m.priority, m.is_emergency, m.department_id, d.department_name AS department "
        "FROM symptom_department_map m LEFT JOIN departments d ON d.id = m.department_id WHERE m.active")
    return [_row(cur, r) for r in cur.fetchall()]


def flow_get(cur, conversation_id: int, now) -> Optional[Dict[str, Any]]:
    cur.execute("SELECT id, flow, step, data, version FROM mobile_chat_flows "
                "WHERE conversation_id = %s AND expires_at > %s", (conversation_id, now))
    return _row(cur, cur.fetchone())


def flow_save(cur, conversation_id: int, flow: str, step: str, data: Dict[str, Any], now, expires_at) -> Dict[str, Any]:
    cur.execute(
        """
        INSERT INTO mobile_chat_flows (conversation_id, flow, step, data, updated_at, expires_at)
        VALUES (%s, %s, %s, %s::jsonb, %s, %s)
        ON CONFLICT (conversation_id) DO UPDATE
        SET flow = EXCLUDED.flow, step = EXCLUDED.step, data = EXCLUDED.data,
            version = mobile_chat_flows.version + 1, updated_at = EXCLUDED.updated_at, expires_at = EXCLUDED.expires_at
        RETURNING id, flow, step, data, version
        """,
        (conversation_id, flow, step, json.dumps(data), now, expires_at),
    )
    return _row(cur, cur.fetchone())


# ─── mobile_callback_requests ────────────────────────────────────────────────

def callback_count_since(cur, phone: str, since) -> int:
    cur.execute("SELECT COUNT(*) FROM mobile_callback_requests WHERE account_phone = %s AND created_at > %s",
                (phone, since))
    return int(cur.fetchone()[0])


def callback_insert(cur, patient_id: int, phone: str, preferred_time: str, note: Optional[str], now) -> int:
    cur.execute(
        "INSERT INTO mobile_callback_requests (patient_id, account_phone, preferred_time, note, status, created_at) "
        "VALUES (%s, %s, %s, %s, 'NEW', %s) RETURNING id",
        (patient_id, phone, preferred_time, note, now),
    )
    return int(cur.fetchone()[0])


def callback_notify(cur, request_id: int, conversation_id: int, patient_id: int, reason: str, details: str) -> None:
    """Into the escalation list of the staff dashboard."""
    cur.execute(
        "INSERT INTO escalations (conversation_id, patient_id, escalation_reason, patient_question, status, "
        "created_at, updated_at) VALUES (%s, %s, %s, %s, 'OPEN', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP) RETURNING id",
        (conversation_id, patient_id, reason, details),
    )
    cur.execute("UPDATE mobile_callback_requests SET escalation_id = %s WHERE id = %s", (cur.fetchone()[0], request_id))


# ─── chat: conversations and messages ────────────────────────────────────────
# Conversations are found by their code prefix APP_<phone>_<patient id>_, which never changes,
# and not by conversations.patient_id, which the agent may rewrite.

def chat_active(cur, code_prefix: str) -> Optional[Dict[str, Any]]:
    """Also an ESCALATED one: the user keeps chatting while staff look at the request."""
    cur.execute(
        """
        SELECT id, conversation_code,
               COALESCE(last_message_at, created_at) < CURRENT_TIMESTAMP - INTERVAL '24 hours' AS idle
        FROM conversations
        WHERE channel = 'MOBILE_APP' AND conversation_status IN ('ACTIVE', 'ESCALATED')
          AND LEFT(conversation_code, %s) = %s
        ORDER BY id DESC LIMIT 1
        """,
        (len(code_prefix), code_prefix),
    )
    return _row(cur, cur.fetchone())


def chat_close(cur, conversation_id: int) -> None:
    """An ESCALATED one keeps its status for staff."""
    cur.execute("UPDATE conversations SET conversation_status = 'COMPLETED', ended_at = CURRENT_TIMESTAMP "
                "WHERE id = %s AND conversation_status = 'ACTIVE'", (conversation_id,))


def chat_create(cur, code: str, patient_id: int, phone: str, language: str) -> int:
    cur.execute(
        """
        INSERT INTO conversations (conversation_code, patient_id, whatsapp_number, channel, language,
                                   current_intent, conversation_status, started_at, last_message_at,
                                   created_at, updated_at)
        VALUES (%s, %s, %s, 'MOBILE_APP', %s, 'GREETING', 'ACTIVE', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        RETURNING id
        """,
        (code, patient_id, phone, language),
    )
    return int(cur.fetchone()[0])


def chat_last_message_id(cur, conversation_id: int) -> int:
    cur.execute("SELECT COALESCE(MAX(id), 0) FROM messages WHERE conversation_id = %s", (conversation_id,))
    return int(cur.fetchone()[0])


def chat_messages_after(cur, conversation_id: int, after_id: int) -> List[Dict[str, Any]]:
    cur.execute(
        "SELECT id, sender_type, message_text, created_at FROM messages "
        "WHERE conversation_id = %s AND id > %s ORDER BY id",
        (conversation_id, after_id),
    )
    return [_row(cur, r) for r in cur.fetchall()]


def chat_hide(cur, message_ids: List[int], instead: Optional[str] = None) -> None:
    """Keep the rows for staff, but as SYSTEM entries: the app user never saw these texts.
    `instead`: replaces a text that must not be kept."""
    if message_ids and instead:
        cur.execute("UPDATE messages SET sender_type = 'SYSTEM', message_text = %s WHERE id = ANY(%s)",
                    (instead, message_ids))
    elif message_ids:
        cur.execute("UPDATE messages SET sender_type = 'SYSTEM' WHERE id = ANY(%s)", (message_ids,))


def chat_add(cur, conversation_id: int, sender: str, text: str, language: str, intent: str, before=()) -> None:
    """`before`: rows of this turn the new message must be listed ahead of."""
    times = [r["created_at"] for r in before if r["created_at"]]
    cur.execute(
        "INSERT INTO messages (conversation_id, sender_type, message_type, message_text, language, intent, created_at) "
        "VALUES (%s, %s, 'TEXT', %s, %s, %s, COALESCE(%s, CURRENT_TIMESTAMP))",
        (conversation_id, sender, text, language, intent, min(times) - timedelta(milliseconds=1) if times else None),
    )
    cur.execute("UPDATE conversations SET last_message_at = CURRENT_TIMESTAMP WHERE id = %s", (conversation_id,))


def chat_history(cur, code_prefix: str, limit: int) -> List[Dict[str, Any]]:
    """The latest `limit` messages, oldest first. SYSTEM entries are internal."""
    cur.execute(
        """
        SELECT * FROM (
            SELECT m.id, m.sender_type, m.message_text, m.created_at::timestamptz AS created_at
            FROM messages m JOIN conversations c ON c.id = m.conversation_id
            WHERE c.channel = 'MOBILE_APP' AND LEFT(c.conversation_code, %s) = %s
              AND m.sender_type <> 'SYSTEM' AND COALESCE(m.message_text, '') <> ''
            ORDER BY m.created_at DESC, m.id DESC LIMIT %s
        ) latest ORDER BY created_at, id
        """,
        (len(code_prefix), code_prefix, limit),
    )
    return [_row(cur, r) for r in cur.fetchall()]


def chat_save_cards(cur, conversation_id: int, after_id: int, cards: List[Dict[str, Any]]) -> None:
    """For the answer of this turn, the last one after message `after_id`."""
    cur.execute(
        "INSERT INTO mobile_chat_cards (message_id, cards) SELECT id, %s::jsonb FROM messages "
        "WHERE conversation_id = %s AND id > %s AND sender_type = 'AI_AGENT' ORDER BY id DESC LIMIT 1 "
        "ON CONFLICT (message_id) DO UPDATE SET cards = EXCLUDED.cards",
        (json.dumps(cards), conversation_id, after_id),
    )


def chat_cards(cur, message_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    cur.execute("SELECT message_id, cards FROM mobile_chat_cards WHERE message_id = ANY(%s)", (message_ids,))
    return dict(cur.fetchall())


def appointment_owners(cur, references: List[str]) -> set:
    """Patient ids of appointments with one of these booking ids (upper case, no dashes) or row ids."""
    cur.execute(
        "SELECT DISTINCT patient_id FROM appointments "
        "WHERE UPPER(REPLACE(booking_id, '-', '')) = ANY(%s) OR id::text = ANY(%s)",
        (references, references),
    )
    return {r[0] for r in cur.fetchall()}


def appointment_booking_ids(cur, references: List[str]) -> List[str]:
    """Booking ids of the same appointments as appointment_owners."""
    cur.execute(
        "SELECT DISTINCT booking_id FROM appointments WHERE booking_id IS NOT NULL "
        "AND (UPPER(REPLACE(booking_id, '-', '')) = ANY(%s) OR id::text = ANY(%s))",
        (references, references),
    )
    return [r[0] for r in cur.fetchall()]


# ─── Health records ──────────────────────────────────────────────────────────

# The readers of services/patient_360_service.py fill missing values with texts such as "Confirmed" or
# "No acute abnormality", which a patient must not see. So these read what is really on file.

def _all(cur) -> List[Dict[str, Any]]:
    return [_row(cur, r) for r in cur.fetchall()]


def records_lab(cur, patient_id: int, limit: int) -> List[Dict[str, Any]]:
    """Only results that the laboratory has verified."""
    cur.execute(
        "SELECT COALESCE(t.test_name, r.test_parameter, '-') AS test_name, r.test_parameter, r.result_value, r.unit, "
        "r.reference_range, r.result_date FROM lab_results r "
        "LEFT JOIN lab_orders o ON o.lab_order_id = r.lab_order_id LEFT JOIN lab_tests t ON t.lab_test_id = o.lab_test_id "
        "WHERE r.patient_id = %s AND (o.lab_order_id IS NULL OR o.patient_id = r.patient_id) "
        "AND r.verification_status = 'Verified' AND r.result_value IS NOT NULL "
        "ORDER BY r.result_date DESC NULLS LAST, r.lab_result_id DESC LIMIT %s", (patient_id, limit))
    return _all(cur)


def records_prescriptions(cur, patient_id: int, limit: int) -> List[Dict[str, Any]]:
    cur.execute(
        "SELECT COALESCE(m.medication_name, m.generic_name) AS medication, i.dosage, i.frequency, i.duration, "
        "i.instructions, p.prescription_date FROM prescriptions p "
        "JOIN prescription_items i ON i.prescription_id = p.prescription_id "
        "JOIN medications m ON m.medication_id = i.medication_id "
        "WHERE p.patient_id = %s AND COALESCE(UPPER(p.status), '') NOT IN ('CANCELLED', 'DRAFT') "
        "AND COALESCE(UPPER(i.status), '') <> 'CANCELLED' AND COALESCE(m.medication_name, m.generic_name) IS NOT NULL "
        "ORDER BY p.prescription_date DESC NULLS LAST, i.prescription_item_id DESC LIMIT %s", (patient_id, limit))
    return _all(cur)


def records_diagnoses(cur, patient_id: int, limit: int) -> List[Dict[str, Any]]:
    cur.execute(
        "SELECT diagnosis_name, diagnosis_date FROM diagnoses WHERE patient_id = %s AND diagnosis_name IS NOT NULL "
        "ORDER BY diagnosis_date DESC NULLS LAST, diagnosis_id DESC LIMIT %s", (patient_id, limit))
    return _all(cur)


def records_admissions(cur, patient_id: int, limit: int) -> List[Dict[str, Any]]:
    cur.execute(
        "SELECT admission_number, reason_for_admission, admission_date, discharge_date FROM admissions "
        "WHERE patient_id = %s ORDER BY admission_date DESC NULLS LAST, admission_id DESC LIMIT %s", (patient_id, limit))
    return _all(cur)


def records_discharge_summaries(cur, patient_id: int, limit: int) -> List[Dict[str, Any]]:
    """Approved ones. The same id in both tables means the generated one, like in patient_360_service."""
    cur.execute(
        "SELECT summary_id, discharge_date FROM ("
        "SELECT summary_id, discharge_date::date AS discharge_date FROM dim_generated_discharge_summaries "
        "WHERE patient_id = %s AND LOWER(TRIM(approval_status)) IN ('approved', 'signed', 'final') "
        "UNION ALL SELECT d.summary_id, d.discharge_date FROM discharge_summaries d WHERE d.patient_id = %s "
        "AND NOT EXISTS (SELECT 1 FROM dim_generated_discharge_summaries g "
        "WHERE g.patient_id = d.patient_id AND g.summary_id = d.summary_id)) s "
        "ORDER BY discharge_date DESC NULLS LAST, summary_id DESC LIMIT %s", (patient_id, patient_id, limit))
    return _all(cur)


def records_discharge_waiting(cur, patient_id: int) -> bool:
    cur.execute(
        "SELECT EXISTS (SELECT 1 FROM dim_generated_discharge_summaries WHERE patient_id = %s "
        "AND LOWER(TRIM(approval_status)) LIKE 'pending%%')", (patient_id,))
    return cur.fetchone()[0]


def records_xrays(cur, patient_id: int, limit: int) -> List[Dict[str, Any]]:
    cur.execute(
        "SELECT scan_id, scan_type, review_status, radiologist_finding, COALESCE(created_at, analyzed_at, reviewed_at) "
        "AS scan_date, (image IS NOT NULL AND image <> '') AS has_image FROM radiology_scan WHERE patient_id = %s "
        "ORDER BY scan_date DESC NULLS LAST, scan_id DESC LIMIT %s", (patient_id, limit))
    return _all(cur)


# ─── mobile_device_tokens ────────────────────────────────────────────────────

def device_upsert(cur, phone: str, token: str, platform: str, device_id: str, now) -> None:
    """One row per token. It moves to the account that registered it last, and becomes active again."""
    cur.execute(
        """
        INSERT INTO mobile_device_tokens (phone, token, platform, device_id, created_at, last_seen_at)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (token) DO UPDATE SET
            phone = EXCLUDED.phone, platform = EXCLUDED.platform, device_id = EXCLUDED.device_id,
            last_seen_at = EXCLUDED.last_seen_at, revoked_at = NULL
        """,
        (phone, token, platform, device_id, now, now),
    )


def device_revoke(cur, phone: str, token: str, now) -> bool:
    """False if this phone has no such token. A token revoked earlier keeps its first revoked_at."""
    cur.execute(
        "UPDATE mobile_device_tokens SET revoked_at = COALESCE(revoked_at, %s) WHERE token = %s AND phone = %s",
        (now, token, phone),
    )
    return cur.rowcount > 0


def device_delete(cur, token: str) -> None:
    """The push service says the app is gone from that phone: the token will never work again."""
    cur.execute("DELETE FROM mobile_device_tokens WHERE token = %s", (token,))


# ─── mobile_account_settings ─────────────────────────────────────────────────

def account_settings_get(cur, phone: str) -> Optional[Dict[str, Any]]:
    """None when the account never changed a setting: the defaults apply."""
    cur.execute("SELECT notifications_enabled FROM mobile_account_settings WHERE phone = %s", (phone,))
    return _row(cur, cur.fetchone())


def account_settings_set_notifications(cur, phone: str, enabled: bool, now) -> None:
    cur.execute(
        """
        INSERT INTO mobile_account_settings (phone, notifications_enabled, updated_at) VALUES (%s, %s, %s)
        ON CONFLICT (phone) DO UPDATE SET
            notifications_enabled = EXCLUDED.notifications_enabled, updated_at = EXCLUDED.updated_at
        """,
        (phone, enabled, now),
    )


# ─── push notifications ──────────────────────────────────────────────────────

_PUSH_APPOINTMENT_SELECT = """
    SELECT a.booking_id, a.patient_id, a.appointment_date AS date, a.appointment_time AS time, a.status,
           a.created_at, d.last_name AS doctor_last_name, d.display_name AS doctor_display_name
    FROM appointments a
    LEFT JOIN doctors d ON d.id = a.doctor_id
"""


def push_appointment(cur, appointment_id: int) -> Optional[Dict[str, Any]]:
    """Only what a notification may show: no patient name and no reason for the visit."""
    cur.execute(f"{_PUSH_APPOINTMENT_SELECT} WHERE a.id = %s AND a.booking_id IS NOT NULL", (appointment_id,))
    return _row(cur, cur.fetchone())


def push_reminder_candidates(cur, after, until) -> List[Dict[str, Any]]:
    """CONFIRMED appointments from `after` (exclusive) to `until` (inclusive). Both are naive
    hospital-local times, like the stored date and time."""
    cur.execute(
        f"""{_PUSH_APPOINTMENT_SELECT}
        WHERE UPPER(COALESCE(a.status, '')) = 'CONFIRMED' AND a.booking_id IS NOT NULL
          AND a.appointment_time IS NOT NULL
          AND (a.appointment_date::date + a.appointment_time) > %s
          AND (a.appointment_date::date + a.appointment_time) <= %s
        ORDER BY a.appointment_date, a.appointment_time, a.id""",
        (after, until),
    )
    return _all(cur)


def push_targets(cur, patient_id: int) -> List[Dict[str, Any]]:
    """Active push tokens of accounts whose number is the patient's, or a guardian's (3 levels up),
    and that did not switch notifications off. The caller still checks each account's access."""
    cur.execute(
        """
        WITH RECURSIVE owners AS (
            SELECT id, guardian_patient_id, phone, whatsapp_number, guardian_phone, 0 AS depth
            FROM patients WHERE id = %s
            UNION ALL
            SELECT p.id, p.guardian_patient_id, p.phone, p.whatsapp_number, p.guardian_phone, o.depth + 1
            FROM patients p JOIN owners o ON p.id = o.guardian_patient_id
            WHERE o.depth < 3
        ),
        numbers AS (
            SELECT DISTINCT RIGHT(REGEXP_REPLACE(v.n, '[^0-9]', '', 'g'), 10) AS last10
            FROM owners, LATERAL (VALUES (phone), (whatsapp_number), (guardian_phone)) AS v(n)
            WHERE LENGTH(REGEXP_REPLACE(COALESCE(v.n, ''), '[^0-9]', '', 'g')) >= 10
        )
        SELECT t.phone, t.token
        FROM mobile_device_tokens t
        LEFT JOIN mobile_account_settings s ON s.phone = t.phone
        WHERE t.revoked_at IS NULL AND COALESCE(s.notifications_enabled, TRUE)
          AND RIGHT(REGEXP_REPLACE(t.phone, '[^0-9]', '', 'g'), 10) IN (SELECT last10 FROM numbers)
        ORDER BY t.id
        """,
        (patient_id,),
    )
    return _all(cur)


def notification_claim(cur, booking_id: str, kind: str, now) -> bool:
    """True for the one caller that may send this notification. Commit before sending."""
    cur.execute(
        "INSERT INTO notification_log (booking_id, kind, sent_at) VALUES (%s, %s, %s) "
        "ON CONFLICT (booking_id, kind) DO NOTHING RETURNING id",
        (booking_id, kind, now),
    )
    return cur.fetchone() is not None


def notification_forget(cur, booking_id: str, kinds: List[str]) -> None:
    """After a reschedule: the reminders are due again, for the new time."""
    cur.execute("DELETE FROM notification_log WHERE booking_id = %s AND kind = ANY(%s)", (booking_id, list(kinds)))


def push_tickets_add(cur, tickets: List[tuple], now) -> None:
    """tickets: (ticket id, token)."""
    for ticket_id, token in tickets:
        cur.execute(
            "INSERT INTO mobile_push_tickets (ticket_id, token, created_at) VALUES (%s, %s, %s) "
            "ON CONFLICT (ticket_id) DO NOTHING",
            (ticket_id, token, now),
        )


def push_tickets_due(cur, sent_before, limit: int) -> List[Dict[str, Any]]:
    cur.execute(
        "SELECT ticket_id, token FROM mobile_push_tickets WHERE created_at <= %s ORDER BY created_at LIMIT %s",
        (sent_before, limit),
    )
    return _all(cur)


def push_tickets_delete(cur, ticket_ids: List[str]) -> None:
    cur.execute("DELETE FROM mobile_push_tickets WHERE ticket_id = ANY(%s)", (list(ticket_ids),))


def push_tickets_expire(cur, sent_before) -> None:
    """Expo keeps receipts for 24 hours: older tickets can no longer be checked."""
    cur.execute("DELETE FROM mobile_push_tickets WHERE created_at < %s", (sent_before,))
