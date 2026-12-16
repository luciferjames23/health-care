"""Patients and dependents of an account (contract #6-9).

Reads go through patient_scope, the same query that decides access, so a patient that is
listed is always one the account may open.
"""
import logging
from contextlib import contextmanager
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import psycopg2
from psycopg2 import errors as pg_errors

import utils.cache_service as cache_service
from mobile_api.errors import (
    DEPENDENT_LIMIT, DUPLICATE_PATIENT, FORBIDDEN_PATIENT, NOT_FOUND, SELF_EDIT_DISABLED, VALIDATION_ERROR, MobileError,
)
from mobile_api.services import account_service, db, hospital_time, patient_scope, repo

logger = logging.getLogger("mobile_api")

MAX_AGE = 120
MAX_DEPENDENTS = 6  # also in the app: mobile/src/patients/family.ts


@contextmanager
def _saving():
    """A transaction in which a value that the database refuses is a 422, not a 500."""
    try:
        with db.transaction() as cur:
            yield cur
    except (psycopg2.DataError, pg_errors.CheckViolation) as exc:
        logger.warning("Patient details refused by the database: %s", type(exc).__name__)  # the message has values
        raise MobileError(422, VALIDATION_ERROR, "Some details are not valid. Please check them and try again.") from None


def _check_date_of_birth(value: date) -> None:
    today = hospital_time.today()
    if value > today:
        raise MobileError(422, VALIDATION_ERROR, "date_of_birth: cannot be in the future")
    if (value.year + MAX_AGE, value.month, value.day) < (today.year, today.month, today.day):
        raise MobileError(422, VALIDATION_ERROR, f"date_of_birth: cannot be more than {MAX_AGE} years ago")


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
    with db.transaction() as cur:
        detail = _detail(patient_scope.load_account_patients(phone, cur=cur), patient_id)
        coming = repo.patient_has_coming_appointment(cur, patient_id, hospital_time.today())
    return {**detail, "has_coming_appointment": coming}


def _differs(field: str, old: Any, new: Any) -> bool:
    if field == "gender":  # older records also have "M", "F" or "female"
        return (old or "").strip()[:1].upper() != new[:1]
    if field == "relationship_to_contact":
        return not (old or "").strip() or patient_scope.contract_relationship(old) != new
    return (old or "") != (new or "")


def _save(cur, phone: str, account: patient_scope.AccountPatients, patient_id: int,
          changes: Dict[str, Any]) -> Dict[str, Any]:
    """Save what is really different, with one row per field in the change history."""
    current = next(r for r in account.rows if r["id"] == patient_id)
    changes = {f: v for f, v in changes.items() if _differs(f, current.get(f), v)}
    if not changes:
        return _detail(account, patient_id)
    if "date_of_birth" in changes:
        _check_date_of_birth(changes["date_of_birth"])
    if set(changes) & {"first_name", "last_name", "date_of_birth"}:
        if _find_same_person(account.rows, {**current, **changes}) is not None:
            raise MobileError(409, DUPLICATE_PATIENT,
                              "Someone with this name and date of birth is already in your account")
    repo.patient_update(cur, patient_id, changes)
    repo.patient_changes_add(cur, patient_id, phone, [(f, current.get(f), v) for f, v in changes.items()])
    return _detail(patient_scope.load_account_patients(phone, cur=cur), patient_id)


def _follow_gender(current: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    """`relationship` as it is stored: a son or daughter, not just a child."""
    changes = dict(changes)
    stored = (current.get("relationship_to_contact") or "").strip()
    relationship = changes.pop("relationship", None)
    if relationship is None and stored and "gender" in changes:
        relationship = patient_scope.contract_relationship(stored)
    if relationship is not None:
        initial = (changes.get("gender") or current.get("gender") or "").strip()[:1].upper()
        changes["relationship_to_contact"] = patient_scope.relationship_for_gender(
            relationship, {"M": "Male", "F": "Female"}.get(initial))
    return changes


def update_patient(phone: str, patient_id: int, changes: Dict[str, Any]) -> Dict[str, Any]:
    """Update only the given fields of a dependent. Of the main patient only the email: see update_self."""
    if not changes:
        raise MobileError(422, VALIDATION_ERROR, "Nothing to update")

    with _saving() as cur:
        repo.lock_phone(cur, phone)
        account = patient_scope.load_account_patients(phone, cur=cur)
        _detail(account, patient_id)  # still accessible?
        if patient_id == account.primary_id:
            if set(changes) - {"email"}:
                raise MobileError(422, VALIDATION_ERROR, "The main patient's details cannot be changed here")
        else:
            current = next(r for r in account.rows if r["id"] == patient_id)
            changes = _follow_gender(current, changes)
        result = _save(cur, phone, account, patient_id, changes)
    _forget_whatsapp_lookup()
    return result


def update_self(phone: str, patient_id: int, changes: Dict[str, Any]) -> Dict[str, Any]:
    """Name, date of birth and gender of the account's own patient. Unknown ids and other patients
    get the same 404."""
    with _saving() as cur:
        repo.lock_phone(cur, phone)
        account = patient_scope.load_account_patients(phone, cur=cur)
        if patient_id != account.primary_id:
            raise MobileError(404, NOT_FOUND, "Patient not found")
        if not account_service.can_edit_self():
            raise MobileError(403, SELF_EDIT_DISABLED,
                              "Your details cannot be changed in the app. Please contact the hospital front desk.")
        if not changes:
            raise MobileError(422, VALIDATION_ERROR, "Nothing to update")
        result = _save(cur, phone, account, patient_id, changes)
    _forget_whatsapp_lookup()
    return result


def add_dependent(phone: str, first_name: str, last_name: str, date_of_birth: date, gender: str,
                  relationship: str) -> Tuple[Dict[str, Any], bool]:
    """Returns (patient, created). Sending the same person twice (double tap, retry after a
    lost response) returns the existing patient instead of creating a second record."""
    _check_date_of_birth(date_of_birth)

    with _saving() as cur:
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
