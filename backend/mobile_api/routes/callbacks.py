"""Ask the front desk to call back (contract #27)."""
from fastapi import APIRouter, Depends

from mobile_api.deps import get_current_account
from mobile_api.errors import MobileRoute
from mobile_api.schemas import CallbackCreateIn, CallbackOut
from mobile_api.services import callback_service, chat_adapter

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Help"])


@router.post("/callbacks", status_code=201, response_model=CallbackOut)
def request_callback(body: CallbackCreateIn, phone: str = Depends(get_current_account)):
    return callback_service.create(phone, body.patient_id, body.preferred_time, body.note,
                                   lambda: chat_adapter.conversation_id(phone, body.patient_id))
