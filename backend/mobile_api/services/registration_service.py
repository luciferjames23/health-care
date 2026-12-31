"""Self-registration of a new patient (POST /auth/register).

- The OTP check of a number without a patient gives a registration token instead of login tokens:
  random, only its SHA-256 is stored, 10 minutes, for this one purpose.
- A token registers one patient. Sending it again while it is valid (a lost response) signs in to that
  same patient and never creates another.
- The phone number always comes from the token. Patients are created by services.patient_service, which
  also gives WhatsApp registrations their patient ID.
- A number whose patients are all inactive cannot register: the front desk has to look at the record.
- Names, dates of birth, phone numbers and tokens are never logged.
"""
import logging
import os
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Optional

from mobile_api.errors import NOT_REGISTERED, RATE_LIMITED, RECORD_INACTIVE, UNAUTHORIZED, MobileError
from mobile_api.services import dependent_service, patient_scope, repo, token_service

logger = logging.getLogger("mobile_api.registration")

TOKEN_TTL_SECONDS = 600
SCOPE = "register"
MAX_PER_PHONE_PER_DAY = 3


def _now() -> datetime:
    return datetime.now(timezone.utc)


def enabled() -> bool:
    """SELF_REGISTRATION_ENABLED: may people without a patient record register in the app?"""
    return (os.getenv("SELF_REGISTRATION_ENABLED") or "true").strip().lower() not in ("false", "0", "no", "off")


def not_registered() -> MobileError:
    return MobileError(404, NOT_REGISTERED, "This phone number is not registered with the hospital")


def _refuse_inactive(cur, phone: str) -> None:
    """For a number without an active patient. Only after the OTP, so nobody can look up other people's numbers."""
    if repo.phone_has_any_patient(cur, phone):
        raise MobileError(403, RECORD_INACTIVE,
                          "Your record needs the hospital's help. Please contact the front desk.")


def issue_token(cur, phone: str, device_id: Optional[str]) -> Dict[str, Any]:
    """The answer to a correct OTP of a number without a patient."""
    _refuse_inactive(cur, phone)
    token = secrets.token_urlsafe(48)
    now = _now()
    repo.registration_insert(cur, phone, token_service.hash_refresh_token(token), SCOPE, device_id,
                             now + timedelta(seconds=TOKEN_TTL_SECONDS), now)
    return {"is_new_user": True, "registration_token": token, "expires_in": TOKEN_TTL_SECONDS}


def _invalid_token() -> MobileError:
    return MobileError(401, UNAUTHORIZED, "Your registration has expired. Please request a new code.")


def _signed_in(cur, row: Dict[str, Any], patient_id: int) -> Dict[str, Any]:
    account = patient_scope.load_account_patients(row["phone"], cur=cur)
    patient = next((p for p in account.summaries() if p["id"] == patient_id), None)
    if patient is None:  # deactivated since
        if account.primary_id is None:
            _refuse_inactive(cur, row["phone"])
        raise _invalid_token()
    tokens = token_service.issue_tokens(cur, row["phone"], account.primary_id, row.get("device_id"))
    return {**tokens, "patient": patient, "patients": account.summaries()}


def register(token: str, first_name: str, last_name: str, date_of_birth: date, gender: str) -> Dict[str, Any]:
    if not enabled():
        raise not_registered()
    now = _now()
    created = False
    with dependent_service.saving() as cur:
        # Locks the row: of two requests with the same token, the second one finds it used.
        row = repo.registration_get_for_update(cur, token_service.hash_refresh_token(token))
        if row is None or row["scope"] != SCOPE or row["expires_at"] <= now:
            raise _invalid_token()
        if row["used_at"] is not None:
            return _signed_in(cur, row, row["patient_id"])

        dependent_service.check_date_of_birth(date_of_birth)
        phone = row["phone"]
        repo.lock_phone(cur, phone)
        if patient_scope.load_account_patients(phone, cur=cur).primary_id is None:
            _refuse_inactive(cur, phone)
        patient_id = repo.patient_find_identical(cur, first_name, last_name, date_of_birth, phone)
        if patient_id is None:
            if repo.registration_count_since(cur, phone, now - timedelta(days=1)) >= MAX_PER_PHONE_PER_DAY:
                raise MobileError(429, RATE_LIMITED, "Too many registrations for this number. Please try again tomorrow.")
            patient_id = repo.patient_register(cur, first_name=first_name, last_name=last_name,
                                               date_of_birth=date_of_birth, gender=gender, phone=phone)
            repo.patient_registration_audit(cur, patient_id, now)
            created = True
        repo.registration_use(cur, row["id"], patient_id, created, now)
        result = _signed_in(cur, row, patient_id)
    if created:
        dependent_service.forget_whatsapp_lookup()
        logger.info("Patient %s registered in the mobile app", patient_id)
    return result
