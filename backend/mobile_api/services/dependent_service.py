"""Patients and dependents of an account (contract #6-9).

Reads go through patient_scope, the same query that decides access, so a patient that is
listed is always one the account may open.
"""
from datetime import date
from typing import Any, Dict, Tuple

import utils.cache_service as cache_service
from mobile_api.errors import FORBIDDEN_PATIENT, VALIDATION_ERROR, MobileError
from mobile_api.services import db, hospital_time, patient_scope, repo

MIN_DATE_OF_BIRTH = date(1900, 1, 1)


def _check_date_of_birth(value: date) -> None:
    if value > hospital_time.today_ist():
        raise MobileError(422, VALIDATION_ERROR, "date_of_birth: cannot be in the future")
    if value < MIN_DATE_OF_BIRTH:
        raise MobileError(422, VALIDATION_ERROR, "date_of_birth: is too far in the past")


def _detail(account: patient_scope.AccountPatients, patient_id: int) -> Dict[str, Any]:
    row = next((r for r in account.rows if r["id"] == patient_id), None)
    if row is None:
        raise MobileError(403, FORBIDDEN_PATIENT, "You cannot access this patient")
    return {
        **patient_scope.to_summary(row, account.primary_id),
        "first_name": row.get("first_name") or "",
        "last_name": row.get("last_name") or "",
        "email": row.get("email"),
    }


def _forget_whatsapp_lookup() -> None:
    """The WhatsApp flow caches phone -> patients for 60 s. Call only AFTER the commit,
    otherwise a concurrent WhatsApp message could cache the old rows again."""
    cache_service.invalidate_cache("pat_phone_")


def list_patients(phone: str) -> Dict[str, Any]:
    account = patient_scope.load_account_patients(phone)
    return {"primary_patient_id": account.primary_id, "patients": account.summaries()}


def get_patient(phone: str, patient_id: int) -> Dict[str, Any]:
    return _detail(patient_scope.load_account_patients(phone), patient_id)


def update_patient(phone: str, patient_id: int, changes: Dict[str, Any]) -> Dict[str, Any]:
    """Update only the given fields (see repo.PATIENT_EDITABLE_FIELDS)."""
    if not changes:
        raise MobileError(422, VALIDATION_ERROR, "Nothing to update")
    if "date_of_birth" in changes:
        _check_date_of_birth(changes["date_of_birth"])

    with db.transaction() as cur:
        _detail(patient_scope.load_account_patients(phone, cur=cur), patient_id)  # still accessible?
        repo.patient_update(cur, patient_id, changes)
        result = _detail(patient_scope.load_account_patients(phone, cur=cur), patient_id)
    _forget_whatsapp_lookup()
    return result


def add_dependent(phone: str, first_name: str, last_name: str, date_of_birth: date, gender: str,
                  relationship: str) -> Tuple[Dict[str, Any], bool]:
    """Returns (patient, created). Sending the same person twice (double tap, retry after a
    lost response) returns the existing patient instead of creating a second record."""
    _check_date_of_birth(date_of_birth)

    with db.transaction() as cur:
        repo.lock_phone(cur, phone)
        account = patient_scope.load_account_patients(phone, cur=cur)
        if account.primary_id is None:
            raise MobileError(403, FORBIDDEN_PATIENT, "This account has no active patient")

        existing_id = repo.patient_find_identical(cur, first_name, last_name, date_of_birth, phone)
        if existing_id is not None:
            if existing_id == account.primary_id:
                raise MobileError(422, VALIDATION_ERROR, "This person is already the account's main patient")
            return _detail(account, existing_id), False

        new_id = repo.dependent_insert(
            cur, first_name=first_name, last_name=last_name, date_of_birth=date_of_birth, gender=gender,
            phone=phone, guardian_patient_id=account.primary_id, relationship=relationship,
        )
        result = _detail(patient_scope.load_account_patients(phone, cur=cur), new_id)
    _forget_whatsapp_lookup()
    return result, True
