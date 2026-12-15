"""AI chat through the intent router (contract #20-21). Added in Prompt 9."""
from fastapi import APIRouter

from mobile_api.errors import MobileRoute

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Chat"])
