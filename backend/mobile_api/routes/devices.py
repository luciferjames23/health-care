"""Push device tokens (contract #22-23). Added in Prompt 10."""
from fastapi import APIRouter

from mobile_api.errors import MobileRoute

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Devices"])
