"""The HTTP client for the Expo push service. Knows nothing about appointments.

Never log a push token or the text of a message: both are in every request and response here.
"""
import logging
import os
import time
from typing import Any, Dict, List

import requests

logger = logging.getLogger("mobile_api")

SEND_URL = "https://exp.host/--/api/v2/push/send"
RECEIPTS_URL = "https://exp.host/--/api/v2/push/getReceipts"
SEND_BATCH = 100  # Expo's limit per request
RECEIPTS_BATCH = 1000  # Expo's limit per request
TIMEOUT_SECONDS = 5
ATTEMPTS = 3  # network errors only
DEVICE_NOT_REGISTERED = "DeviceNotRegistered"


class PushUnavailable(Exception):
    """The push service could not be reached, or refused the request."""


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _headers() -> Dict[str, str]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    access_token = (os.getenv("EXPO_ACCESS_TOKEN") or "").strip()  # only when push security is on in Expo
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    return headers


def _post(url: str, payload: Any) -> Any:
    """Retries network errors (no connection, timeout) only. An HTTP error answer is not retried."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = requests.post(url, json=payload, headers=_headers(), timeout=TIMEOUT_SECONDS)
        except (requests.ConnectionError, requests.Timeout) as error:
            if attempt == ATTEMPTS:
                logger.warning("Push service not reachable after %d attempts (%s)", ATTEMPTS, type(error).__name__)
                raise PushUnavailable() from None
            _sleep(0.5 * attempt)
            continue
        if response.status_code >= 400:
            logger.warning("Push service answered HTTP %d", response.status_code)
            raise PushUnavailable()
        try:
            return response.json()
        except ValueError:
            logger.warning("Push service answered something that is not JSON")
            raise PushUnavailable() from None
    raise PushUnavailable()  # not reached


def _chunks(items: List[Any], size: int):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def send(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Sends in batches of at most SEND_BATCH. Returns one ticket per message, in the same order.
    A batch that failed gets {"status": "error"} tickets without details."""
    tickets: List[Dict[str, Any]] = []
    for batch in _chunks(messages, SEND_BATCH):
        try:
            data = (_post(SEND_URL, batch) or {}).get("data")
        except PushUnavailable:
            data = None
        if not isinstance(data, list) or len(data) != len(batch):
            data = [{"status": "error"}] * len(batch)
        tickets.extend(t if isinstance(t, dict) else {"status": "error"} for t in data)
    return tickets


def receipts(ticket_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Receipt by ticket id. Tickets without a receipt yet are missing. Batches that failed are missing too."""
    found: Dict[str, Dict[str, Any]] = {}
    for batch in _chunks(ticket_ids, RECEIPTS_BATCH):
        try:
            data = (_post(RECEIPTS_URL, {"ids": batch}) or {}).get("data")
        except PushUnavailable:
            continue
        if isinstance(data, dict):
            found.update({k: v for k, v in data.items() if isinstance(v, dict)})
    return found


def is_device_not_registered(result: Dict[str, Any]) -> bool:
    """For a ticket or a receipt."""
    details = result.get("details") if result.get("status") == "error" else None
    return isinstance(details, dict) and details.get("error") == DEVICE_NOT_REGISTERED
