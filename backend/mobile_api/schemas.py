"""Pydantic models for the mobile API (docs/MOBILE_BUILD_PLAN.md)."""
import re
import unicodedata
from datetime import date
from typing import Annotated, List, Literal, Optional, Union

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, model_validator


class ErrorOut(BaseModel):
    error_code: str
    message: str


LanguageCode = Literal["en", "ta", "hi", "te", "ml", "kn", "ur"]


class LanguageOut(BaseModel):
    code: str
    name: str


class HospitalConfigOut(BaseModel):
    name: str
    logo_url: Optional[str] = None
    primary_color: str
    # The app hides what is null or empty.
    support_phone: Optional[str] = None  # the front desk
    emergency_phone: Optional[str] = None
    address: Optional[str] = None
    map_url: Optional[str] = None
    visiting_hours: Optional[str] = None
    opd_hours: Optional[str] = None
    facilities: List[str] = []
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


class OtpVerifyNewUserOut(BaseModel):
    """The code was right, but the number has no patient yet: see POST /auth/register."""
    is_new_user: Literal[True]
    registration_token: str
    expires_in: int


class RefreshTokenIn(BaseModel):
    refresh_token: str = Field(..., min_length=20, max_length=200)


# ─── Account (contract #24-25) ───────────────────────────────────────────────

class AccountOut(BaseModel):
    phone_last4: str  # the full number never leaves the server
    language: LanguageCode
    can_edit_self: bool  # ALLOW_SELF_IDENTITY_EDIT
    notifications_enabled: bool  # appointment push notifications; default true


class AccountUpdateIn(BaseModel):
    """Only the settings that are sent are changed. At least one is needed."""
    language: Optional[LanguageCode] = None
    notifications_enabled: Optional[StrictBool] = None

    @model_validator(mode="after")
    def _something_and_no_nulls(self):
        if not self.model_fields_set:
            raise ValueError("send language or notifications_enabled")
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


# ─── Patients (contract #6-9) ────────────────────────────────────────────────

def _clean_name(value: str) -> str:
    value = " ".join(value.split())
    if "\x00" in value:  # PostgreSQL text cannot hold NUL
        raise ValueError("has a character that is not allowed")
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
    if not re.fullmatch(r"[^@\s\x00]+@[^@\s.\x00]+(\.[^@\s.\x00]+)+", value):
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


def _only_letters(value: str) -> str:
    # Letters and vowel signs of every script, and what is written inside names.
    if not all(unicodedata.category(ch)[0] in "LM" or ch in " .'’-" for ch in value):
        raise ValueError("can only have letters")
    return value


RegistrationName = Annotated[str, Field(max_length=60), AfterValidator(_clean_name), AfterValidator(_only_letters)]


class RegisterIn(BaseModel):
    """Anything else that is sent, such as a phone number, is ignored."""
    first_name: Annotated[RegistrationName, AfterValidator(lambda v: v or _raise("must not be empty"))]
    last_name: RegistrationName = ""
    date_of_birth: IsoDate
    gender: Gender


class RegisterOut(OtpVerifyOut):
    patient: PatientSummaryOut  # the one that was registered, or was there already


class PatientDetailOut(PatientSummaryOut):
    first_name: str
    last_name: str
    email: Optional[str] = None


class PatientOpenOut(PatientDetailOut):
    has_coming_appointment: bool  # today or later


class PatientListOut(BaseModel):
    primary_patient_id: Optional[int] = None
    patients: List[PatientSummaryOut]


# SELF is the account's main patient, so a dependent can never be SELF.
DependentRelationship = Literal["SPOUSE", "CHILD", "SON", "DAUGHTER", "PARENT", "FATHER", "MOTHER", "OTHER"]


class PatientUpdateIn(BaseModel):
    """Only the fields that are sent are changed. Other fields (phone, status...) are ignored."""
    first_name: Optional[RequiredName] = None
    last_name: Optional[OptionalName] = None
    date_of_birth: Optional[IsoDate] = None
    gender: Optional[Gender] = None
    email: Optional[Email] = None
    relationship: Optional[DependentRelationship] = None

    @model_validator(mode="after")
    def _only_email_can_be_cleared(self):
        for name in self.model_fields_set - {"email"}:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class SelfUpdateIn(BaseModel):
    """The account's own patient. Anything else that is sent (patient code, phone...) is refused."""
    model_config = ConfigDict(extra="forbid")

    first_name: Optional[RequiredName] = None
    last_name: Optional[OptionalName] = None
    date_of_birth: Optional[IsoDate] = None
    gender: Optional[Gender] = None

    @model_validator(mode="after")
    def _no_nulls(self):
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class DependentCreateIn(BaseModel):
    first_name: RequiredName
    last_name: OptionalName = ""
    date_of_birth: IsoDate
    gender: Gender
    relationship: DependentRelationship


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


# ─── Call-back requests (contract #27) ───────────────────────────────────────

CallbackTime = Literal["NOW", "MORNING", "AFTERNOON", "EVENING"]


