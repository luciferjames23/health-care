"""The settings of an account and the last digits of its number (contract #24-25).

The language is patients.preferred_language of the account's primary patient, the field the
dashboard already uses, so it is kept when the app is installed again. notifications_enabled
(appointment push notifications, default on) is in mobile_account_settings.
"""
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from mobile_api.errors import FORBIDDEN_PATIENT, MobileError
from mobile_api.services import db, patient_scope, repo

# As the dashboard writes them. Older rows also have ENGLISH or nothing.
LANGUAGE_NAMES = {"en": "English", "ta": "Tamil", "hi": "Hindi", "te": "Telugu",
                  "ml": "Malayalam", "kn": "Kannada", "ur": "Urdu"}
_CODES = {name.upper(): code for code, name in LANGUAGE_NAMES.items()}


def can_edit_self() -> bool:
    """ALLOW_SELF_IDENTITY_EDIT: may patients change their own name, date of birth and gender?"""
    return (os.getenv("ALLOW_SELF_IDENTITY_EDIT") or "true").strip().lower() not in ("false", "0", "no", "off")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _notifications_enabled(cur, phone: str) -> bool:
    settings = repo.account_settings_get(cur, phone)
    return True if settings is None else bool(settings["notifications_enabled"])


def _out(cur, phone: str, language: str) -> Dict[str, Any]:
    return {"phone_last4": phone[-4:], "language": language, "can_edit_self": can_edit_self(),
            "notifications_enabled": _notifications_enabled(cur, phone)}


def _language_code(stored: Optional[str]) -> str:
    return _CODES.get((stored or "").strip().upper(), "en")


def _primary_id(cur, phone: str) -> int:
    primary_id = patient_scope.load_account_patients(phone, cur=cur).primary_id
    if primary_id is None:
        raise MobileError(403, FORBIDDEN_PATIENT, "This account has no active patient")
    return primary_id


def get_account(phone: str) -> Dict[str, Any]:
    with db.transaction() as cur:
        stored = repo.patient_language(cur, _primary_id(cur, phone))
        return _out(cur, phone, _language_code(stored))


def update_account(phone: str, language: Optional[str] = None,
                   notifications_enabled: Optional[bool] = None) -> Dict[str, Any]:
    """None: leave that setting as it is."""
    with db.transaction() as cur:
        primary_id = _primary_id(cur, phone)
        if language is not None:
            repo.patient_set_language(cur, primary_id, LANGUAGE_NAMES[language])
        else:
            language = _language_code(repo.patient_language(cur, primary_id))
        if notifications_enabled is not None:
            repo.account_settings_set_notifications(cur, phone, notifications_enabled, _now())
        return _out(cur, phone, language)


def set_language(phone: str, language: str) -> Dict[str, Any]:
    return update_account(phone, language=language)
