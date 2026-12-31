"""FastAPI dependencies for authenticated mobile routes.

Only MOBILE access tokens are accepted (token_type=mobile_access). Staff and patient-portal
tokens, the demo tokens and the RAG_DEV_MODE fallback are NOT honoured here.
"""
from fastapi import Depends, Path
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from mobile_api.errors import UNAUTHORIZED, MobileError
from mobile_api.services import patient_scope, token_service

_bearer = HTTPBearer(auto_error=False)


def get_current_account(credentials: HTTPAuthorizationCredentials = Depends(_bearer)) -> str:
    """Return the account phone (E.164) of a valid mobile access token, else 401."""
    token = credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else None
    payload = token_service.read_access_token(token) if token else None
    if payload is None:
        raise MobileError(401, UNAUTHORIZED, "Please sign in again")
    return payload["phone"]


def get_registration_token(credentials: HTTPAuthorizationCredentials = Depends(_bearer)) -> str:
    """The bearer token of POST /auth/register. registration_service checks it: no other kind is accepted."""
    if not credentials or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise MobileError(401, UNAUTHORIZED, "Please request a new code")
    return credentials.credentials


def require_patient_access(
    patient_id: int = Path(..., ge=1),
    phone: str = Depends(get_current_account),
) -> int:
    """For routes with a {patient_id} path parameter: 403 FORBIDDEN_PATIENT unless the
    patient belongs to the account. For a patient_id in a body or query string, call
    patient_scope.assert_patient_access(phone, patient_id) directly."""
    patient_scope.assert_patient_access(phone, patient_id)
    return patient_id
