"""Mobile API error format: HTTP status + {"error_code": ..., "message": ...}.

The format is applied by MobileRoute, a route class used only by /api/mobile/v1 routes.
Nothing is registered on the FastAPI app, so error responses of the existing
dashboard/WhatsApp routes are unchanged.
"""
import logging
from typing import Callable

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("mobile_api")

# Contract error codes (docs/MOBILE_BUILD_PLAN.md) + INTERNAL_ERROR for unexpected failures.
NOT_REGISTERED = "NOT_REGISTERED"
OTP_INVALID = "OTP_INVALID"
OTP_EXPIRED = "OTP_EXPIRED"
OTP_LOCKED = "OTP_LOCKED"
RATE_LIMITED = "RATE_LIMITED"
UNAUTHORIZED = "UNAUTHORIZED"
FORBIDDEN_PATIENT = "FORBIDDEN_PATIENT"
NOT_FOUND = "NOT_FOUND"
VALIDATION_ERROR = "VALIDATION_ERROR"
SLOT_TAKEN = "SLOT_TAKEN"
SLOT_IN_PAST = "SLOT_IN_PAST"
DOCTOR_UNAVAILABLE = "DOCTOR_UNAVAILABLE"
ALREADY_CANCELLED = "ALREADY_CANCELLED"
CANNOT_RESCHEDULE = "CANNOT_RESCHEDULE"
CHAT_FAILED = "CHAT_FAILED"
DUPLICATE_PATIENT = "DUPLICATE_PATIENT"
DEPENDENT_LIMIT = "DEPENDENT_LIMIT"
SELF_EDIT_DISABLED = "SELF_EDIT_DISABLED"
RECORD_INACTIVE = "RECORD_INACTIVE"
INTERNAL_ERROR = "INTERNAL_ERROR"


class MobileError(Exception):
    """Raise from mobile routes/services to return a contract error."""

    def __init__(self, status: int, error_code: str, message: str):
        super().__init__(message)
        self.status = status
        self.error_code = error_code
        self.message = message


def error_response(status: int, error_code: str, message: str, headers=None) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error_code": error_code, "message": message},
        headers=headers,
    )


def _validation_message(exc: RequestValidationError) -> str:
    # Field location + reason only. Never echo the submitted value (it may be an OTP or token).
    errors = exc.errors() or []
    if not errors:
        return "Invalid request"
    first = errors[0]
    loc = [str(p) for p in first.get("loc", ()) if p not in ("body", "query", "path", "header")]
    field = ".".join(loc)
    reason = (first.get("msg") or "is invalid").removeprefix("Value error, ")
    return f"{field}: {reason}" if field else reason


_HTTP_STATUS_CODES = {
    400: (VALIDATION_ERROR, "Invalid request"),
    401: (UNAUTHORIZED, "Authentication required"),
    403: (UNAUTHORIZED, "Authentication required"),
    404: (NOT_FOUND, "Not found"),
    405: (NOT_FOUND, "Not found"),
    422: (VALIDATION_ERROR, "Invalid request"),
    429: (RATE_LIMITED, "Too many requests. Please try again later."),
}


def to_error_response(request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, MobileError):
        return error_response(exc.status, exc.error_code, exc.message)
    if isinstance(exc, RequestValidationError):
        return error_response(422, VALIDATION_ERROR, _validation_message(exc))
    if isinstance(exc, StarletteHTTPException):
        code, message = _HTTP_STATUS_CODES.get(exc.status_code, (INTERNAL_ERROR, "Something went wrong"))
        return error_response(exc.status_code, code, message, headers=getattr(exc, "headers", None))
    # Unexpected: log the method, route pattern and exception type only, and return a generic message.
    # A database error quotes patient values, and the path of DELETE /devices/{token} has a push token.
    logger.error("Unhandled mobile API error on %s %s: %s", request.method,
                 getattr(request.scope.get("route"), "path", "unknown route"), type(exc).__name__)
    return error_response(500, INTERNAL_ERROR, "Something went wrong. Please try again.")


class MobileRoute(APIRoute):
    """Route class for every /api/mobile/v1 route: converts all errors to the contract format."""

    def get_route_handler(self) -> Callable:
        original_handler = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await original_handler(request)
            except Exception as exc:  # noqa: BLE001 - every error must leave in the contract format
                return to_error_response(request, exc)

        return handler
