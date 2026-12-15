"""GET /hospital/config - public branding/config for the app (contract #1)."""
import os

from fastapi import APIRouter

from mobile_api.errors import MobileRoute
from mobile_api.schemas import HospitalConfigOut

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Hospital"])

DEFAULT_NAME = "Hospital"
DEFAULT_PRIMARY_COLOR = "#0F766E"

# The 7 languages the WhatsApp agent supports (ENGLISH..URDU), as ISO 639-1 codes.
SUPPORTED_LANGUAGES = [
    {"code": "en", "name": "English"},
    {"code": "ta", "name": "Tamil"},
    {"code": "hi", "name": "Hindi"},
    {"code": "te", "name": "Telugu"},
    {"code": "ml", "name": "Malayalam"},
    {"code": "kn", "name": "Kannada"},
    {"code": "ur", "name": "Urdu"},
]


def _env(name: str, default=None):
    value = (os.getenv(name) or "").strip()
    return value or default


@router.get("/hospital/config", response_model=HospitalConfigOut)
def hospital_config():
    return {
        "name": _env("HOSPITAL_NAME", DEFAULT_NAME),
        "logo_url": _env("HOSPITAL_LOGO_URL"),
        "primary_color": _env("HOSPITAL_PRIMARY_COLOR", DEFAULT_PRIMARY_COLOR),
        "support_phone": _env("HOSPITAL_SUPPORT_PHONE"),
        "languages": SUPPORTED_LANGUAGES,
    }
