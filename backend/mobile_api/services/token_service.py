"""Access and refresh tokens for the mobile app.

Access token: the EXISTING HS256 JWT (api.auth_helper.encode_token), 30 minutes, so that
existing require_patient_auth routes accept it (role PATIENT + patient_id).
Refresh token: 48 random bytes, only its SHA-256 is stored, valid 30 days, rotated on every
refresh. Presenting an already-rotated/revoked refresh token revokes every refresh token of
that phone (stolen-token detection).
"""
import hashlib
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from api.auth_helper import decode_token, encode_token
from mobile_api.errors import NOT_REGISTERED, UNAUTHORIZED, MobileError
from mobile_api.services import db, patient_scope, repo

ACCESS_TTL_SECONDS = 30 * 60
REFRESH_TTL = timedelta(days=30)
REFRESH_GRACE_WINDOW = timedelta(seconds=30)
TOKEN_TYPE = "mobile_access"
AUTH_METHOD = "mobile_otp"

_grace_lock = threading.Lock()
_grace_cache: Dict[Tuple[int, str], Tuple[datetime, int, Dict[str, Any]]] = {}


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


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _cache_grace(old_id: int, old_hash: str, new_id: int, tokens: Dict[str, Any], now: datetime) -> None:
    cutoff = now - REFRESH_GRACE_WINDOW
    with _grace_lock:
        expired = [k for k, (ts, _, _) in _grace_cache.items() if ts < cutoff]
        for k in expired:
            _grace_cache.pop(k, None)
        _grace_cache[(old_id, old_hash)] = (now, new_id, dict(tokens))


def _pop_or_get_grace(old_id: int, old_hash: str, replaced_by: int, now: datetime) -> Optional[Dict[str, Any]]:
    with _grace_lock:
        entry = _grace_cache.get((old_id, old_hash))
        if entry is None:
            return None
        ts, new_id, tokens = entry
        if new_id != replaced_by or now - ts > REFRESH_GRACE_WINDOW:
            _grace_cache.pop((old_id, old_hash), None)
            return None
        return dict(tokens)


def refresh(refresh_token: str) -> Dict[str, Any]:
    now = _now()
    token_hash = hash_refresh_token(refresh_token or "")
    with db.transaction() as cur:
        row = repo.refresh_get_for_update(cur, token_hash)
        if row is None:
            raise _unauthorized()
        phone = row["phone"]
        revoked_at = row.get("revoked_at")
        if revoked_at is not None:
            replaced_by = row.get("replaced_by")
            if replaced_by is not None and (now - _utc(revoked_at)) <= REFRESH_GRACE_WINDOW:
                cached = _pop_or_get_grace(row["id"], token_hash, replaced_by, now)
                if cached is not None:
                    return cached
                raise MobileError(409, "TOKEN_ROTATED", "Session was just refreshed; please retry")
            # Reuse of a rotated/revoked token outside the grace window: assume theft, end every session of this phone.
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
        _cache_grace(row["id"], token_hash, new_id, tokens, now)
        return tokens


def logout(phone: str, refresh_token: str) -> None:
    """Revoke the given refresh token if it belongs to this phone. Idempotent."""
    now = _now()
    with db.transaction() as cur:
        row = repo.refresh_get_for_update(cur, hash_refresh_token(refresh_token or ""))
        if row is not None and row["phone"] == phone:
            repo.refresh_revoke(cur, row["id"], now)
