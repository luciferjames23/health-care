"""Requests to be called back by the front desk, from the Help screen and the chat (contract #27).

The front desk sees them in the escalation list of the staff dashboard. That list only shows entries with a
conversation, and takes the number to call from it, so the patient's app conversation is used.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional

from mobile_api.errors import RATE_LIMITED, MobileError
from mobile_api.services import db, patient_scope, repo

logger = logging.getLogger("mobile_api")

TIMES = {"NOW": "Now", "MORNING": "Morning", "AFTERNOON": "Afternoon", "EVENING": "Evening"}  # for staff, in English
MAX_NOTE = 200
MAX_PER_HOUR = 3
REASON = "Call-back request from the mobile app"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create(phone: str, patient_id: int, preferred_time: str, note: Optional[str],
           conversation: Callable[[], int]) -> Dict[str, Any]:
    """`conversation` gives the id of the account's conversation. It is only called for a saved request."""
    patient_scope.assert_patient_access(phone, patient_id)
    now = _now()
    with db.transaction() as cur:
        repo.lock_phone(cur, phone)  # so that parallel requests are counted too
        if repo.callback_count_since(cur, phone, now - timedelta(hours=1)) >= MAX_PER_HOUR:
            raise MobileError(429, RATE_LIMITED,
                              f"You can ask for {MAX_PER_HOUR} calls per hour. Please try again later.")
        request_id = repo.callback_insert(cur, patient_id, phone, preferred_time, note or None, now)
    _notify_front_desk(request_id, patient_id, preferred_time, note, conversation)
    return {"id": request_id, "patient_id": patient_id, "preferred_time": preferred_time, "status": "NEW"}


def _notify_front_desk(request_id: int, patient_id: int, preferred_time: str, note: Optional[str],
                       conversation: Callable[[], int]) -> None:
    """The request is saved already, so a failure here must not look like a failed request."""
    details = f"Preferred time: {TIMES[preferred_time]}" + (f"\nNote: {note}" if note else "")
    try:
        conversation_id = conversation()
        with db.transaction() as cur:
            repo.callback_notify(cur, request_id, conversation_id, patient_id, REASON, details)
    except Exception as error:
        logger.error("Call-back request %s is not in the dashboard: %s", request_id, type(error).__name__)
