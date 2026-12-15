"""All SQL used by the mobile API. Every function takes an open cursor.

Kept in one module so tests can replace it with an in-memory fake (tests/mobile/fakes.py).
Times are passed in from Python (timezone-aware UTC) so checks never mix DB and app clocks.
"""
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


# ─── patient create / update ─────────────────────────────────────────────────

PATIENT_EDITABLE_FIELDS = ("first_name", "last_name", "date_of_birth", "gender", "email")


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


def patient_find_identical(cur, first_name: str, last_name: str, date_of_birth, phone: str) -> Optional[int]:
    """Same name + date of birth + phone, using the hospital-wide duplicate rule."""
    from services import patient_service

    match = patient_service.find_identical_registered_patient(
        cur, first_name, last_name, date_of_birth.isoformat(), phone)
    return int(match[0]) if match else None


def dependent_insert(cur, *, first_name: str, last_name: str, date_of_birth, gender: str, phone: str,
                     guardian_patient_id: int, relationship: str) -> int:
    """Same columns as the WhatsApp dependent insert. patient_service.register_new_patient is
    not used because it stores a made-up blood group ('O+') and address when none is given."""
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
