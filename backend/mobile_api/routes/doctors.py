"""Departments, doctors, dates and slots (contract #10-14). Added in Prompt 7."""
from fastapi import APIRouter

from mobile_api.errors import MobileRoute

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Doctors"])
