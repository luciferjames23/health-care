"""Hospital-local time (IST). Fixed offset: India has no daylight saving, and this avoids
needing the tzdata package on Windows."""
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist() -> date:
    return now_ist().date()
