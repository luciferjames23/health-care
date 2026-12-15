"""Patients and dependents (contract #6-9). Added in Prompt 6."""
from fastapi import APIRouter

from mobile_api.errors import MobileRoute

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Patients"])
