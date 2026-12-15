"""Hospital-local time: env HOSPITAL_TIMEZONE, default Asia/Kolkata."""
import logging
import os
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

logger = logging.getLogger("mobile_api")

DEFAULT_TIMEZONE = "Asia/Kolkata"
_IST = timezone(timedelta(hours=5, minutes=30), "IST")


def hospital_zone():
    name = (os.getenv("HOSPITAL_TIMEZONE") or DEFAULT_TIMEZONE).strip()
    try:
        return ZoneInfo(name)
    except Exception:  # unknown name, or no tz database on this machine (Windows without tzdata)
        if name != DEFAULT_TIMEZONE:
            logger.error("HOSPITAL_TIMEZONE %r is not usable; using IST", name)
        return _IST


def now() -> datetime:
    return datetime.now(hospital_zone())


def today() -> date:
    return now().date()
