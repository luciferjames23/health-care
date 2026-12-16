"""Patients and dependents of an account (contract #6-9).

Reads go through patient_scope, the same query that decides access, so a patient that is
listed is always one the account may open.
"""
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import utils.cache_service as cache_service
from mobile_api.errors import (
    DEPENDENT_LIMIT, DUPLICATE_PATIENT, FORBIDDEN_PATIENT, VALIDATION_ERROR, MobileError,
)
from mobile_api.services import db, hospital_time, patient_scope, repo

MIN_DATE_OF_BIRTH = date(1900, 1, 1)
MAX_DEPENDENTS = 6  # also in the app: mobile/src/patients/family.ts


def _check_date_of_birth(value: date) -> None:
    if value > hospital_time.today():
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


def _clean(name: Optional[str]) -> str:
    name = " ".join((name or "").split()).casefold()
    return "" if name == "." else name  # "." stands for "no last name" in older records


def _find_same_person(rows: List[Dict[str, Any]], person: Dict[str, Any]) -> Optional[int]:
    """The id of another patient of the account with the same name and date of birth."""
    def key(p):
        return _clean(p.get("first_name")), _clean(p.get("last_name")), p.get("date_of_birth")

    return next((r["id"] for r in rows if r["id"] != person.get("id") and key(r) == key(person)), None)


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
    """Update only the given fields (see repo.PATIENT_EDITABLE_FIELDS). The name, date of birth and
    gender of the account's main patient can only be changed by the hospital."""
    if not changes:
        raise MobileError(422, VALIDATION_ERROR, "Nothing to update")
    if "date_of_birth" in changes:
        _check_date_of_birth(changes["date_of_birth"])

    with db.transaction() as cur:
        repo.lock_phone(cur, phone)
        account = patient_scope.load_account_patients(phone, cur=cur)
        _detail(account, patient_id)  # still accessible?
        if patient_id == account.primary_id and set(changes) - {"email"}:
            raise MobileError(422, VALIDATION_ERROR, "Only the hospital can change the main patient's details")
        current = next(r for r in account.rows if r["id"] == patient_id)
        if set(changes) & {"first_name", "last_name", "date_of_birth"}:
            if _find_same_person(account.rows, {**current, **changes}) is not None:
                raise MobileError(409, DUPLICATE_PATIENT,
                                  "Someone with this name and date of birth is already in your account")
        if "gender" in changes and changes["gender"] != current.get("gender"):
            changes = {**changes, "relationship_to_contact": patient_scope.relationship_for_gender(
                patient_scope.contract_relationship(current.get("relationship_to_contact")), changes["gender"])}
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

        existing_id = _find_same_person(account.rows, {
            "first_name": first_name, "last_name": last_name, "date_of_birth": date_of_birth})
        if existing_id is not None:
            if existing_id == account.primary_id:
                raise MobileError(422, VALIDATION_ERROR, "This person is already the account's main patient")
            return _detail(account, existing_id), False
        if len(account.rows) - 1 >= MAX_DEPENDENTS:
            raise MobileError(409, DEPENDENT_LIMIT, f"You can add up to {MAX_DEPENDENTS} family members")

        new_id = repo.dependent_insert(
            cur, first_name=first_name, last_name=last_name, date_of_birth=date_of_birth, gender=gender,
            phone=phone, guardian_patient_id=account.primary_id,
            relationship=patient_scope.relationship_for_gender(relationship, gender),
        )
        result = _detail(patient_scope.load_account_patients(phone, cur=cur), new_id)
    _forget_whatsapp_lookup()
    return result, True
