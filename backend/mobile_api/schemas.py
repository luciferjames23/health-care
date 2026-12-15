"""Pydantic models for the mobile API (docs/MOBILE_BUILD_PLAN.md)."""
from typing import List, Optional

from pydantic import BaseModel, Field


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
