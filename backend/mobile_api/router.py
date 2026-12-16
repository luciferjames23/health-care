"""Mobile API root router: /api/mobile/v1 (contract in docs/MOBILE_BUILD_PLAN.md)."""
from fastapi import APIRouter

from mobile_api.errors import NOT_FOUND, MobileError, MobileRoute
from mobile_api.routes import account, appointments, auth, callbacks, chat, devices, doctors, hospital, patients
from mobile_api.schemas import ErrorOut

PREFIX = "/api/mobile/v1"

# Documentation only: errors are produced by MobileRoute. 422 replaces FastAPI's default format.
ERROR_RESPONSES = {
    400: {"model": ErrorOut, "description": "Invalid request"},
    401: {"model": ErrorOut, "description": "Not signed in"},
    403: {"model": ErrorOut, "description": "Not allowed for this account"},
    404: {"model": ErrorOut, "description": "Not found"},
    409: {"model": ErrorOut, "description": "Conflict with the current state"},
    422: {"model": ErrorOut, "description": "Validation error"},
    429: {"model": ErrorOut, "description": "Too many requests"},
    502: {"model": ErrorOut, "description": "Chat assistant unavailable"},
}

router = APIRouter(prefix=PREFIX, route_class=MobileRoute, responses=ERROR_RESPONSES)

for _module in (hospital, auth, account, patients, doctors, appointments, chat, devices, callbacks):
    router.include_router(_module.router)


# Must stay LAST: any unknown path under the prefix returns the contract error format
# instead of FastAPI's default {"detail": "Not Found"}.
@router.api_route(
    "/{unknown_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"],
    include_in_schema=False,
)
def unknown_mobile_route(unknown_path: str):
    raise MobileError(404, NOT_FOUND, "Not found")
