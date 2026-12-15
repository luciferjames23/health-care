"""Auth: OTP request/verify, refresh, logout (contract #2-5)."""
from fastapi import APIRouter, Depends, Response

from mobile_api.deps import get_current_account
from mobile_api.errors import MobileRoute
from mobile_api.schemas import (
    OtpRequestIn, OtpRequestOut, OtpVerifyIn, OtpVerifyOut, RefreshTokenIn, TokenPairOut,
)
from mobile_api.services import ip_rate_limit, otp_service, token_service

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Auth"])


@router.post("/auth/otp/request", status_code=202, response_model=OtpRequestOut,
             dependencies=[Depends(ip_rate_limit.limit_otp_requests)])
def otp_request(body: OtpRequestIn):
    return otp_service.request_otp(body.phone)


@router.post("/auth/otp/verify", response_model=OtpVerifyOut)
def otp_verify(body: OtpVerifyIn):
    return otp_service.verify_otp(body.phone, body.otp, body.device_id)


@router.post("/auth/refresh", response_model=TokenPairOut)
def refresh(body: RefreshTokenIn):
    return token_service.refresh(body.refresh_token)


@router.post("/auth/logout", status_code=204)
def logout(body: RefreshTokenIn, phone: str = Depends(get_current_account)):
    token_service.logout(phone, body.refresh_token)
    return Response(status_code=204)
