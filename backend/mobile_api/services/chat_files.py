"""Files in chat answers: discharge summaries (PDF) and X-ray images (PNG).

The agent writes files to disk and returns their path. The app never gets that path, only a link that
is valid for a few minutes and for one account. Opening it needs the link AND the account's access
token, and the file is then made again for the patient in the link, so ownership and the approval of a
discharge summary are checked at that moment.

The link has its own signature format on purpose. It can end up in access logs, and a JWT from
api.auth_helper without a role would be accepted by staff routes that only check the signature.
"""
import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from api import auth_helper
from mobile_api.errors import NOT_FOUND, MobileError
from mobile_api.services import patient_scope

LINK_SECONDS = 15 * 60

# kind -> (file name written by the agent, media type, name shown to the user)
_KINDS = {
    "discharge": (re.compile(r"discharge_summary_DS-(\d{1,9})\.pdf"), "application/pdf", "Discharge_Summary_DS-{:04d}.pdf"),
    "xray": (re.compile(r"xray_scan_(\d{1,9})\.png"), "image/png", "XRay_{:04d}.png"),
}


def _signature(payload: str) -> str:
    key = auth_helper.SECRET_KEY.encode("utf-8")
    return hmac.new(key, f"mobile_chat_file:{payload}".encode("utf-8"), hashlib.sha256).hexdigest()


def _make_link(phone: str, patient_id: int, kind: str, file_id: int) -> str:
    data = json.dumps([phone, patient_id, kind, file_id, int(time.time()) + LINK_SECONDS])
    payload = auth_helper.base64url_encode(data.encode("utf-8"))
    return f"{payload}.{_signature(payload)}"


def _read_link(token: str) -> Optional[List[Any]]:
    payload, _, signature = token.partition(".")
    if not hmac.compare_digest(signature.encode("utf-8"), _signature(payload).encode("utf-8")):
        return None
    return json.loads(auth_helper.base64url_decode(payload))


def attachments(phone: str, patient_id: int, answer: Dict[str, Any]) -> List[Dict[str, str]]:
    """The agent's files as links, relative to the API base URL. Files of an unknown kind are left out."""
    found = []
    for field in ("media_document", "media_image"):
        media = answer.get(field)
        name = re.split(r"[\\/]", str(media.get("path") or ""))[-1] if isinstance(media, dict) else ""
        for kind, (pattern, media_type, title) in _KINDS.items():
            match = pattern.fullmatch(name)
            if match:
                file_id = int(match.group(1))
                found.append({"type": media_type, "name": title.format(file_id),
                              "url": f"/chat/files/{_make_link(phone, patient_id, kind, file_id)}"})
    return found


def card(phone: str, patient_id: int, kind: str, file_id: int, day: Optional[str]) -> Dict[str, Any]:
    """A card that opens the file. The caller has checked that the file belongs to the patient."""
    _, media_type, title = _KINDS[kind]
    expires = datetime.fromtimestamp(int(time.time()) + LINK_SECONDS, timezone.utc)
    return {"type": "file", "kind": kind, "name": title.format(file_id), "media_type": media_type, "date": day,
            "url": f"/chat/files/{_make_link(phone, patient_id, kind, file_id)}", "expires_at": expires.isoformat()}


def _patient_files():
    import services.patient_360_service as patient_360_service
    return patient_360_service


def _content(kind: str, file_id: int, patient_id: int) -> Optional[bytes]:
    files = _patient_files()
    if kind == "xray":
        return files.get_xray_image_bytes(file_id, patient_id)
    summary = files.get_discharge_summary_details(file_id, patient_id)
    if not summary or not summary.get("is_approved"):
        return None
    path = files.generate_discharge_summary_pdf(file_id, patient_id)
    return Path(path).read_bytes() if path and Path(path).is_file() else None


def read(phone: str, token: str) -> Tuple[bytes, str, str]:
    """(content, media type, file name)."""
    link = _read_link(token)
    if link is None or link[0] != phone or link[4] < time.time():
        raise MobileError(404, NOT_FOUND, "This file link has expired. Please ask for the file again.")
    _, patient_id, kind, file_id, _ = link
    patient_scope.assert_patient_access(phone, patient_id)
    content = _content(kind, file_id, patient_id)
    if not content:
        raise MobileError(404, NOT_FOUND, "This file is not available. Please ask the hospital reception.")
    _, media_type, title = _KINDS[kind]
    return content, media_type, title.format(file_id)
