"""AI chat through the WhatsApp agent (contract #20-21)."""
from typing import List

from fastapi import APIRouter, Depends, Path, Query, Response

from mobile_api.deps import get_current_account
from mobile_api.errors import MobileRoute
from mobile_api.schemas import MAX_ID, ChatHistoryItemOut, ChatMessageIn, ChatReplyOut
from mobile_api.services import chat_adapter, chat_files

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Chat"])


@router.post("/chat/messages", response_model=ChatReplyOut, response_model_exclude_none=True)
def send_message(body: ChatMessageIn, phone: str = Depends(get_current_account)):
    if body.action:
        return chat_adapter.tap_card(phone, body.patient_id, body.action, body.language)
    return chat_adapter.send_message(phone, body.patient_id, body.text, body.quick_reply_id, body.language)


@router.get("/chat/history", response_model=List[ChatHistoryItemOut], response_model_exclude_unset=True)
def history(patient_id: int = Query(..., ge=1, le=MAX_ID), limit: int = Query(50, ge=1, le=200),
            phone: str = Depends(get_current_account)):
    return chat_adapter.history(phone, patient_id, limit)


@router.get("/chat/files/{token}", response_class=Response)
def file(token: str = Path(..., max_length=500), phone: str = Depends(get_current_account)):
    content, media_type, name = chat_files.read(phone, token)
    return Response(content, media_type=media_type, headers={
        "Content-Disposition": f'inline; filename="{name}"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })
