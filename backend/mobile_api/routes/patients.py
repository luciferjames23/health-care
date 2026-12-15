"""Patients and dependents (contract #6-9)."""
from fastapi import APIRouter, Depends, Response

from mobile_api.deps import get_current_account, require_patient_access
from mobile_api.errors import MobileRoute
from mobile_api.schemas import DependentCreateIn, PatientDetailOut, PatientListOut, PatientUpdateIn
from mobile_api.services import dependent_service

router = APIRouter(route_class=MobileRoute, tags=["Mobile: Patients"])


@router.get("/patients", response_model=PatientListOut)
def list_patients(phone: str = Depends(get_current_account)):
    return dependent_service.list_patients(phone)


@router.post("/patients/dependents", status_code=201, response_model=PatientDetailOut,
             responses={200: {"model": PatientDetailOut, "description": "This person was already registered"}})
def add_dependent(body: DependentCreateIn, response: Response, phone: str = Depends(get_current_account)):
    patient, created = dependent_service.add_dependent(phone, **body.model_dump())
    if not created:
        response.status_code = 200
    return patient


@router.get("/patients/{patient_id}", response_model=PatientDetailOut)
def get_patient(patient_id: int = Depends(require_patient_access), phone: str = Depends(get_current_account)):
    return dependent_service.get_patient(phone, patient_id)


@router.put("/patients/{patient_id}", response_model=PatientDetailOut)
def update_patient(body: PatientUpdateIn, patient_id: int = Depends(require_patient_access),
                   phone: str = Depends(get_current_account)):
    return dependent_service.update_patient(phone, patient_id, body.model_dump(exclude_unset=True))
