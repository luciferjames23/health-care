"""Which patients an account (= phone number) may act for.

Account patients = ACTIVE patients with that phone/whatsapp_number, dependents linked by
guardian_phone, and dependents reachable through the guardian_patient_id chain.
Primary patient = the oldest non-dependent patient whose own phone matches; else the first.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from mobile_api.errors import FORBIDDEN_PATIENT, MobileError
from mobile_api.services import db, repo

RELATIONSHIPS = ("SELF", "SPOUSE", "CHILD", "SON", "DAUGHTER", "PARENT", "FATHER", "MOTHER", "OTHER", "FAMILY")
_RELATIONSHIP_ALIASES = {"HUSBAND": "SPOUSE", "WIFE": "SPOUSE"}

# The app asks for "Child" or "Parent". The chat looks for a son, daughter, father or mother.
_BY_GENDER = {"CHILD": {"Male": "SON", "Female": "DAUGHTER"}, "PARENT": {"Male": "FATHER", "Female": "MOTHER"}}

_FAR_FUTURE = datetime.max.replace(tzinfo=timezone.utc)


def _created_key(p: Dict[str, Any]):
    created = p.get("created_at")
    if isinstance(created, datetime) and created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (created or _FAR_FUTURE, p["id"])


def pick_primary(patients: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not patients:
        return None
    owners = [p for p in patients if p.get("direct_match") and not p.get("is_dependent")]
    if owners:
        return min(owners, key=_created_key)
    return min(patients, key=lambda p: p["id"])


def contract_relationship(raw: Optional[str]) -> str:
    value = (raw or "").strip().upper()
    if not value:
        return "FAMILY"  # not recorded
    value = _RELATIONSHIP_ALIASES.get(value, value)
    # SELF is reserved for the account's primary patient.
    return value if value in RELATIONSHIPS and value != "SELF" else "OTHER"


def relationship_for_gender(relationship: str, gender: Optional[str]) -> str:
    """CHILD + Female -> DAUGHTER. SON + Female -> DAUGHTER, after the gender was corrected."""
    for general, specific in _BY_GENDER.items():
        if relationship == general or relationship in specific.values():
            return specific.get(gender, general)
    return relationship


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def to_summary(p: Dict[str, Any], primary_id: Optional[int]) -> Dict[str, Any]:
    is_self = p["id"] == primary_id
    name = f"{p.get('first_name') or ''} {p.get('last_name') or ''}".strip() or "Patient"
    return {
        "id": p["id"],
        "patient_code": p.get("patient_code"),
        "name": name,
        "relationship": "SELF" if is_self else contract_relationship(p.get("relationship_to_contact")),
        "is_self": is_self,
        "date_of_birth": _iso(p.get("date_of_birth")),
        "gender": p.get("gender"),
    }


class AccountPatients:
    def __init__(self, rows: List[Dict[str, Any]]):
        self.rows = rows
        primary = pick_primary(rows)
        self.primary_id: Optional[int] = primary["id"] if primary else None
        self.ids = {r["id"] for r in rows}

    def summaries(self) -> List[Dict[str, Any]]:
        ordered = sorted(self.rows, key=lambda r: (r["id"] != self.primary_id, r["id"]))
        return [to_summary(r, self.primary_id) for r in ordered]


def load_account_patients(phone: str, cur=None) -> AccountPatients:
    if cur is not None:
        return AccountPatients(repo.patients_for_phone(cur, phone))
    with db.transaction() as tx_cur:
        return AccountPatients(repo.patients_for_phone(tx_cur, phone))


def assert_patient_access(phone: str, patient_id: Any) -> AccountPatients:
    """Raise FORBIDDEN_PATIENT unless patient_id belongs to the account. Unknown ids get the
    same error, so the API never reveals whether a patient id exists."""
    account = load_account_patients(phone)
    try:
        pid = int(patient_id)
    except (TypeError, ValueError):
        pid = None
    if pid is None or pid not in account.ids:
        raise MobileError(403, FORBIDDEN_PATIENT, "You cannot access this patient")
    return account
