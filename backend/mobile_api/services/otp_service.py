"""Phone OTP for mobile login (contract #2 and #3).

- 6-digit code from `secrets`; only HMAC-SHA256(JWT secret, phone:code) is stored.
- Valid 5 minutes; 5 wrong attempts lock the code (OTP_LOCKED; request a new one).
- New request: at least 30 s after the previous one, at most 5 per phone per hour.
- Requesting a new code invalidates any earlier unused code of that phone.
- The OTP is never logged.
"""
import hashlib
import hmac
import inspect
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from api import auth_helper
from mobile_api.errors import (
    OTP_EXPIRED, OTP_INVALID, OTP_LOCKED, RATE_LIMITED, VALIDATION_ERROR,
    INTERNAL_ERROR, MobileError,
)
from mobile_api.services import db, patient_scope, registration_service, repo, token_service
from utils.phone_utils import is_valid_mobile, to_canonical_e164, to_meta_digits

logger = logging.getLogger("mobile_api.otp")

OTP_TTL_SECONDS = 300
RESEND_AFTER_SECONDS = 30
MAX_ATTEMPTS = 5
MAX_REQUESTS_PER_HOUR = 5
DEFAULT_TEMPLATE_NAME = "mobile_login_otp"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    return "***" + digits[-4:] if digits else "***"


def normalize_account_phone(raw: str) -> str:
    phone = to_canonical_e164(raw)
    if not phone:
        raise MobileError(422, VALIDATION_ERROR, "phone: enter a valid mobile number")
    return phone


def hash_code(phone: str, code: str) -> str:
    return hmac.new(
        auth_helper.SECRET_KEY.encode("utf-8"), f"{phone}:{code}".encode("utf-8"), hashlib.sha256
    ).hexdigest()


def dev_fixed_otp() -> Optional[str]:
    """DEV_FIXED_OTP (6 digits) for local testing. Ignored when ENVIRONMENT=production."""
    value = (os.getenv("DEV_FIXED_OTP") or "").strip()
    if not value:
        return None
    if (os.getenv("ENVIRONMENT") or "").strip().lower() == "production":
        logger.error("DEV_FIXED_OTP is set but ENVIRONMENT=production: ignored")
        return None
    if not re.fullmatch(r"\d{6}", value):
        logger.error("DEV_FIXED_OTP must be exactly 6 digits: ignored")
        return None
    return value


def generate_code() -> str:
    return f"{secrets.randbelow(10 ** 6):06d}"


# ─── Delivery ────────────────────────────────────────────────────────────────

def _otp_components(code: str):
    # Meta "authentication" template: code in the body + copy-code (URL) button.
    return [
        {"type": "body", "parameters": [{"type": "text", "text": code}]},
        {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": code}]},
    ]


def _whatsapp_client():
    import voice.whatsapp_client as whatsapp_client  # lazy: module prints/initialises on import
    return whatsapp_client


def deliver_otp(phone: str, code: str, fixed: bool) -> bool:
    """Send the code. Returns True when the user can be expected to receive it."""
    if fixed:
        logger.warning("OTP for %s is DEV_FIXED_OTP; nothing sent", mask_phone(phone))
        return True

    whatsapp_client = _whatsapp_client()
    if whatsapp_client.is_mock_mode():
        logger.info("OTP sent (mock) to %s", mask_phone(phone))
        return True

    send = whatsapp_client.send_template_message
    if "components" not in inspect.signature(send).parameters:
        # The existing sender cannot pass template parameters, so the code cannot be
        # delivered. Needs the optional `components` parameter (see the Prompt 5 notes).
        logger.error("OTP not sent: send_template_message has no `components` parameter")
        return False

    template = (os.getenv("MOBILE_OTP_TEMPLATE_NAME") or DEFAULT_TEMPLATE_NAME).strip()
    result = send(to_meta_digits(phone), template_name=template, language_code="en",
                  components=_otp_components(code))
    ok = bool(result and result.get("success"))
    if not ok:
        logger.error("OTP WhatsApp send failed for %s", mask_phone(phone))
    return ok


# ─── Request / verify ────────────────────────────────────────────────────────

def request_otp(raw_phone: str) -> Dict[str, Any]:
    phone = normalize_account_phone(raw_phone)
    fixed = dev_fixed_otp()
    code = fixed or generate_code()
    now = _now()

    with db.transaction() as cur:
        if patient_scope.load_account_patients(phone, cur=cur).primary_id is None:
            if not registration_service.enabled():
                raise registration_service.not_registered()
            if not is_valid_mobile(phone):
                raise MobileError(422, VALIDATION_ERROR, "phone: enter a valid mobile number")

        repo.lock_phone(cur, phone)
        latest = repo.otp_latest(cur, phone)
        if latest is not None:
            wait = RESEND_AFTER_SECONDS - (now - latest["created_at"]).total_seconds()
            if wait > 0:
                raise MobileError(429, RATE_LIMITED, f"Please wait {int(wait) + 1} seconds before requesting a new code")
        if repo.otp_count_since(cur, phone, now - timedelta(hours=1)) >= MAX_REQUESTS_PER_HOUR:
            raise MobileError(429, RATE_LIMITED, "Too many codes requested. Please try again later.")

        repo.otp_invalidate_active(cur, phone, now)
        otp_id = repo.otp_insert(cur, phone, hash_code(phone, code), now + timedelta(seconds=OTP_TTL_SECONDS), now)

    # Send after commit so a slow WhatsApp call never holds the row lock.
    if not deliver_otp(phone, code, fixed is not None):
        with db.transaction() as cur:
            repo.otp_delete(cur, otp_id)  # do not count an undelivered code against the limits
        raise MobileError(503, INTERNAL_ERROR, "Could not send the code right now. Please try again.")

    return {"expires_in": OTP_TTL_SECONDS, "resend_after": RESEND_AFTER_SECONDS}


def verify_otp(raw_phone: str, code: str, device_id: Optional[str]) -> Dict[str, Any]:
    phone = normalize_account_phone(raw_phone)
    now = _now()
    with db.transaction() as cur:
        repo.lock_phone(cur, phone)
        row = repo.otp_latest(cur, phone)
        if row is None:
            raise MobileError(400, OTP_INVALID, "Incorrect code. Please request a new one.")
        if row.get("consumed_at") is not None or row["expires_at"] <= now:
            raise MobileError(400, OTP_EXPIRED, "This code has expired. Please request a new one.")
        attempts = int(row.get("attempts") or 0)
        if attempts >= MAX_ATTEMPTS:
            raise MobileError(429, OTP_LOCKED, "Too many wrong attempts. Please request a new code.")

        if not hmac.compare_digest(hash_code(phone, code or ""), row["code_hash"]):
            attempts += 1
            repo.otp_set_attempts(cur, row["id"], attempts)  # committed: MobileError commits
            if attempts >= MAX_ATTEMPTS:
                raise MobileError(429, OTP_LOCKED, "Too many wrong attempts. Please request a new code.")
            raise MobileError(400, OTP_INVALID, f"Incorrect code. {MAX_ATTEMPTS - attempts} attempts left.")

        repo.otp_consume(cur, row["id"], now)
        account = patient_scope.load_account_patients(phone, cur=cur)
        if account.primary_id is None:
            if not registration_service.enabled():
                raise registration_service.not_registered()
            return registration_service.issue_token(cur, phone, device_id)

        tokens = token_service.issue_tokens(cur, phone, account.primary_id, device_id)
        return {**tokens, "patients": account.summaries()}