class CallbackCreateIn(BaseModel):
    patient_id: Id
    preferred_time: CallbackTime
    note: Optional[Annotated[str, Field(max_length=200), AfterValidator(_clean_text)]] = None


class CallbackOut(BaseModel):
    id: int
    patient_id: int
    preferred_time: CallbackTime
    status: str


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

class ChatTapPayloadIn(BaseModel):
    """What was chosen on a card. Each action uses only some of these."""
    model_config = ConfigDict(extra="forbid")

    department_id: Optional[Id] = None
    doctor_id: Optional[Id] = None
    date: Optional[IsoDate] = None
    time: Optional[HourMinute] = None
    booking_id: Optional[str] = Field(None, min_length=1, max_length=50)
    reason: Optional[FreeText] = None


class ChatTapIn(BaseModel):
    """A tap on a card. `flow_id` and `version` are those of the card, so an old card can be recognised."""
    type: str = Field(..., pattern=r"^[a-z_]{1,40}$")
    flow_id: Optional[Id] = None
    version: Optional[Id] = None
    payload: ChatTapPayloadIn = Field(default_factory=ChatTapPayloadIn)


class ChatMessageIn(BaseModel):
    patient_id: Id
    text: Optional[Annotated[str, Field(max_length=1000), AfterValidator(_clean_text)]] = None
    quick_reply_id: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9_:.\-]{1,200}$")
    action: Optional[ChatTapIn] = None
    language: LanguageCode = "en"

    @model_validator(mode="after")
    def _has_content(self):
        if self.action and (self.text or self.quick_reply_id):
            raise ValueError("action cannot be combined with text or quick_reply_id")
        if not self.action and not self.text and not self.quick_reply_id:
            raise ValueError("text, quick_reply_id or action is required")
        return self


class QuickReplyOut(BaseModel):
    id: str
    title: str


class AttachmentOut(BaseModel):
    type: str  # media type
    url: str  # relative to the API base URL; needs the access token and expires after 15 minutes
    name: str


class _CardOut(BaseModel):
    """`flow_id` and `version` are sent back with a tap on the card."""
    flow_id: Optional[int] = None
    version: Optional[int] = None


class CardButtonOut(BaseModel):
    """A button on a card. `type` is the action that a tap sends."""
    type: str
    title: str


class CardDoctorOut(BaseModel):
    id: int
    name: str
    specialization: Optional[str] = None
    qualification: Optional[str] = None
    experience_years: Optional[int] = None
    consultation_fee: Optional[float] = None
    next_date: Optional[str] = None


class DoctorListCardOut(_CardOut):
    type: Literal["doctor_list"]
    department_id: Optional[int] = None
    department: Optional[str] = None
    doctors: List[CardDoctorOut]


class SlotPickerCardOut(_CardOut):
    type: Literal["slot_picker"]
    mode: Literal["book", "reschedule"]
    doctor_id: int
    doctor_name: str
    booking_id: Optional[str] = None
    dates: List[str]
    selected_date: Optional[str] = None
    slots: List[str] = []


class ConfirmBookingCardOut(_CardOut):
    type: Literal["confirm_booking"]
    mode: Literal["book", "reschedule"]
    patient_name: str
    patient_relationship: Optional[str] = None
    doctor_name: str
    department: Optional[str] = None
    date: str
    time: str
    # Only for a change: what it is now, next to the new details.
    old_date: Optional[str] = None
    old_time: Optional[str] = None
    old_doctor_name: Optional[str] = None
    old_department: Optional[str] = None
    old_label: Optional[str] = None
    new_label: Optional[str] = None
    reason: Optional[str] = None
    insurance: Optional[str] = None
    consultation_fee: Optional[float] = None
    buttons: List[CardButtonOut]


class BookingConfirmedCardOut(_CardOut):
    type: Literal["booking_confirmed"]
    title: Optional[str] = None  # when an appointment was changed, not booked
    booking_id: str
    patient_name: str
    patient_relationship: Optional[str] = None
    doctor_name: str
    department: Optional[str] = None
    date: str
    time: str
    reason: Optional[str] = None
    insurance: Optional[str] = None


class CardAppointmentOut(BaseModel):
    booking_id: str
    patient_name: Optional[str] = None  # only when the account has more than one patient
    doctor_name: Optional[str] = None
    department: Optional[str] = None
    date: Optional[str] = None
    time: Optional[str] = None
    status: Optional[str] = None
    status_label: Optional[str] = None  # in the chat's language


class AppointmentRowOut(CardAppointmentOut):
    buttons: List[CardButtonOut] = []


class AppointmentColumnsOut(BaseModel):
    """The names of the columns, in the chat's language."""
    when: str
    doctor: str
    department: str
    status: str
    booking_id: str


class AppointmentTableCardOut(_CardOut):
    """The appointments of one patient. A tap on a button of a row sends its booking_id."""
    type: Literal["appointment_table"]
    title: str
    patient_name: Optional[str] = None
    columns: AppointmentColumnsOut
    appointments: List[AppointmentRowOut]


