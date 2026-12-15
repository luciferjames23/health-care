"""Appointments: book, list, detail, cancel, reschedule (contract #15-19). Added in Prompt 8."""
from fastapi import APIRouter

from mobile_api.errors import MobileRoute

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Appointments"])
