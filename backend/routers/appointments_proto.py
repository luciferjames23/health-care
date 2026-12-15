from typing import Optional
from fastapi import APIRouter, Depends, Query, HTTPException
from pydantic import BaseModel
import appointment_service
from api.auth_helper import get_current_user, own_patient_id

router = APIRouter(tags=["Appointments"])

class BookAppointmentRequest(BaseModel):
    patient_id: int
    doctor_id: int
    department_id: int
    appointment_date: str
    appointment_time: str
    patient_reason: Optional[str] = None
    booking_source: Optional[str] = "ADMIN"
    created_by_user_id: Optional[int] = None

class CancelAppointmentRequest(BaseModel):
    reason: str
    cancelled_by_user_id: Optional[int] = None

class RescheduleAppointmentRequest(BaseModel):
    new_date: str
    new_time: str
    reason: str
    rescheduled_by_user_id: Optional[int] = None


def _check_booking(user: dict, booking_id: str) -> Optional[int]:
    """Patients may only touch their own booking; any other one looks like it does not exist.
    Returns the patient's id, or None for staff."""
    patient_id = own_patient_id(user)
    if patient_id is not None:
        try:
            appointment_service.get_appointment(booking_id, patient_id)
        except appointment_service.AppointmentError:
            raise HTTPException(status_code=404, detail="Appointment not found")
    return patient_id


@router.get("/api/doctors/{doctor_id}/availability")
def api_get_doctor_availability(doctor_id: int, date: str = Query(..., description="Date in YYYY-MM-DD format")):
    return appointment_service.get_doctor_availability(doctor_id, date)


@router.get("/api/doctors/{doctor_id}/slots")
def api_get_available_slots(doctor_id: int, date: str = Query(..., description="Date in YYYY-MM-DD format")):
    return appointment_service.get_available_slots(doctor_id, date)


@router.post("/api/appointments", status_code=201)
def api_book_appointment(payload: BookAppointmentRequest, user: dict = Depends(get_current_user)):
    patient_id = own_patient_id(user)
    if patient_id is not None and payload.patient_id != patient_id:
        raise HTTPException(status_code=403, detail="You can only book for your own patient record.")
    return appointment_service.book_appointment(
        patient_id=payload.patient_id,
        doctor_id=payload.doctor_id,
        department_id=payload.department_id,
        date_str=payload.appointment_date,
        time_str=payload.appointment_time,
        patient_reason=payload.patient_reason,
        booking_source=payload.booking_source,
        created_by_user_id=payload.created_by_user_id if patient_id is None else None
    )


@router.get("/api/appointments/{booking_id}")
def api_get_appointment(booking_id: str, patient_id: Optional[int] = Query(None), user: dict = Depends(get_current_user)):
    patient_id = _check_booking(user, booking_id) or patient_id
    return appointment_service.get_appointment(booking_id, patient_id)


@router.get("/api/patients/{patient_id}/appointments")
def api_get_patient_appointments(patient_id: str, user: dict = Depends(get_current_user)):
    own_id = own_patient_id(user)
    if own_id is not None:
        if patient_id.strip().lower() not in (str(own_id), str(user.get("patient_code") or own_id).lower()):
            raise HTTPException(status_code=403, detail="You can only see your own appointments.")
        patient_id = str(own_id)
    return appointment_service.get_patient_appointments(patient_id)


@router.post("/api/appointments/{booking_id}/cancel")
def api_cancel_appointment(booking_id: str, payload: CancelAppointmentRequest, user: dict = Depends(get_current_user)):
    patient_id = _check_booking(user, booking_id)
    return appointment_service.cancel_appointment(
        booking_id=booking_id,
        reason=payload.reason,
        cancelled_by_user_id=payload.cancelled_by_user_id if patient_id is None else None
    )


@router.post("/api/appointments/{booking_id}/reschedule")
def api_reschedule_appointment(booking_id: str, payload: RescheduleAppointmentRequest, user: dict = Depends(get_current_user)):
    patient_id = _check_booking(user, booking_id)
    return appointment_service.reschedule_appointment(
        booking_id=booking_id,
        new_date_str=payload.new_date,
        new_time_str=payload.new_time,
        reason=payload.reason,
        rescheduled_by_user_id=payload.rescheduled_by_user_id if patient_id is None else None
    )
