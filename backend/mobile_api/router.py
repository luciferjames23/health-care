"""Mobile API root router: /api/mobile/v1 (contract in docs/MOBILE_BUILD_PLAN.md)."""
from fastapi import APIRouter

from mobile_api.errors import NOT_FOUND, MobileError, MobileRoute
from mobile_api.routes import appointments, auth, chat, devices, doctors, hospital, patients

PREFIX = "/api/mobile/v1"

router = APIRouter(prefix=PREFIX, route_class=MobileRoute)

for _module in (hospital, auth, patients, doctors, appointments, chat, devices):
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
