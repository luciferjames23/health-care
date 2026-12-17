"""Settings of the signed-in account (contract #24-25)."""
from fastapi import APIRouter, Depends

from mobile_api.deps import get_current_account
from mobile_api.errors import MobileRoute
from mobile_api.schemas import AccountOut, AccountUpdateIn
from mobile_api.services import account_service

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Account"])


@router.get("/account", response_model=AccountOut)
def get_account(phone: str = Depends(get_current_account)):
    return account_service.get_account(phone)


@router.put("/account", response_model=AccountOut)
def update_account(body: AccountUpdateIn, phone: str = Depends(get_current_account)):
    return account_service.update_account(phone, body.language, body.notifications_enabled)
