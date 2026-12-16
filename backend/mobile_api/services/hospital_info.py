"""The hospital's contact details from the environment, for GET /hospital/config and the chat.

A value that is missing or not usable is None, so the app hides it. That includes the +91XXXXXXXXXX of
.env.example: a copied example must never become a number that somebody dials in an emergency.
"""
import os
import re
from typing import Any, Dict, List, Optional

NATIONAL_EMERGENCY_PHONE = "112"

_PHONE = re.compile(r"\+?[0-9][0-9 ()\-]{1,18}[0-9]")
_URL = re.compile(r"https://[^\s\"'<>]+")


def env(name: str, default: Optional[str] = None) -> Optional[str]:
    return (os.getenv(name) or "").strip() or default


def _matching(name: str, pattern: re.Pattern) -> Optional[str]:
    value = env(name)
    return value if value and pattern.fullmatch(value) else None


def emergency_phone() -> Optional[str]:
    return _matching("HOSPITAL_EMERGENCY_PHONE", _PHONE)


def support_phone() -> Optional[str]:
    """The front desk."""
    return _matching("HOSPITAL_SUPPORT_PHONE", _PHONE)


def _facilities() -> List[str]:
    return [part.strip() for part in (env("HOSPITAL_FACILITIES") or "").split(",") if part.strip()]


def contact() -> Dict[str, Any]:
    return {
        "emergency_phone": emergency_phone(),
        "support_phone": support_phone(),
        "address": env("HOSPITAL_ADDRESS"),
        "map_url": _matching("HOSPITAL_MAP_URL", _URL),
        "visiting_hours": env("HOSPITAL_VISITING_HOURS"),
        "opd_hours": env("HOSPITAL_OPD_HOURS"),
        "facilities": _facilities(),
    }
