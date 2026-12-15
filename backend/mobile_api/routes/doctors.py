"""Departments, doctors, dates and slots (contract #10-14)."""
from typing import List, Optional

from fastapi import APIRouter, Depends, Path, Query

from mobile_api.deps import get_current_account
from mobile_api.errors import MobileRoute
from mobile_api.schemas import DepartmentOut, DoctorCardOut, DoctorDetailOut, IsoDate
from mobile_api.services import doctor_service

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Doctors"],
                   dependencies=[Depends(get_current_account)])

MAX_ID = 2**31 - 1  # ids are PostgreSQL integers


@router.get("/departments", response_model=List[DepartmentOut])
def list_departments():
    return doctor_service.list_departments()


@router.get("/doctors", response_model=List[DoctorCardOut])
def list_doctors(department_id: Optional[int] = Query(None, ge=1, le=MAX_ID),
                 q: Optional[str] = Query(None, max_length=100)):
    return doctor_service.list_doctors(department_id, q)


@router.get("/doctors/{doctor_id}", response_model=DoctorDetailOut)
def get_doctor(doctor_id: int = Path(..., ge=1, le=MAX_ID)):
    return doctor_service.get_doctor(doctor_id)


@router.get("/doctors/{doctor_id}/available-dates", response_model=List[str])
def available_dates(doctor_id: int = Path(..., ge=1, le=MAX_ID),
                    from_date: Optional[IsoDate] = Query(None, alias="from"),
                    days: int = Query(14, ge=1, le=doctor_service.MAX_DAYS)):
    return doctor_service.get_available_dates(doctor_id, from_date, days)


@router.get("/doctors/{doctor_id}/slots", response_model=List[str])
def slots(doctor_id: int = Path(..., ge=1, le=MAX_ID), day: IsoDate = Query(..., alias="date")):
    return doctor_service.get_slots(doctor_id, day)
