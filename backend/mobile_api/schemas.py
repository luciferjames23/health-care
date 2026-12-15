"""Pydantic models for the mobile API (docs/MOBILE_BUILD_PLAN.md)."""
import re
from datetime import date
from typing import Annotated, List, Literal, Optional

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, model_validator


class ErrorOut(BaseModel):
    error_code: str
    message: str


class LanguageOut(BaseModel):
    code: str
    name: str


class HospitalConfigOut(BaseModel):
    name: str
    logo_url: Optional[str] = None
    primary_color: str
    support_phone: Optional[str] = None
    languages: List[LanguageOut]


# ─── Auth (contract #2-5) ────────────────────────────────────────────────────

class OtpRequestIn(BaseModel):
    phone: str = Field(..., min_length=6, max_length=20)


class OtpRequestOut(BaseModel):
    expires_in: int
    resend_after: int


class OtpVerifyIn(BaseModel):
    phone: str = Field(..., min_length=6, max_length=20)
    otp: str = Field(..., pattern=r"^\d{6}$")
    device_id: str = Field(..., min_length=1, max_length=100)


class PatientSummaryOut(BaseModel):
    id: int
    patient_code: Optional[str] = None
    name: str
    relationship: str
    is_self: bool
    date_of_birth: Optional[str] = None
    gender: Optional[str] = None


class TokenPairOut(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int


class OtpVerifyOut(TokenPairOut):
    patients: List[PatientSummaryOut]


class RefreshTokenIn(BaseModel):
    refresh_token: str = Field(..., min_length=20, max_length=200)


# ─── Patients (contract #6-9) ────────────────────────────────────────────────

def _clean_name(value: str) -> str:
    value = " ".join(value.split())
    if value and not any(ch.isalpha() for ch in value):
        raise ValueError("must contain letters")
    return value


def _iso_date(value):
    # Only YYYY-MM-DD: pydantic would otherwise also accept timestamps and datetimes.
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("must be a date in YYYY-MM-DD format")
    return value


def _gender(value):
    return value.strip().capitalize() if isinstance(value, str) else value


def _email(value: str) -> Optional[str]:
    value = value.strip()
    if not value:
        return None
    if not re.fullmatch(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+", value):
        raise ValueError("must be a valid email address")
    return value


# Lengths match the patients table (names 50, email 100).
OptionalName = Annotated[str, Field(max_length=50), AfterValidator(_clean_name)]
RequiredName = Annotated[OptionalName, AfterValidator(lambda v: v or _raise("must not be empty"))]
IsoDate = Annotated[date, BeforeValidator(_iso_date)]
Gender = Annotated[Literal["Male", "Female", "Other"], BeforeValidator(_gender)]
Email = Annotated[str, Field(max_length=100), AfterValidator(_email)]


def _raise(message: str):
    raise ValueError(message)


class PatientDetailOut(PatientSummaryOut):
    first_name: str
    last_name: str
    email: Optional[str] = None


class PatientListOut(BaseModel):
    primary_patient_id: Optional[int] = None
    patients: List[PatientSummaryOut]


class PatientUpdateIn(BaseModel):
    """Only the fields that are sent are changed. Other fields (phone, status...) are ignored."""
    first_name: Optional[RequiredName] = None
    last_name: Optional[OptionalName] = None
    date_of_birth: Optional[IsoDate] = None
    gender: Optional[Gender] = None
    email: Optional[Email] = None

    @model_validator(mode="after")
    def _only_email_can_be_cleared(self):
        for name in self.model_fields_set - {"email"}:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class DependentCreateIn(BaseModel):
    first_name: RequiredName
    last_name: OptionalName = ""
    date_of_birth: IsoDate
    gender: Gender
    # SELF is the account's main patient, so a dependent can never be SELF.
    relationship: Literal["SPOUSE", "SON", "DAUGHTER", "FATHER", "MOTHER", "OTHER"]


# ─── Departments and doctors (contract #10-14) ───────────────────────────────

class DepartmentOut(BaseModel):
    id: int
    name: str


class DoctorCardOut(BaseModel):
    id: int
    name: str
    department: str
    specialization: Optional[str] = None
    experience_years: Optional[int] = None
    consultation_fee: Optional[float] = None


class DoctorDetailOut(DoctorCardOut):
    department_id: int
    qualification: Optional[str] = None


# ─── Appointments (contract #15-19) ──────────────────────────────────────────

MAX_ID = 2**31 - 1  # ids are PostgreSQL integers

Id = Annotated[int, Field(ge=1, le=MAX_ID)]
HourMinute = Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]


def _clean_text(value: str) -> str:
    return value.replace("\x00", "").strip()  # PostgreSQL text cannot hold NUL


FreeText = Annotated[str, Field(max_length=500), AfterValidator(_clean_text)]
RequiredText = Annotated[FreeText, AfterValidator(lambda v: v or _raise("must not be empty"))]


class AppointmentCreateIn(BaseModel):
    patient_id: Id
    doctor_id: Id
    date: IsoDate
    time: HourMinute
    reason: Optional[FreeText] = None
    idempotency_key: str = Field(..., pattern=r"^[A-Za-z0-9_.:-]{8,100}$")


class AppointmentCancelIn(BaseModel):
    reason: RequiredText


class AppointmentRescheduleIn(BaseModel):
    date: IsoDate
    time: HourMinute
    doctor_id: Optional[Id] = None
    reason: RequiredText


class AppointmentOut(BaseModel):
    booking_id: str
    patient_id: int
    patient_name: str
    doctor_id: Optional[int] = None
    doctor_name: Optional[str] = None
    department: Optional[str] = None
    date: Optional[str] = None
    time: Optional[str] = None
    status: Optional[str] = None
    reason: Optional[str] = None
    can_cancel: bool
    can_reschedule: bool


# ─── Chat (contract #20-21) ──────────────────────────────────────────────────

class ChatMessageIn(BaseModel):
    patient_id: Id
    text: Optional[Annotated[str, Field(max_length=1000), AfterValidator(_clean_text)]] = None
    quick_reply_id: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9_:.\-]{1,200}$")
    language: Literal["en", "ta", "hi", "te", "ml", "kn", "ur"] = "en"

    @model_validator(mode="after")
    def _has_content(self):
        if not self.text and not self.quick_reply_id:
            raise ValueError("text or quick_reply_id is required")
        return self


class QuickReplyOut(BaseModel):
    id: str
    title: str


class AttachmentOut(BaseModel):
    type: str
    url: str
    name: str


class ChatReplyBodyOut(BaseModel):
    text: str
    quick_replies: List[QuickReplyOut]
    attachments: List[AttachmentOut]


class ChatReplyOut(BaseModel):
    reply: ChatReplyBodyOut
    intent: str


class ChatHistoryItemOut(BaseModel):
    id: int
    role: str
    text: str
    created_at: Optional[str] = None


# ─── Devices (contract #22-23) ───────────────────────────────────────────────

# FCM, APNs and Expo token characters. Longer values would not fit the unique index on the column.
PushToken = Annotated[str, Field(min_length=20, max_length=1024, pattern=r"^[A-Za-z0-9_:.\-\[\]]+$")]


class DeviceIn(BaseModel):
    token: PushToken
    platform: Literal["android", "ios"]
    device_id: str = Field(..., pattern=r"^[^\x00]{1,100}$")
