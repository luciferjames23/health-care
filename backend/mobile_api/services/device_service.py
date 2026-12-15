"""Push device tokens: which phones may receive notifications for an account. Sends nothing."""
from datetime import datetime, timezone

from mobile_api.errors import NOT_FOUND, MobileError
from mobile_api.services import db, repo


def _now() -> datetime:
    return datetime.now(timezone.utc)


def register(phone: str, token: str, platform: str, device_id: str) -> None:
    with db.transaction() as cur:
        repo.device_upsert(cur, phone, token, platform, device_id, _now())


def revoke(phone: str, token: str) -> None:
    with db.transaction() as cur:
        if not repo.device_revoke(cur, phone, token, _now()):
            # Same answer for an unknown token and another account's token.
            raise MobileError(404, NOT_FOUND, "Device not found")
