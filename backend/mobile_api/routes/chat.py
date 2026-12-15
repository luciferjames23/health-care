"""AI chat through the WhatsApp agent (contract #20-21)."""
from typing import List

from fastapi import APIRouter, Depends, Query

from mobile_api.deps import get_current_account
from mobile_api.errors import MobileRoute
from mobile_api.schemas import MAX_ID, ChatHistoryItemOut, ChatMessageIn, ChatReplyOut
from mobile_api.services import chat_adapter

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Chat"])


@router.post("/chat/messages", response_model=ChatReplyOut)
def send_message(body: ChatMessageIn, phone: str = Depends(get_current_account)):
    return chat_adapter.send_message(phone, body.patient_id, body.text, body.quick_reply_id, body.language)


@router.get("/chat/history", response_model=List[ChatHistoryItemOut])
def history(patient_id: int = Query(..., ge=1, le=MAX_ID), limit: int = Query(50, ge=1, le=200),
            phone: str = Depends(get_current_account)):
    return chat_adapter.history(phone, patient_id, limit)
