"""GET /hospital/config - public branding, contact details and config for the app (contract #1)."""
from fastapi import APIRouter

from mobile_api.errors import MobileRoute
from mobile_api.schemas import HospitalConfigOut
from mobile_api.services import hospital_info
from mobile_api.services.hospital_info import env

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


@router.get("/hospital/config", response_model=HospitalConfigOut)
def hospital_config():
    return {
        "name": env("HOSPITAL_NAME", DEFAULT_NAME),
        "logo_url": env("HOSPITAL_LOGO_URL"),
        "primary_color": env("HOSPITAL_PRIMARY_COLOR", DEFAULT_PRIMARY_COLOR),
        **hospital_info.contact(),
        "languages": SUPPORTED_LANGUAGES,
    }
