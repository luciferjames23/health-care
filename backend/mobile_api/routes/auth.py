"""Auth: OTP request/verify, self-registration, refresh, logout (contract #2-5)."""
from typing import Union

from fastapi import APIRouter, Depends, Response

from mobile_api.deps import get_current_account, get_registration_token
from mobile_api.errors import MobileRoute
from mobile_api.schemas import (
    OtpRequestIn, OtpRequestOut, OtpVerifyIn, OtpVerifyNewUserOut, OtpVerifyOut, RefreshTokenIn,
    RegisterIn, RegisterOut, TokenPairOut,
)
from mobile_api.services import ip_rate_limit, otp_service, registration_service, token_service

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Auth"])


@router.post("/auth/otp/request", status_code=202, response_model=OtpRequestOut,
             dependencies=[Depends(ip_rate_limit.limit_otp_requests)])
def otp_request(body: OtpRequestIn):
    return otp_service.request_otp(body.phone)


@router.post("/auth/otp/verify", response_model=Union[OtpVerifyOut, OtpVerifyNewUserOut])
def otp_verify(body: OtpVerifyIn):
    return otp_service.verify_otp(body.phone, body.otp, body.device_id)


@router.post("/auth/register", response_model=RegisterOut,
             dependencies=[Depends(ip_rate_limit.limit_registrations)])
def register(body: RegisterIn, token: str = Depends(get_registration_token)):
    """Needs the registration token of /auth/otp/verify as bearer token. The phone number comes from it."""
    return registration_service.register(token, body.first_name, body.last_name, body.date_of_birth, body.gender)


@router.post("/auth/refresh", response_model=TokenPairOut)
def refresh(body: RefreshTokenIn):
    return token_service.refresh(body.refresh_token)


@router.post("/auth/logout", status_code=204)
def logout(body: RefreshTokenIn, phone: str = Depends(get_current_account)):
    token_service.logout(phone, body.refresh_token)
    return Response(status_code=204)
