"""Appointments: book, list, detail, cancel, reschedule (contract #15-19)."""
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Path, Query, Response

from mobile_api.deps import get_current_account
from mobile_api.errors import MobileRoute
from mobile_api.schemas import (
    MAX_ID, AppointmentCancelIn, AppointmentCreateIn, AppointmentOut, AppointmentRescheduleIn,
)
from mobile_api.services import booking_service

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Appointments"])

BookingId = Path(..., min_length=1, max_length=50)


@router.post("/appointments", status_code=201, response_model=AppointmentOut,
             responses={200: {"model": AppointmentOut, "description": "Repeated request: the first booking"}})
def book(body: AppointmentCreateIn, response: Response, phone: str = Depends(get_current_account)):
    appointment, created = booking_service.book(
        phone, body.patient_id, body.doctor_id, body.date, body.time, body.reason, body.idempotency_key)
    if not created:
        response.status_code = 200
    return appointment


@router.get("/appointments", response_model=List[AppointmentOut])
def list_appointments(patient_id: Optional[int] = Query(None, ge=1, le=MAX_ID),
                      scope: Literal["upcoming", "past"] = "upcoming",
                      phone: str = Depends(get_current_account)):
    return booking_service.list_appointments(phone, patient_id, scope)


@router.get("/appointments/{booking_id}", response_model=AppointmentOut)
def get_appointment(booking_id: str = BookingId, phone: str = Depends(get_current_account)):
    return booking_service.get_appointment(phone, booking_id)


@router.post("/appointments/{booking_id}/cancel", response_model=AppointmentOut)
def cancel(body: AppointmentCancelIn, booking_id: str = BookingId, phone: str = Depends(get_current_account)):
    return booking_service.cancel(phone, booking_id, body.reason)


@router.post("/appointments/{booking_id}/reschedule", response_model=AppointmentOut)
def reschedule(body: AppointmentRescheduleIn, booking_id: str = BookingId,
               phone: str = Depends(get_current_account)):
    return booking_service.reschedule(phone, booking_id, body.date, body.time, body.reason, body.doctor_id)
