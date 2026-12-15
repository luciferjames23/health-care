"""Access and refresh tokens for the mobile app.

Access token: the EXISTING HS256 JWT (api.auth_helper.encode_token), 30 minutes, so that
existing require_patient_auth routes accept it (role PATIENT + patient_id).
Refresh token: 48 random bytes, only its SHA-256 is stored, valid 30 days, rotated on every
refresh. Presenting an already-rotated/revoked refresh token revokes every refresh token of
that phone (stolen-token detection).
"""
import hashlib
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from api.auth_helper import decode_token, encode_token
from mobile_api.errors import NOT_REGISTERED, UNAUTHORIZED, MobileError
from mobile_api.services import db, patient_scope, repo

ACCESS_TTL_SECONDS = 30 * 60
REFRESH_TTL = timedelta(days=30)
TOKEN_TYPE = "mobile_access"
AUTH_METHOD = "mobile_otp"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def make_access_token(phone: str, primary_patient_id: int) -> str:
    issued = int(time.time())
    return encode_token({
        "token_type": TOKEN_TYPE,
        "auth_method": AUTH_METHOD,
        "role": "PATIENT",
        "phone": phone,
        "patient_id": int(primary_patient_id),
        # require_patient_auth needs a truthy user_id. Mobile accounts have no users row,
        # so this is a non-numeric marker that can never collide with a real users.id.
        "user_id": f"mobile:{int(primary_patient_id)}",
        "iat": issued,
        "exp": issued + ACCESS_TTL_SECONDS,
        "jti": secrets.token_hex(8),
    })


def read_access_token(token: str) -> Optional[Dict[str, Any]]:
    """Return the payload of a valid, unexpired MOBILE access token, else None.
    Staff / patient-portal tokens are rejected (no token_type or phone)."""
    payload = decode_token(token) if token else None
    if not payload or payload.get("token_type") != TOKEN_TYPE or not payload.get("phone"):
        return None
    return payload


def _issue_pair(cur, phone: str, primary_patient_id: int, device_id: Optional[str], now: datetime):
    refresh_token = secrets.token_urlsafe(48)
    new_id = repo.refresh_insert(
        cur, phone, hash_refresh_token(refresh_token), device_id, now + REFRESH_TTL, now
    )
    tokens = {
        "access_token": make_access_token(phone, primary_patient_id),
        "refresh_token": refresh_token,
        "expires_in": ACCESS_TTL_SECONDS,
    }
    return tokens, new_id


def issue_tokens(cur, phone: str, primary_patient_id: int, device_id: Optional[str]) -> Dict[str, Any]:
    tokens, _ = _issue_pair(cur, phone, primary_patient_id, device_id, _now())
    return tokens


def _unauthorized(message: str = "Please sign in again") -> MobileError:
    return MobileError(401, UNAUTHORIZED, message)


def refresh(refresh_token: str) -> Dict[str, Any]:
    now = _now()
    with db.transaction() as cur:
        row = repo.refresh_get_for_update(cur, hash_refresh_token(refresh_token or ""))
        if row is None:
            raise _unauthorized()
        phone = row["phone"]
        if row.get("revoked_at") is not None:
            # Reuse of a rotated/revoked token: assume theft, end every session of this phone.
            repo.refresh_revoke_all(cur, phone, now)
            raise _unauthorized()
        if row["expires_at"] <= now:
            repo.refresh_revoke(cur, row["id"], now)
            raise _unauthorized()

        account = patient_scope.load_account_patients(phone, cur=cur)
        if account.primary_id is None:
            repo.refresh_revoke_all(cur, phone, now)
            raise MobileError(404, NOT_REGISTERED, "This phone number is not registered with the hospital")

        tokens, new_id = _issue_pair(cur, phone, account.primary_id, row.get("device_id"), now)
        repo.refresh_rotate(cur, row["id"], new_id, now)
        return tokens


def logout(phone: str, refresh_token: str) -> None:
    """Revoke the given refresh token if it belongs to this phone. Idempotent."""
    now = _now()
    with db.transaction() as cur:
        row = repo.refresh_get_for_update(cur, hash_refresh_token(refresh_token or ""))
        if row is not None and row["phone"] == phone:
            repo.refresh_revoke(cur, row["id"], now)
