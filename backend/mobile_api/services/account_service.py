"""The language of an account and the last digits of its number (contract #24-25).

The language is patients.preferred_language of the account's primary patient, the field the
dashboard already uses, so it is kept when the app is installed again.
"""
import os
from typing import Any, Dict

from mobile_api.errors import FORBIDDEN_PATIENT, MobileError
from mobile_api.services import db, patient_scope, repo

# As the dashboard writes them. Older rows also have ENGLISH or nothing.
LANGUAGE_NAMES = {"en": "English", "ta": "Tamil", "hi": "Hindi", "te": "Telugu",
                  "ml": "Malayalam", "kn": "Kannada", "ur": "Urdu"}
_CODES = {name.upper(): code for code, name in LANGUAGE_NAMES.items()}


def can_edit_self() -> bool:
    """ALLOW_SELF_IDENTITY_EDIT: may patients change their own name, date of birth and gender?"""
    return (os.getenv("ALLOW_SELF_IDENTITY_EDIT") or "true").strip().lower() not in ("false", "0", "no", "off")


def _out(phone: str, language: str) -> Dict[str, Any]:
    return {"phone_last4": phone[-4:], "language": language, "can_edit_self": can_edit_self()}


def _primary_id(cur, phone: str) -> int:
    primary_id = patient_scope.load_account_patients(phone, cur=cur).primary_id
    if primary_id is None:
        raise MobileError(403, FORBIDDEN_PATIENT, "This account has no active patient")
    return primary_id


def get_account(phone: str) -> Dict[str, Any]:
    with db.transaction() as cur:
        stored = repo.patient_language(cur, _primary_id(cur, phone))
    return _out(phone, _CODES.get((stored or "").strip().upper(), "en"))


def set_language(phone: str, language: str) -> Dict[str, Any]:
    with db.transaction() as cur:
        repo.patient_set_language(cur, _primary_id(cur, phone), LANGUAGE_NAMES[language])
    return _out(phone, language)
