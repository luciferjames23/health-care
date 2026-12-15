"""Push device tokens (contract #22-23)."""
from fastapi import APIRouter, Depends, Response

from mobile_api.deps import get_current_account
from mobile_api.errors import MobileRoute
from mobile_api.schemas import DeviceIn, PushToken
from mobile_api.services import device_service

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Devices"])


@router.post("/devices", status_code=204)
def register_device(body: DeviceIn, phone: str = Depends(get_current_account)):
    device_service.register(phone, body.token, body.platform, body.device_id)
    return Response(status_code=204)


@router.delete("/devices/{token}", status_code=204)
def remove_device(token: PushToken, phone: str = Depends(get_current_account)):
    device_service.revoke(phone, token)
    return Response(status_code=204)