class AppointmentActionsCardOut(_CardOut):
    type: Literal["appointment_actions"]
    appointment: CardAppointmentOut
    buttons: List[CardButtonOut]


class FileCardOut(_CardOut):
    type: Literal["file"]
    kind: str
    name: str
    media_type: str
    url: str  # like AttachmentOut.url
    expires_at: Optional[str] = None
    date: Optional[str] = None
    note: Optional[str] = None


class RecordItemOut(BaseModel):
    label: str
    value: Optional[str] = None
    date: Optional[str] = None


class RecordSummaryCardOut(_CardOut):
    type: Literal["record_summary"]
    section: str
    title: str
    items: List[RecordItemOut]
    note: Optional[str] = None


class ContactRowOut(BaseModel):
    label: str
    value: str


class ContactLinkOut(BaseModel):
    """Done by the app itself: opens the dialler, the map or the Help screen."""
    kind: Literal["call", "map", "help"]
    title: str
    target: Optional[str] = None  # the number or the URL


class ContactCardOut(_CardOut):
    """Hospital information, the front desk, or the emergency number."""
    type: Literal["contact"]
    title: str
    emergency: bool = False
    rows: List[ContactRowOut] = []
    links: List[ContactLinkOut] = []


class _BillingCardOut(_CardOut):
    """Only `type` and `row_count` are kept for the history. Amounts are texts such as "₹1,250.00"."""
    row_count: int
    title: Optional[str] = None
    patient_name: Optional[str] = None


class BillColumnsOut(BaseModel):
    """The names of the columns, in the chat's language. Like this in the cards below."""
    date: str
    bill_no: str
    description: str
    amount: str
    status: str


class BillRowOut(BaseModel):
    date: Optional[str] = None
    bill_no: str
    description: str
    amount: str
    status: Literal["PAID", "PARTLY_PAID", "UNPAID"]
    status_label: str


class BillTableCardOut(_BillingCardOut):
    type: Literal["bill_table"]
    columns: Optional[BillColumnsOut] = None
    bills: List[BillRowOut] = []


class BalanceColumnsOut(BaseModel):
    total_due: str
    unpaid_bills: str
    oldest_unpaid: str


class BalanceSummaryCardOut(_BillingCardOut):
    type: Literal["balance_summary"]
    columns: Optional[BalanceColumnsOut] = None
    total_due: Optional[str] = None
    unpaid_bills: Optional[int] = None
    oldest_unpaid: Optional[str] = None


class PaymentColumnsOut(BaseModel):
    date: str
    method: str
    amount: str
    reference: str


class PaymentRowOut(BaseModel):
    date: Optional[str] = None
    method: str
    amount: str
    reference: Optional[str] = None  # the last 4 characters
    note: Optional[str] = None  # that it was refunded


class PaymentTableCardOut(_BillingCardOut):
    type: Literal["payment_table"]
    columns: Optional[PaymentColumnsOut] = None
    payments: List[PaymentRowOut] = []


class InsuranceColumnsOut(BaseModel):
    provider: str
    policy_no: str
    status: str


class PolicyRowOut(BaseModel):
    provider: str
    policy_no: Optional[str] = None  # the last 4 characters
    status: str
    status_label: str


class VisitInsuranceOut(BaseModel):
    date: Optional[str] = None
    status_label: str


class InsuranceStatusCardOut(_BillingCardOut):
    type: Literal["insurance_status"]
    columns: Optional[InsuranceColumnsOut] = None
    policies: List[PolicyRowOut] = []
    visits_title: Optional[str] = None
    visits: List[VisitInsuranceOut] = []


ChatCardOut = Annotated[
    Union[DoctorListCardOut, SlotPickerCardOut, ConfirmBookingCardOut, BookingConfirmedCardOut,
          AppointmentTableCardOut, AppointmentActionsCardOut, FileCardOut, RecordSummaryCardOut, ContactCardOut,
          BillTableCardOut, BalanceSummaryCardOut, PaymentTableCardOut, InsuranceStatusCardOut],
    Field(discriminator="type"),
]


class ChatReplyBodyOut(BaseModel):
    text: str  # plain text, without formatting marks
    quick_replies: List[QuickReplyOut]
    cards: List[ChatCardOut] = []
    attachments: List[AttachmentOut]


class ChatReplyOut(BaseModel):
    reply: ChatReplyBodyOut
    intent: str


class ChatHistoryItemOut(BaseModel):
    id: int
    role: str
    text: str
    created_at: Optional[str] = None
    cards: List[ChatCardOut] = []


# ─── Devices (contract #22-23) ───────────────────────────────────────────────

# FCM, APNs and Expo token characters. Longer values would not fit the unique index on the column.
PushToken = Annotated[str, Field(min_length=20, max_length=1024, pattern=r"^[A-Za-z0-9_:.\-\[\]]+$")]


class DeviceIn(BaseModel):
    token: PushToken
    platform: Literal["android", "ios"]
    device_id: str = Field(..., pattern=r"^[^\x00]{1,100}$")
